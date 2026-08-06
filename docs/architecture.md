# Architecture

The architecture keeps Codex as the task and approval surface while routing each model through its configured provider runtime. Stock OpenAI stays in the signed core, Kimi and DeepSeek use the core's OpenRouter transport, and Claude runs through a small local Agent SDK worker.

There are four local runtime paths, eight repository-native skills, and no plugin registry.

1. The installed wrapper starts the exact signed Codex app-server executable with current provider declarations.
2. Stock OpenAI requests pass through unchanged. Kimi and DeepSeek tasks remain in the signed core and use its OpenRouter Responses transport.
3. Claude tasks keep their signed-core task identity, but turns run in a local Claude Agent SDK worker. The bridge projects Codex events and current-schema approvals, then injects the final user and assistant items into signed-core history. A core rejection is surfaced as a local diagnostic instead of being silently discarded.
4. Account continuity is a separate opt-in command. It observes canonical account and rate-limit RPCs, acts only at weekly exhaustion, records reset intent before consumption, and replaces authentication only while the desktop is quiescent.

The `chatgpt-pro-browser` skill is intentionally outside the bridge process. It drives only Codex's supported Computer Use surface, requires an already-authenticated browser, and writes a mode-0600 continuity artifact before the first provider send. It never treats that artifact as live provider truth.

The `heavy` skill is also outside the bridge process. It is an explicitly invoked coordination contract for non-overlapping evidence lanes and root-owned synthesis. It adds no model router or runtime dependency, and invocation does not widen write, external-action, credential, or delegation authority.

The `entropy` skill is also outside the bridge process. It partitions a consequential solution search into mechanically blind semantic lanes, freezes shared evidence and selection rules before generation, and converges through reality checks. It may use verified model-family diversity when approved routes are available, but it never treats model agreement as independent evidence or widens data-routing and external-action authority.

The `luna-orchestrator` skill is outside the bridge process. When orchestration is explicitly requested or the outcome already contains concurrent non-overlapping implementation tracks, one Sol task creates visible Luna Max tasks through the active Codex surface and integrates their results into one delivery. Installation links that skill into the active Codex home without overwriting an existing path. The repository provides no detached or hidden Luna implementation worker; if visible tasks are unavailable, Sol works directly.

The `opus-orchestrator` skill applies the same visible-task ownership and integration contract to app-native Claude Opus 5 tasks at xhigh effort. The `deepseek-orchestrator` skill applies it to app-native DeepSeek V4 Flash tasks at max effort through the signed core's OpenRouter route. Neither setting is a claim that the models have equal reasoning quality. Installation links both skills into the active Codex home without overwriting existing paths.

The `codex-multiprovider-onboard` skill is the repository-native entry point for a new user's agent. It separates source installation, live desktop routing, and completed visible-task canaries while keeping credentials out of prompts and Git.

The `outcome-driven-delivery` skill is the delivery contract that every orchestrator loads before dispatch. It keeps one request in one delivery and pull request, limits ordinary validation to the smallest direct existing check, permits only a requested or consequence-required review, and forbids process packets and goal-continuation work. It is source-distributed but not installer-owned, so an existing canonical global copy remains untouched.

Bridge-owned durable state contains configuration, including the OpenRouter API key in the owner-only mode-0600 config file, exact-executable capability receipts, Claude task bindings, and the private account registry. Public views expose only bounded credential status, never the key. Normal Claude tasks deliberately use the native Claude Code session store for continuity; the bridge keeps only its opaque session id. The adviser disables native session persistence.

The Fable adviser is intentionally separate from normal Claude tasks. It opens one direct, nonpersistent, read-only provider stream at `claude-fable-5` and max effort, then continues that same stream until the final `FABLE_VERDICT` line is complete.

Unknown core protocol shapes, changed Codex executable hashes, missing credential helpers, mismatched Claude model identity, ambiguous weekly windows, uncertain reset outcomes, unregistered active identities, and unverified account restoration all fail closed.
