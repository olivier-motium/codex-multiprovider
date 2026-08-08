#!/usr/bin/env node

import { readFile, realpath, stat } from "node:fs/promises";
import { createInterface } from "node:readline";

const MAX_TEXT = 128_000;
const ROUTE_ENVIRONMENT = new Set([
  "AI_ACCOUNT_ROUTE_MODE",
  "AI_ACCOUNT_ROUTE_CONSUMER_ID",
  "AI_ACCOUNT_ROUTE_SESSION_ID",
  "AI_ACCOUNT_ROUTE_MODEL",
  "AI_ACCOUNT_ROUTE_ID",
  "AI_ACCOUNT_ROUTE_EPOCH",
  "AI_ACCOUNT_ROUTE_PROFILE",
  "AI_ACCOUNT_ROUTE_PACKAGE_SHA256",
  "AI_ACCOUNT_ROUTE_ACCOUNT_REF",
  "AI_ACCOUNT_ROUTE_CREDENTIAL_REF",
  "AI_ACCOUNT_ROUTE_CLAUDE_EXECUTABLE",
  "AI_ACCOUNT_ROUTE_CLAUDE_EXECUTABLE_SHA256",
  "AI_ACCOUNT_ROUTE_CLAUDE_VERSION",
]);
const DISCOVERY_ROUTE_ENVIRONMENT = new Set([
  "AI_ACCOUNT_ROUTE_MODE",
  "AI_ACCOUNT_ROUTE_MODEL",
  "AI_ACCOUNT_ROUTE_PROFILE",
  "AI_ACCOUNT_ROUTE_PACKAGE_SHA256",
  "AI_ACCOUNT_ROUTE_ACCOUNT_REF",
  "AI_ACCOUNT_ROUTE_CREDENTIAL_REF",
  "AI_ACCOUNT_ROUTE_CLAUDE_EXECUTABLE",
  "AI_ACCOUNT_ROUTE_CLAUDE_EXECUTABLE_SHA256",
  "AI_ACCOUNT_ROUTE_CLAUDE_VERSION",
]);
const decisions = new Map();
const promptQueue = [];
let promptWaiter = null;
let activeQuery = null;
let configuration = null;

function bounded(value, limit = MAX_TEXT) {
  const text = typeof value === "string" ? value : JSON.stringify(value ?? null);
  return text.length <= limit ? text : `${text.slice(0, limit)}\n[truncated]`;
}

function emit(value) {
  process.stdout.write(`${JSON.stringify(value)}\n`);
}

async function promptBlocks(input) {
  const values = [];
  for (const item of input ?? []) {
    if (item?.type === "text") values.push({ type: "text", text: String(item.text ?? "") });
    else if (item?.type === "localImage") {
      const path = await realpath(String(item.path ?? ""));
      const info = await stat(path);
      if (!info.isFile() || info.size > 20 * 1024 * 1024) throw new Error("invalid local image");
      const suffix = path.toLowerCase().split(".").pop();
      const media =
        suffix === "png"
          ? "image/png"
          : suffix === "webp"
            ? "image/webp"
            : suffix === "gif"
              ? "image/gif"
              : "image/jpeg";
      values.push({
        type: "image",
        source: { type: "base64", media_type: media, data: (await readFile(path)).toString("base64") },
      });
    } else if (item?.type === "image" && typeof item.url === "string") {
      const match = item.url.match(/^data:(image\/(?:png|jpeg|gif|webp));base64,(.+)$/s);
      if (!match) throw new Error("remote Claude images must be data URLs");
      values.push({
        type: "image",
        source: { type: "base64", media_type: match[1], data: match[2] },
      });
    } else throw new Error(`unsupported Claude input type: ${String(item?.type)}`);
  }
  if (!values.length) throw new Error("Claude turn has no supported input");
  return values;
}

function enqueuePrompt(content) {
  const message = {
    type: "user",
    message: { role: "user", content },
    parent_tool_use_id: null,
    origin: { kind: "human" },
  };
  if (promptWaiter) {
    const resolve = promptWaiter;
    promptWaiter = null;
    resolve(message);
  } else promptQueue.push(message);
}

// Streaming input keeps the turn open for mid-turn steering messages instead of
// closing the prompt after the first user message.
async function* userPrompt() {
  for (;;) {
    yield promptQueue.shift() ?? (await new Promise((resolve) => (promptWaiter = resolve)));
  }
}

function canUseTool(toolName, input, options = {}) {
  const toolUseID = options.toolUseID ?? options.tool_use_id;
  if (typeof toolUseID !== "string" || !toolUseID) {
    return Promise.resolve({ behavior: "deny", message: "tool request has no stable id" });
  }
  emit({
    type: "permission_request",
    toolName,
    toolUseID,
    input: input && typeof input === "object" ? input : {},
    parentToolUseId: options.parentToolUseID ?? options.parent_tool_use_id ?? null,
  });
  return new Promise((resolve) => decisions.set(toolUseID, resolve));
}

function settle(message) {
  const resolve = decisions.get(message.toolUseID);
  if (!resolve) return;
  decisions.delete(message.toolUseID);
  if (message.behavior === "allow") {
    resolve({
      behavior: "allow",
      updatedInput: message.updatedInput,
      decisionClassification: message.decisionClassification ?? "user_temporary",
    });
  } else {
    resolve({ behavior: "deny", message: message.message || "Codex denied the action" });
  }
}

function compactBlocks(blocks) {
  if (!Array.isArray(blocks)) return [];
  return blocks.map((block) => {
    if (block?.type === "text") return { type: "text", text: bounded(block.text ?? "") };
    if (block?.type === "tool_use") {
      return { type: "tool_use", id: block.id, name: block.name, input: block.input ?? {} };
    }
    if (block?.type === "tool_result") {
      return {
        type: "tool_result",
        tool_use_id: block.tool_use_id,
        is_error: Boolean(block.is_error),
        content: bounded(block.content ?? ""),
      };
    }
    return { type: String(block?.type ?? "unknown"), text: bounded(block) };
  });
}

function project(message, state) {
  if (message?.type === "system" && message.subtype === "init") {
    state.sessionId = message.session_id;
    emit({
      type: "init",
      sessionId: message.session_id,
      model: message.model,
      cliVersion: message.claude_code_version,
      tools: message.tools ?? [],
    });
    return;
  }
  if (message?.type === "stream_event") {
    const event = message.event ?? {};
    if (event.type === "message_start") state.messageId = event.message?.id ?? null;
    if (event.type === "content_block_delta" && event.delta?.type === "text_delta") {
      emit({ type: "text_delta", messageId: state.messageId, text: event.delta.text });
    }
    return;
  }
  if (message?.type === "assistant") {
    if (typeof message.error === "string" && message.error) state.providerError = message.error;
    const blocks = compactBlocks(message.message?.content);
    const stopReason = message.message?.stop_reason ?? null;
    emit({
      type: "assistant",
      messageId: message.message?.id ?? message.uuid,
      blocks,
      error: message.error ?? null,
    });
    // Some Claude Code builds persist and stream the final assistant message
    // but keep the SDK stream open instead of emitting a trailing `result`.
    // `end_turn` is the provider's semantic completion barrier, so project it
    // once and close the query rather than leaving the native Codex turn live.
    if (stopReason === "end_turn" && !state.resultEmitted) {
      state.resultEmitted = true;
      emit({
        type: "result",
        sessionId: state.sessionId,
        failed: false,
        stopReason,
        result: bounded(
          blocks
            .filter((block) => block.type === "text")
            .map((block) => block.text)
            .join("\n"),
        ),
        providerError: bounded(state.providerError, 4096),
      });
      activeQuery?.close();
    }
    return;
  }
  if (message?.type === "rate_limit_event") {
    state.providerError = "rate_limit";
    emit({ type: "provider_outcome", outcome: "rate_limit" });
    return;
  }
  if (message?.type === "user") {
    const blocks = compactBlocks(message.message?.content);
    if (blocks.some((block) => block.type === "tool_result")) emit({ type: "tool_result", blocks });
    return;
  }
  if (message?.type === "result") {
    if (state.resultEmitted) return;
    state.resultEmitted = true;
    emit({
      type: "result",
      sessionId: message.session_id ?? state.sessionId,
      failed: Boolean(message.is_error),
      stopReason: message.stop_reason ?? null,
      result: bounded(message.result ?? ""),
      providerError: bounded(message.error ?? state.providerError ?? "", 4096),
    });
    activeQuery?.close();
  }
}

function isolatedEnvironment() {
  const allowed = new Set(["HOME", "PATH", "SHELL", "TMPDIR", "USER", "LOGNAME", "LANG"]);
  const environment = {};
  for (const [name, value] of Object.entries(process.env)) {
    if (allowed.has(name) && typeof value === "string") environment[name] = value;
  }
  environment.CLAUDE_CONFIG_DIR = configuration.claudeConfigDir;
  environment.CLAUDE_AGENT_SDK_CLIENT_APP = "codex-multiprovider/0.1";
  const routeEnvironment = configuration.routeEnvironment ?? {};
  if (typeof routeEnvironment !== "object" || Array.isArray(routeEnvironment)) {
    throw new Error("invalid Claude route environment");
  }
  const routeEntries = Object.entries(routeEnvironment);
  const expectedRouteEnvironment =
    routeEnvironment.AI_ACCOUNT_ROUTE_MODE === "managed"
      ? ROUTE_ENVIRONMENT
      : routeEnvironment.AI_ACCOUNT_ROUTE_MODE === "discovery"
        ? DISCOVERY_ROUTE_ENVIRONMENT
        : new Set();
  if (
    routeEntries.length !== expectedRouteEnvironment.size ||
    routeEntries.some(([name]) => !expectedRouteEnvironment.has(name))
  ) {
    throw new Error("invalid Claude route environment");
  }
  for (const [name, value] of routeEntries) {
    if (!ROUTE_ENVIRONMENT.has(name) || typeof value !== "string" || !value) {
      throw new Error("invalid Claude route environment");
    }
    environment[name] = value;
  }
  return environment;
}

async function run() {
  const executable = await realpath(configuration.cliPath);
  if (!(await stat(executable)).isFile()) throw new Error("Claude CLI is not a file");
  const configDir = await realpath(configuration.claudeConfigDir);
  if (!(await stat(configDir)).isDirectory()) throw new Error("Claude config is not a directory");
  process.env.CLAUDE_CONFIG_DIR = configDir;
  const sdk = await import("@anthropic-ai/claude-agent-sdk");
  const settings = {
    permissions: {
      allow: [],
      deny: [],
      ask: [],
      defaultMode: "default",
      disableBypassPermissionsMode: "disable",
    },
    enableAllProjectMcpServers: false,
    disableClaudeAiConnectors: true,
    disableRemoteControl: true,
    disableWorkflows: true,
    disableArtifact: true,
    includeGitInstructions: false,
    attribution: { commit: "", pr: "", sessionUrl: false },
  };
  enqueuePrompt(await promptBlocks(configuration.input));
  activeQuery = sdk.query({
    prompt: userPrompt(),
    options: {
      pathToClaudeCodeExecutable: executable,
      ...(configuration.launcherOwnsModel ? {} : { model: configuration.model }),
      effort: configuration.effort,
      cwd: configuration.cwd,
      tools: configuration.tools,
      settingSources: [],
      strictMcpConfig: true,
      permissionMode: "default",
      canUseTool,
      includePartialMessages: true,
      persistSession: true,
      ...(configuration.resumeSessionId ? { resume: configuration.resumeSessionId } : {}),
      settings: JSON.stringify(settings),
      sandbox: configuration.sandbox,
      env: isolatedEnvironment(),
      mcpServers: {},
      plugins: [],
      skills: [],
      stderr: (line) => emit({ type: "diagnostic", message: bounded(String(line), 4096) }),
    },
  });
  const state = { sessionId: null, messageId: null, providerError: "", resultEmitted: false };
  for await (const message of activeQuery) project(message, state);
}

const reader = createInterface({ input: process.stdin, crlfDelay: Infinity });
reader.on("line", (line) => {
  if (!line.trim()) return;
  let message;
  try {
    message = JSON.parse(line);
  } catch {
    emit({ type: "worker_error", message: "Claude worker received an invalid protocol frame" });
    activeQuery?.interrupt().catch(() => {});
    process.exitCode = 1;
    reader.close();
    return;
  }
  if (!configuration) {
    configuration = message;
    run().catch((error) => {
      emit({ type: "worker_error", message: bounded(error instanceof Error ? error.message : error, 4096) });
      process.exitCode = 1;
    });
    return;
  }
  if (message.type === "permission_response") settle(message);
  else if (message.type === "steer") {
    promptBlocks(message.input)
      .then(enqueuePrompt)
      .catch((error) =>
        emit({
          type: "worker_error",
          message: bounded(error instanceof Error ? error.message : error, 4096),
        }),
      );
  } else if (message.type === "interrupt") {
    for (const resolve of decisions.values()) resolve({ behavior: "deny", message: "turn interrupted" });
    decisions.clear();
    activeQuery?.interrupt().catch(() => {});
  }
});
