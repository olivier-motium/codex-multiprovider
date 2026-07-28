# Release readiness

Release candidate: `0.1.0`

The release candidate brings stock OpenAI, Kimi and Claude routing, account continuity, Fable review, bounded Heavy investigation, and ChatGPT Pro handoffs into one local Codex toolkit. The proof below separates working source and installed structure from live-provider behavior that still needs a supervised canary.

## Implemented

- signed Codex core passthrough and exact-executable protocol receipt;
- Kimi K3 model catalog, provider binding, native command-based OpenRouter authentication, and Responses routing;
- Claude Sonnet 5, Opus 5, and Fable 5 catalog, durable task binding, local Agent SDK turns, current-schema approval projection, interruption semantics, tool results, and signed-core history injection;
- exact Fable 5 Max adviser contract;
- explicit-only Heavy skill with non-overlapping evidence lanes, root-owned synthesis, convergence stopping, and no authority expansion;
- owner-only account registry, weekly-window observation, exact-exhaustion gate, one-shot reset intent and verification, most-capacity account selection, atomic switch, restoration, and opt-in desktop restart;
- ChatGPT Pro browser skill with live-state-first browser instructions and a private atomic compare-and-swap continuity artifact;
- install, doctor, acceptance, uninstall, CI, packaging, and tests.

## Proof layers

- Source: Ruff, Python compilation, Node syntax, the skill validator, and all Python tests pass on Python 3.11 and 3.13. A Node subprocess test also proves malformed Claude worker frames fail without echoing their contents. The standalone Pro helper passes on the Python 3.9 runtime bundled with current macOS development tools.
- Artifact: sdist and wheel build with license, notice, worker, and pinned npm lockfile; the source distribution also contains both complete public skills and the scoped Heavy MIT license.
- Installed: the wheel installs into a clean Python 3.11 environment and its wrapper reports the signed Codex version.
- Signed core: exact executable capability probe passes; stock OpenAI wrapper acceptance passes; every ready virtual picker row projects without configuration errors, while an installation with zero ready providers adds no virtual rows.
- Kimi route: an isolated task reaches a loopback OpenRouter tripwire; no external provider is contacted.
- Claude route: an isolated Fable task binds and reads back as `claude-code-local`; the exact pinned Agent SDK imports and its installed type contract contains the configured sandbox, effort, persistence, and settings options. The signed core exposes `thread/inject_items`. No inference or OS-sandbox execution is started for this structural proof.
- Accounts: reset, uncertainty, no-credit fallback, candidate ranking, switch, restoration, and desktop-restart behavior use only synthetic accounts and fake app servers.
- Pro browser skill: private creation, owner-only permissions, URL sanitization, transition invariants, compare-and-swap rejection, invalid-artifact handling, and symlink refusal use only synthetic local state. No browser or provider action is part of this deterministic gate.
- Heavy skill: the portable two-file bundle, explicit activation, authority boundary, root-owned synthesis, convergence stop, partial-result failure boundary, and public metadata are source-validated. This proves the coordination contract, not that any future invocation obtained independent evidence or multi-model confidence.
- Supply chain: Gitleaks and Actionlint pass in the release gate. `npm audit --omit=dev` reports no high or critical issues and three moderate entries in one transitive chain: the MCP SDK reaches a Windows-only Hono static-file path-traversal advisory. This macOS project configures no MCP server or static-file server, so that path is not reachable here; the pinned upstream SDK remains tracked rather than force-overridden to an incompatible major.

## Independent-review disposition

The first Fable 5 Max review observed a moving, uncommitted tree and correctly blocked release. Later frozen-commit reviews returned `READY`. Their code findings were handled as follows:

- user interrupts now complete as `interrupted`, not provider failures;
- Claude event mutation is serialized, current signed-core approval fields are present, and history-injection rejection is visible;
- desktop detection uses executable identity rather than one installation path;
- automatic switching refuses an unregistered live identity, and refreshed profile registration prunes stale switch proofs;
- the synthetic account simulation command, stale internal task ledger, and needless provider object were deleted;
- Claude live behavior is explicitly described as structurally validated, not live-proven.
- worker shutdown runs outside the event lock, malformed worker input fails without echoing it, and bound tasks fail cleanly when the Claude runtime is absent;
- a zero-ready installation exposes no virtual picker rows, core projection exceptions fail visibly without killing forwarding, and failed account app-server initialization closes its process;
- manual activation has explicit coverage and is distinguished from automatic switching;
- unused fingerprint, ledger metadata, terminal-event exception, and allowance user-agent storage were deleted.
- thread-start projection failure now has a rollback assertion;
- unused capability receipt metadata, approval request storage, mux argument storage, and a test-only catalog default were deleted; the account RPC timeout is one explicit constant.
- never-varied capability and private-file knobs, duplicate installer output, a one-use local-error helper, and no-op environment copies were deleted.

The external evidence packet records the final commit, artifact digests, and final Fable verdict; those values cannot be embedded in the tree they identify without invalidating the freeze.

## Deliberately not claimed

- No real OpenAI account was switched and no real banked reset was consumed.
- No live Kimi inference was purchased by the release gate.
- No live Claude-in-Codex inference, OS-sandbox enforcement, interrupt, or restart/resume canary was run. The independent Fable adviser is a separate direct read-only review and does not prove those bridge behaviors.
- The private source skill previously passed an authenticated browser canary, but this portable public snapshot has not sent a live ChatGPT prompt. It contains no conversation URL, account identity, transcript, or canary artifact.
- The repository is public on GitHub. No package registry artifact, version tag, or GitHub release has been published.

Those actions affect real accounts, provider consumption, or public visibility and require their own exact authorization.
