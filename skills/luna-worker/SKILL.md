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
  start \
  --cwd "/absolute/clean/worktree" \
  --prompt-file "/absolute/private/luna-prompt.md"
```

Use the absolute `worker_cli_path` printed by `codex-multiprovider install` when the
operator configured a non-default state root. Do not replace this command with
raw `codex exec`: the launcher pins `gpt-5.6-luna`, max
effort, workspace-write sandboxing, no approvals, ephemeral execution, the
configured real Codex executable, and the isolated authentication-safe home.
Pass the clean worktree root as `--cwd`; the launcher rejects private prompt
files resolving inside that directory.

`start` reads the owner-only prompt, transfers it through an anonymous pipe, and
returns after a detached supervisor owns the worktree job. Remove the temporary
prompt file immediately after that acknowledgement. The private job record
contains lifecycle metadata only; it persists neither prompt nor worker output.

## Operations contract

Exactly one detached job owns one worktree slice until terminal handback. The
canonical worktree path is its durable handle; the initiating tool cell, PTY,
shell, or upstream runner is disposable after `start` returns. Re-read state at
useful checkpoints with:

```bash
"$HOME/.codex-multiprovider/install/codex-multiprovider" --json \
  worker luna status --cwd "/absolute/clean/worktree"
```

There is no worker-runtime timeout. Silence and elapsed time mean pending, not
failure, and never authorize a duplicate launch, repeated process probing, or
Sol edits to Luna-owned files. Read-only inspection is allowed. States
`succeeded`, `failed`, `cancelled`, and `interrupted` are terminal. `orphaned`
means the detached supervisor was lost while the committed witness or worker
group still holds the owner lock; do not replace it until verified cancellation
or terminal reconciliation.

After an exact terminal failure, inspect the preserved diff before deciding on at
most a changed retry. A retry prompt carries the remaining delta and required
bounds, not a fresh orientation narrative. Divide checks into Luna worker-safe
checks and Sol-owned host-only proof or separately authorized provider/device
checks. Do not ask the sandboxed worker to run inaccessible localhost database,
provider, emulator, deployment, or similar proofs.

Cancel only when an explicit stop is warranted:

```bash
"$HOME/.codex-multiprovider/install/codex-multiprovider" --json \
  worker luna cancel --cwd "/absolute/clean/worktree"
```

Cancellation is bound to the current private job generation and cannot cross
into a replacement. The detached supervisor sends `SIGTERM` to the verified
primary worker, then sends `SIGKILL` to its witness-anchored process group after
the worker exits or a one-second grace window elapses. It reaps the direct child
and removes the temporary authentication home. A
catchable signal delivered directly to the supervisor follows controlled
cleanup. An uncatchable supervisor kill after witness commit produces truthful
`orphaned` status while the witness-anchored group retains the owner lock;
`cancel` signals that group only after high-resolution process-identity and
group-leader verification.

## Integrate

After terminal status, inspect repository status, every changed file, the exact diff, and the requested proof. Preserve useful partial work after a nonzero exit, but do not interpret process completion as implementation success. Sol decides what to fix, keep, or discard and reports only observed evidence.

If the same detached-job failure happens twice, stop retrying the same path and diagnose or change approach.
