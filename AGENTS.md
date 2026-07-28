# Repository instructions

## Outcome first

1. Pursue the requested observable outcome by the shortest reasonable path.
2. Plan non-trivial changes before editing. Change the plan when facts change.
3. Validate the layer that matters. Unit tests do not prove installation, and installation does not prove the signed Codex app can use a provider.
4. Lead with observed results. A source diff, task status, or unexecuted plan is not completion evidence.
5. Preserve unrelated work and dirty primary checkouts. Use a clean worktree for overlapping or risky changes.

## Simplicity and deletion

1. Do not introduce an abstraction for one implementation or a setting with one real value.
2. Do not add deferred features, empty packages, speculative extension points, dormant flags, or ceremonial infrastructure.
3. This repository has no compatibility obligation to unreleased private code, schemas, names, paths, or configuration.
4. When replacing a public path, remove its old code, tests, fixtures, configuration, and documentation in the same change.
5. Do not add aliases, dual reads, dual writes, migrations, deprecated paths, or compatibility shims unless a released public contract requires a deliberate major-version transition.
6. After 1.0, make breaking changes through SemVer major releases and delete the old path. Do not accumulate permanent compatibility layers.
7. A test either protects supported behavior or is removed. Do not keep skipped or expected-failure tests as documentation.
8. Ask in every review: “What can be removed?” and “What old path did this change delete?”
9. A module over roughly 800 lines requires a specific human simplification review. This is a review signal, not a mechanical CI rule.

## Safety and proof

1. Inspect state read-only first. State-changing external actions require the user's exact approval.
2. Never log secrets, prompts, completions, raw provider responses, account identifiers, or private paths.
3. Fixtures are synthetic. Never copy transcripts or operational data from private systems.
4. Keep source, artifact, installed, and live-provider proof separate.
5. Unknown Codex protocol versions fail closed with an actionable diagnostic.
6. Never modify the signed Codex application bundle. Use the supported external CLI path only.
7. Account continuity operates only on pre-registered accounts controlled by the operator. It never creates accounts, shares credentials, pools access, or rotates before provider-reported exhaustion.
8. A banked reset is finite and irreversible. Never claim it can be rolled back.
9. The retired `markov-kernel` / `olivier@markov.bot` Git identity is forbidden. Before committing, verify this checkout uses an intended contributor identity; repository CI rejects the retired name or address anywhere in reachable history.

## Adviser and reviewer contract

1. Fable means exactly `claude-fable-5` at max effort. Never label a fallback as Fable.
2. Adviser tools are read-only by default, persistence is disabled, and the same provider stream continues until a complete `FABLE_VERDICT` appears.
3. “No material objection” is a valid review result. Do not invent findings.
4. Every material finding receives an explicit accept, reject, or defer disposition.
5. Reviewers are expected to challenge speculative machinery, compatibility baggage, and dead code.

## Canonical gate

Run `python -m pytest`, `ruff check .`, `python -m build`, and `codex-multiprovider doctor --json`. For lifecycle or provider changes, also install the built wheel into a clean virtual environment and run the relevant explicit acceptance command.
