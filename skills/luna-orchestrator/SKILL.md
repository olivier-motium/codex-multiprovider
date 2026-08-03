---
name: luna-orchestrator
description: Use visible GPT-5.6 Luna Max Codex tasks for two or more already-independent implementation tracks while one Sol task owns the outcome and integration. Use when the user explicitly asks for orchestration or the requested outcome already contains concurrent non-overlapping tracks.
---

# Visible Luna task orchestration

Load and follow `$outcome-driven-delivery` before dispatch. This skill chooses
the execution shape only; it never changes that skill's one-request,
one-delivery, one-pull-request, single-check, review, approval, stopping, or
packet rules.

Keep GPT-5.6 Sol accountable for the requested outcome, scope, dependencies,
approvals, and final integration. Orchestrate only when the user asks or when at
least two implementation tracks already exist and can run concurrently without
waiting for each other's unfinished files. Do not split work to manufacture that
condition. Otherwise, Sol implements directly.

When orchestration applies and the active Codex surface can create visible tasks:

1. Create one visible task per non-overlapping track using `gpt-5.6-luna` at
   `max` reasoning effort.
2. Give each task an exact outcome, workspace or worktree, owned files or
   subsystem, relevant constraints, one direct check, and a stop line.
3. Keep all workers inside the same user request, delivery, and pull request.
   Workers do not create durable outcomes, milestones, reviews, or pull requests.
4. Use event-driven task waits. Intervene only for scope drift, a dependency
   handoff, an approval or blocker, or final integration.
5. After terminal handback, Sol inspects the exact diff and direct check, resolves
   integration conflicts, and owns the final result.

Resolve Luna availability only from the app-native visible `create_thread`
model catalog on the destination host. The hidden `spawn_agent` or collaboration
model list is a different surface and is never evidence that visible Luna is
unavailable. If `gpt-5.6-luna` is listed, create the visible task with that exact
model and `max` effort. Treat Luna as unavailable only when it is absent from
that app-native catalog or an actual visible Luna creation call fails.

Do not use detached workers, raw `codex exec`, hidden implementation subagents,
continuous polling, supervision agents, goal-continuation tools, or extra reviews
to recreate this pattern. Hidden subagents remain suitable only for short
read-only research or an explicitly requested review; they never substitute for
a requested Luna implementation track. If an app-native visible Luna task is
actually unavailable or its creation fails, Sol implements directly.

Task creation never expands filesystem, provider, credential, approval, GitHub,
or external-action authority. A worker stops at the same authority boundary as
the orchestrator.
