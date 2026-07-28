# Provenance

This repository is a fresh-history, selective rewrite informed by three private implementations owned by the project author.

Private source freeze used for the rewrite:

- Toolkit input: `35ce276ef170b136212036aae39d7c36ffa5c47b`
- Account-continuity input: `4d80c108708d6bfe0dfa56855d01e8c5bcfe21d3`
- ChatGPT Pro browser Toolkit input: `71f0fc96cc13e36536afe98ce7ddfb5082d0f3e6`.
- Heavy Toolkit input: `8bfa5ef4fb96d5cc62f3327eaab75f678731c47a`; Heavy content last changed at `032dcd6eef72282869d76c7cdd62d1573a62f93c`.

No history, credentials, transcripts, conversation URLs, provider bodies, operational receipts, personal launchd labels, private schema fixtures, private filesystem roots, or private account identifiers were copied. The public implementation uses a neutral namespace and supports only the current public schema.

OpenAI Codex is available under Apache-2.0. This repository preserves relevant notices and uses public protocol concepts for interoperability. The Claude worker depends at installation time on a pinned `@anthropic-ai/claude-agent-sdk` package; that package is not vendored or redistributed here and remains governed by its own terms.

The Heavy prompt contract is adapted from the MIT-licensed Motium AI Toolkit. The public standalone copy removes its private `catalog.toml` generator marker and adds an explicit authority boundary plus explicit-only invocation metadata. The original MIT terms are preserved in `LICENSE-MIT-MOTIUM-AI`.
