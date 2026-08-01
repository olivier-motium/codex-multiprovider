---
name: luna-worker
description: Use Luna Max as the default implementation subagent for bounded non-trivial coding slices under a Sol root. Prefer this worker whenever delegation is useful and the slice no longer needs unresolved architectural judgment.
---

# Luna Max worker

## Outcome

Make Luna Max the first-choice implementation subagent while one Sol root owns the outcome and final integration.

Use this skill for every bounded non-trivial coding slice where delegation would materially help. Skip the handoff only when the edit is trivial, the implementation is inseparable from unresolved architecture, Luna is unavailable, the target is a dirty primary checkout, or another worker would violate existing ownership.

## Root authority

Sol owns framing, architecture, scope, tradeoffs, file ownership, review, and the final claim. Luna executes the supplied slice without redesigning the mission. Delegation does not authorize commits, pushes, pull requests, releases, provider actions, credential changes, or broader filesystem writes.

## Prepare the slice

Use a clean owned worktree. Give Luna one self-contained prompt containing:

- the concrete outcome;
- the exact allowed files or directories;
- the relevant technical and safety constraints;
- the observable proof to run;
- a clear stop line, including no commit or push unless separately authorized.

Include the project rules Luna actually needs because the isolated worker deliberately does not inherit host or project instructions. Do not include secrets, credentials, private provider content, or unrelated workspace context.

## Invoke the pinned worker

Prefer a temporary prompt file outside the repository, make it owner-only with
`chmod 600`, then run:

```bash
"$HOME/.codex-multiprovider/install/codex-multiprovider" worker luna \
  --cwd "/absolute/clean/worktree" \
  --prompt-file "/absolute/private/luna-prompt.md"
```

Use the absolute `worker_cli_path` printed by `codex-multiprovider install` when the
operator configured a non-default state root. Stdin is also supported. Do not
replace this command with raw `codex exec`: the launcher pins `gpt-5.6-luna`, max
effort, workspace-write sandboxing, no approvals, ephemeral execution, the
configured real Codex executable, and the isolated authentication-safe home.
Pass the clean worktree root as `--cwd`; the launcher rejects private prompt
files resolving inside that directory.

The launcher sets no wall-clock timeout, but an upstream runner may still signal
it. While the child remains pending, a daemon liveness thread waits 30 seconds
before each emission of exactly `codex-multiprovider: Luna worker active; no
completion claimed.` to stderr. The line is fixed and content-free, makes no
completion claim, and does not mask a genuine signal or nonzero exit.

## Operations contract

Exactly one launcher owns one slice until terminal handback. Retain and poll its
exact session handle; that handle is not an OS process ID. Liveness or silence
means pending, not failure, and never authorizes termination, duplicate launch,
repeated process probing, or Sol edits to Luna-owned files; read-only inspection
is allowed. If the exact launcher handle is irrecoverably lost, one bounded
read-only process check must positively confirm no worker remains; inspect
worktree status and diff separately. Elapsed time alone is not failure.

After an exact terminal failure, inspect the preserved diff before deciding on at
most a changed retry. A retry prompt carries the remaining delta and required
bounds, not a fresh orientation narrative. Divide checks into Luna worker-safe
checks and Sol-owned host-only proof or separately authorized provider/device
checks. Do not ask the sandboxed worker to run inaccessible localhost database,
provider, emulator, deployment, or similar proofs.

After child construction, parent `SIGTERM` or `SIGINT` is forwarded to the
isolated worker process group; remaining processes are SIGKILLed after a
one-second grace window and the direct child is reaped. Inspect the diff for
possible partial writes. The temporary authentication home is cleaned up after
ordinary, nonzero, catchable parent-signal, and spawn-error paths. A signal in
the narrow process-construction window or an uncatchable launcher SIGKILL remains
outside that guarantee.

## Integrate

After Luna returns, inspect repository status, every changed file, the exact diff, and the requested proof. Preserve useful partial work after a nonzero exit, but do not interpret process completion as implementation success. Sol decides what to fix, keep, or discard and reports only observed evidence.

If the same launcher failure happens twice, stop retrying the same path and diagnose or change approach. Remove the temporary prompt after the handoff when it is no longer needed.
