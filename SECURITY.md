# Security policy

## Threat boundary

The toolkit runs as a local bridge and leaves the signed Codex bundle untouched, but it can observe prompts, model output, tool proposals, local paths, and authentication state. Treat it as trusted local code with the same privileges as Codex.

- The signed Codex bundle is never modified.
- Interprocess traffic uses stdio; no network listener is opened by the bridge.
- Credentials are never written to configuration, logs, receipts, command arguments, or diagnostics. The optional OpenRouter migration persists only the credential itself in the current user's macOS login Keychain through the Security framework; normal provider reads keep it in process memory.
- Diagnostics contain bounded metadata and opaque fingerprints, never prompt or completion bodies.
- Account authentication files must be regular files owned by the current user and inaccessible to group or world.
- Authentication replacement uses an exclusive lock, a protected preimage, atomic rename, verification, and bounded restoration on failure.
- Automatic desktop restart is opt-in. The app is reopened only after the selected or restored identity is verified.
- Ordinary Claude tasks configure the Claude SDK sandbox from the active Codex sandbox and approval policy. The pinned SDK exposes those options, and the bridge sets `failIfUnavailable` and disables unsandboxed command escape. Read-only turns deny file tools, while workspace-write file tools are root-checked before approval. Exercise the alpha route in your own environment before trusting it for sensitive work; see [Anthropic's sandbox documentation](https://code.claude.com/docs/en/sandboxing).
- Unknown provider or Codex protocol shapes fail closed.
- The ChatGPT Pro browser skill never enters credentials or changes account settings. It requires a fresh live-state read and any Computer Use confirmation before sending data to OpenAI. Its resumable artifact is mode 0600, atomically replaced, compare-and-swap protected, bounded in size, and kept outside repositories by default. Conversation URLs are restricted to stable ChatGPT paths with credentials, ports, queries, and fragments removed.

Claude task sessions are persisted by the operator's native Claude Code runtime so a Codex task can continue after restart. The bridge stores only the opaque session id; native Claude retention remains governed by the operator's Claude configuration. The Fable adviser is separate and always disables session persistence.

File-change approval requests expose the proposed tool arguments and target path in the Codex item and reason. The current signed app-server protocol has no separate diff field on that approval request.

## Reporting

Do not include credentials, prompts, completions, raw provider bodies, private account identifiers, or private filesystem layouts in a report. Provide a minimal synthetic reproducer and the affected release instead.

Until a public security address is configured, report issues privately to the repository owner.
