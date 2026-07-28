# ChatGPT Pro browser skill

`skills/chatgpt-pro-browser` lets you use ChatGPT Pro for a task and bring the useful state back to Codex without storing the conversation transcript in your repository. Codex can start or resume an explicitly requested browser conversation and leave a compact, private handoff for a later session.

## Contract

- Use only an already-authenticated ChatGPT browser through the supported Computer Use skill.
- Create the private artifact before the first prompt and compare-and-swap every checkpoint.
- Re-read the live model family, intelligence mode, conversation, and generation state before acting.
- Send one grounded prompt with only deliberate context. Never send credentials, bulk workspace content, or unrelated private data.
- Treat the live browser as truth and the artifact as a routing pointer.
- Never choose an account, complete authentication, change access settings, interrupt active generation, or fight the user for browser focus.

The helper accepts exactly five states: `draft`, `waiting_for_pro`, `ready_for_codex`, `blocked`, and `complete`. It sanitizes ChatGPT conversation URLs, stores no query or fragment, enforces owner-only files, rejects stale checkpoints, and writes atomically.

## Install and validate

The skill is intentionally a normal repository skill, not a second plugin system. Link it into the current Codex skill directory as shown in the README, then restart Codex.

Validate the source folder with Codex's `skill-creator` validator. Exercise the helper only with a private temporary root unless the user has asked for a durable real session. A helper test does not prove browser authentication, provider model identity, a successful send, or a terminal response; those facts must be read from the live UI.
