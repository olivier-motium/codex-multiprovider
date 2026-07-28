import { spawn } from "node:child_process";
import { once } from "node:events";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const worker = path.join(root, "src", "codex_multiprovider", "worker", "claude_worker.mjs");
const child = spawn(process.execPath, [worker], {
  cwd: path.dirname(worker),
  stdio: ["pipe", "pipe", "pipe"],
});

let stdout = "";
let stderr = "";
child.stdout.setEncoding("utf8");
child.stderr.setEncoding("utf8");
child.stdout.on("data", (value) => {
  stdout += value;
});
child.stderr.on("data", (value) => {
  stderr += value;
});
child.stdin.end("{private-token-do-not-echo\n");

const [code] = await once(child, "close");
if (code !== 1) throw new Error(`expected worker exit 1, received ${code}`);
const lines = stdout.trim().split("\n").filter(Boolean);
if (lines.length !== 1) throw new Error(`expected one worker frame, received ${lines.length}`);
const frame = JSON.parse(lines[0]);
if (
  frame.type !== "worker_error" ||
  frame.message !== "Claude worker received an invalid protocol frame"
) {
  throw new Error(`unexpected worker frame: ${stdout}`);
}
if (`${stdout}\n${stderr}`.includes("private-token-do-not-echo")) {
  throw new Error("malformed worker input was echoed");
}
