# Architecture

The architecture keeps Codex as the task and approval surface while routing each model through its configured provider runtime. Stock OpenAI stays in the signed core, Kimi uses the core's OpenRouter transport, and Claude runs through a small local Agent SDK worker.

There are five local runtime paths, four repository-native skills, and no plugin registry.

1. The installed wrapper starts the exact signed Codex app-server executable with current provider declarations.
2. Stock OpenAI requests pass through unchanged. Kimi tasks remain in the signed core and use its OpenRouter Responses transport.
3. Claude tasks keep their signed-core task identity, but turns run in a local Claude Agent SDK worker. The bridge projects Codex events and current-schema approvals, then injects the final user and assistant items into signed-core history. A core rejection is surfaced as a local diagnostic instead of being silently discarded.
4. Account continuity is a separate opt-in command. It observes canonical account and rate-limit RPCs, acts only at weekly exhaustion, records reset intent before consumption, and replaces authentication only while the desktop is quiescent.
5. The Luna worker is a separate bounded implementation command. It launches the configured signed Codex executable at exactly `gpt-5.6-luna` and max effort in a mode-0700 temporary `CODEX_HOME`. Only a validated symlink to the existing file-backed Codex authentication enters that home; prompts travel on stdin, and host instructions, plugins, apps, memories, skills, MCP servers, and nested delegation are disabled.

The `chatgpt-pro-browser` skill is intentionally outside the bridge process. It drives only Codex's supported Computer Use surface, requires an already-authenticated browser, and writes a mode-0600 continuity artifact before the first provider send. It never treats that artifact as live provider truth.

The `heavy` skill is also outside the bridge process. It is an explicitly invoked coordination contract for non-overlapping evidence lanes and root-owned synthesis. It adds no model router or runtime dependency, and invocation does not widen write, external-action, credential, or delegation authority.

The `entropy` skill is also outside the bridge process. It partitions a consequential solution search into mechanically blind semantic lanes, freezes shared evidence and selection rules before generation, and converges through reality checks. It may use verified model-family diversity when approved routes are available, but it never treats model agreement as independent evidence or widens data-routing and external-action authority.

The `luna-worker` skill is also outside the bridge process. It makes Luna Max the default implementation subagent when a Sol root has a bounded non-trivial coding slice ready to execute. Sol still owns framing, architecture, scope, review, and external authority. Installation creates a stable worker launcher, copies the wheel-bundled Luna skill into the private install root, and links it into the active Codex home without overwriting an existing path. The skill calls that pinned launcher rather than reconstructing raw `codex exec` flags.

Bridge-owned durable state contains configuration, exact-executable capability receipts, Claude task bindings, and the private account registry. It does not contain prompts, completions, provider bodies, credentials, or raw account identifiers. The Luna launcher adds no durable state and does not record its prompt or completion. Normal Claude tasks deliberately use the native Claude Code session store for continuity; the bridge keeps only its opaque session id. The adviser disables native session persistence.

The Fable adviser is intentionally separate from normal Claude tasks. It opens one direct, nonpersistent, read-only provider stream at `claude-fable-5` and max effort, then continues that same stream until the final `FABLE_VERDICT` line is complete.

Unknown core protocol shapes, changed Codex executable hashes, missing credential helpers, mismatched Claude model identity, ambiguous weekly windows, uncertain reset outcomes, unregistered active identities, and unverified account restoration all fail closed.
