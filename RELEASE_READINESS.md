# Release readiness

Release candidate: `0.1.0`

The release candidate brings stock OpenAI, Kimi and Claude routing, an isolated Luna Max implementation worker, account continuity, Fable review, bounded Heavy investigation, evidence-based Entropy search, and ChatGPT Pro handoffs into one local Codex toolkit. The proof below separates working source and installed structure from live-provider behavior that still needs a supervised canary.

## Implemented

- signed Codex core passthrough and exact-executable protocol receipt;
- Kimi K3 model catalog, provider binding, native command-based OpenRouter authentication, and Responses routing;
- Claude Sonnet 5, Opus 5, and Fable 5 catalog, durable task binding, local Agent SDK turns, current-schema approval projection, interruption semantics, tool results, and signed-core history injection;
- exact Fable 5 Max adviser contract;
- isolated `gpt-5.6-luna` implementation worker pinned to max effort, an ephemeral workspace-write child, stdin-only prompts, a temporary authentication-safe Codex home, no inherited resident routing, and no wall-clock timeout;
- installer-owned stable Luna launcher and implicitly routable skill link that make the isolated worker the default implementation subagent for bounded non-trivial coding slices while Sol retains judgment and integration;
- explicit-only Heavy skill with non-overlapping evidence lanes, root-owned synthesis, convergence stopping, and no authority expansion;
- Entropy skill with mechanically blind semantic lanes, frozen shared evidence and selection rules, privacy-aware provider routing, and reality-checked convergence;
- owner-only account registry, weekly-window observation, exact-exhaustion gate, one-shot reset intent and verification, most-capacity account selection, atomic switch, restoration, and opt-in desktop restart;
- ChatGPT Pro browser skill with live-state-first browser instructions and a private atomic compare-and-swap continuity artifact;
- install, doctor, acceptance, uninstall, CI, packaging, and tests.

## Proof layers

- Source: Ruff and all 104 Python tests pass locally on Python 3.12, 3.13, and 3.14 for this change; CI must still run its Python 3.11 and 3.13 matrix. A Node subprocess test also proves malformed Claude worker frames fail without echoing their contents. The standalone Pro helper passes on the Python 3.9 runtime bundled with current macOS development tools.
- Artifact: sdist and wheel build with license, notice, worker, pinned npm lockfile, and the complete Luna skill; the source distribution also contains all four complete public skills and the scoped Heavy MIT license.
- Installed: the current wheel installs into a clean Python 3.12 environment and its worker command passes the silent-child liveness canary below. The prior release gate proved the full installer lifecycle on Python 3.14: it created a stable Luna CLI plus an owned Codex skill link, its provider wrapper reported the signed Codex version, re-install was idempotent, conflicting skill paths failed closed, and uninstall removed only its exact owned link. The prior release gate separately proved a clean Python 3.11 installation.
- Signed core: exact executable capability probe passes; stock OpenAI wrapper acceptance passes; every ready virtual picker row projects without configuration errors, while an installation with zero ready providers adds no virtual rows.
- Kimi route: an isolated task reaches a loopback OpenRouter tripwire; no external provider is contacted.
- Claude route: an isolated Fable task binds and reads back as `claude-code-local`; the exact pinned Agent SDK imports and its installed type contract contains the configured sandbox, effort, persistence, and settings options. The signed core exposes `thread/inject_items`. No inference or OS-sandbox execution is started for this structural proof.
- Accounts: reset, uncertainty, no-credit fallback, candidate ranking, switch, restoration, and desktop-restart behavior use only synthetic accounts and fake app servers.
- Pro browser skill: private creation, owner-only permissions, URL sanitization, transition invariants, compare-and-swap rejection, invalid-artifact handling, and symlink refusal use only synthetic local state. No browser or provider action is part of this deterministic gate.
- Heavy skill: the portable two-file bundle, explicit activation, authority boundary, root-owned synthesis, convergence stop, partial-result failure boundary, and public metadata are source-validated. This proves the coordination contract, not that any future invocation obtained independent evidence or multi-model confidence.
- Entropy skill: the portable three-file bundle, frozen evaluator and merge rules, shared evidence packet, provider-routing privacy gate, lane blindness, evidence semantics, and public metadata are source-validated. This proves the search contract, not current provider availability, statistical independence, or the quality of a future run.
- Luna worker: a fake-executable suite proves the exact child arguments, private temporary-home shape, auth-link validation, prompt confinement, configured executable selection, raw output, return codes, signal normalization, and ordinary error cleanup. Deterministic helper coverage proves that the liveness emitter waits for its interval, writes only the fixed content-free stderr line, stops on its event, and exits harmlessly if the stderr sink closes; existing fake-child coverage preserves one-shot prompt delivery and the real child status. The line is not completion proof. Lifecycle tests prove the stable installed command and exact skill-link ownership. For this change, a clean installed-wheel canary held a real child silent through two 30-second intervals in the actual PTY, observed exactly two fixed liveness lines, matched the 51-byte stdin prompt digest, propagated the child's exact exit `23`, used a mode-0700 temporary Codex home, and left neither the child nor that home behind. The prior release gate separately ran a clean installed-wheel canary against signed Codex `0.146.0-alpha.9.2` that visibly selected `gpt-5.6-luna`, max effort, no approvals, and workspace-write; exactly one child received the prompt on stdin, created only the requested 8-byte `LUNA-OK\n` file, returned `DONE-7f3a`, and left no child or temporary Codex home behind. Its final hostile-routing canary through the installed stable command produced the exact model response `ROUTER-INSTALLED-FINAL` with no collaboration or subagent-router error.
- Current Luna lifecycle repair: the 31-test fake-executable suite passes from source on Python 3.12, 3.13, and 3.14 and from a clean installed wheel on Python 3.12. Real CLI readiness barriers prove launcher-only and launcher-process-group `SIGTERM`/`SIGINT` return 143/130, reap the direct child, kill a stubborn descendant, and remove the temporary Codex home. A signal injected during liveness-thread finalization maps to shell status and restores both prior handlers; normal direct-child exit kills an unexpected residual process group while preserving the direct child's status. Owner-only and worker-cwd prompt checks fail before spawn.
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
- the Luna installer now attests the active Codex home, retires its prior owned link when the home changes, records ownership before linking, preserves existing Codex-home permissions, and shell-quotes the exact interpreter path. User-site data-file layouts remain outside the documented virtual-environment install contract.

The external evidence packet records the final commit, artifact digests, and final Fable verdict; those values cannot be embedded in the tree they identify without invalidating the freeze.

## Deliberately not claimed

- No real OpenAI account was switched and no real banked reset was consumed.
- No live Kimi inference was purchased by the release gate.
- No live Claude-in-Codex inference, OS-sandbox enforcement, interrupt, or restart/resume canary was run. The independent Fable adviser is a separate direct read-only review and does not prove those bridge behaviors.
- The Luna canary did not force an authentication-token refresh. File-backed auth is pinned and the post-exit symlink check passed, but that compatibility boundary must be revalidated after a Codex upgrade. The launcher does not claim protection against same-user malware, a signal in the narrow child-construction window, or cleanup after an uncatchable launcher `SIGKILL`.
- The private source skill previously passed an authenticated browser canary, but this portable public snapshot has not sent a live ChatGPT prompt. It contains no conversation URL, account identity, transcript, or canary artifact.
- The repository is public on GitHub. No package registry artifact, version tag, or GitHub release has been published.

Those actions affect real accounts, provider consumption, or public visibility and require their own exact authorization.
