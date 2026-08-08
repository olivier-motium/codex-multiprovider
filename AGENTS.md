# Repository instructions

For every substantive build, implementation, fix, ship, finish, or delivery
request, load and follow the bundled `$outcome-driven-delivery` method at
`skills/outcome-driven-delivery/SKILL.md` before planning or implementation. The
rules below add provider, security, and compatibility constraints only; they do
not create extra milestones, reviews, test passes, packets, or pull requests.

## First-time setup

When the requested outcome is to install, configure, repair, or validate this
tool for a new user, read and follow
`skills/codex-multiprovider-onboard/SKILL.md`. Inspect before mutation, never
place credentials in prompts, logs, Git, or shell history, and stop before any
account, billing, repository, or other external mutation that the owner has not
approved. Installation may write only the local paths named by that skill and
must finish with its observable `doctor` and visible-task checks.

## Outcome first

1. Pursue the requested observable outcome by the shortest reasonable path.
2. Validate the layer that matters. Unit tests do not prove installation, and installation does not prove the signed Codex app can use a provider.
3. Lead with observed results. A source diff, task status, or unexecuted plan is not completion evidence.
4. Preserve unrelated work and dirty primary checkouts. Use a clean worktree for overlapping or risky changes.

## Simplicity and deletion

1. Do not introduce an abstraction for one implementation or a setting with one real value.
2. Do not add deferred features, empty packages, speculative extension points, dormant flags, or ceremonial infrastructure.
3. This repository has no compatibility obligation to unreleased private code, schemas, names, paths, or configuration.
4. When replacing a public path, remove its old code, tests, fixtures, configuration, and documentation in the same change.
5. Do not add aliases, dual reads, dual writes, migrations, deprecated paths, or compatibility shims unless a released public contract requires a deliberate major-version transition.
6. After 1.0, make breaking changes through SemVer major releases and delete the old path. Do not accumulate permanent compatibility layers.
7. A test either protects supported behavior or is removed. Do not keep skipped or expected-failure tests as documentation.
8. When a review is requested, ask: “What can be removed?” and “What old path did this change delete?”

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

## App-native wait invariant

The signed Codex app-server has hardcoded 10-second shutdown bounds. No
app-native wait may block for 8 seconds or longer. Prefer an immediate snapshot
(`timeoutMs: 0`); otherwise use one bounded wait below 8 seconds, yield, and
poll again only when useful. A long wait is not more event-driven: it can make
Desktop recycle the app-server and interrupt every active task. This applies to
all visible provider tasks, not only Claude.

## Adviser and reviewer contract

1. Fable means exactly `claude-fable-5` at max effort. Never label a fallback as Fable.
2. Adviser tools are read-only by default, persistence is disabled, and the same provider stream continues until a complete `FABLE_VERDICT` appears.
3. “No material objection” is a valid review result. Do not invent findings.
4. Every material finding receives an explicit accept, reject, or defer disposition.
5. Reviewers are expected to challenge speculative machinery, compatibility baggage, and dead code.

## Visible Luna orchestration

For two or more already-independent implementation tracks, or when the user
explicitly asks for orchestration, use the installed `$luna-orchestrator` skill.
Sol owns the outcome and integration; visible Luna Max tasks own non-overlapping
tracks. Never use detached or hidden workers for implementation.

Determine Luna availability only from the app-native visible task-creation
surface and the destination host's `create_thread` model catalog. The hidden
`spawn_agent` or collaboration model list is unrelated. When
`gpt-5.6-luna` is listed, create that visible task at `max` effort. Never
substitute hidden Sol or Terra lanes for Luna; only an actual app-native absence
or failed Luna creation call activates direct Sol implementation.

## Visible DeepSeek orchestration

When the user asks for DeepSeek orchestration, or independent implementation
tracks are deliberately assigned to DeepSeek, use the installed
`$deepseek-orchestrator` skill. Sol owns scope, approvals, integration, and the
single delivery. Visible DeepSeek V4 Flash tasks own exact non-overlapping
tracks and continue in the same task.

Resolve availability only from the destination host's app-native task-creation
catalog. Use the exact `deepseek/deepseek-v4-flash` model at `max` effort when
the catalog exposes that combination. Never silently substitute another model,
and never interpret orchestration controls as proof that DeepSeek's reasoning
quality equals Opus. If the current app catalog is stale, complete install and
restart recovery before judging availability; an actual visible task-creation
failure activates direct Sol implementation.

For ordinary development, run the smallest existing check that directly
executes the changed behavior. The release workflow owns its declared build and
compatibility checks; this file creates no additional testing floor.
