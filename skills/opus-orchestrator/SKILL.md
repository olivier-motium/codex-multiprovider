---
name: opus-orchestrator
description: Use visible app-native Claude Opus 5 Max Codex tasks for two or more already-independent implementation tracks while one Sol task owns the outcome and integration. Use when the user explicitly asks for Opus orchestration or the requested outcome already contains concurrent non-overlapping tracks.
---

# Visible Claude Opus task orchestration

Load and follow `$outcome-driven-delivery` before dispatch. This skill chooses
the execution shape only; it never changes that skill's one-request,
one-delivery, one-pull-request, single-check, review, approval, stopping, or
packet rules.

Keep GPT-5.6 Sol accountable for the requested outcome, scope, dependencies,
approvals, and final integration. Orchestrate only when the user asks or when at
least two independent implementation tracks already exist and can run without
sharing unfinished files. Do not split work to manufacture that condition.
Otherwise, Sol implements directly.

When orchestration applies and the active Codex surface can create visible
tasks:

1. Create one visible app-native task per independent, non-overlapping track
   with the exact `claude-opus-5` model at `max` reasoning effort. `max` is the
   SOTA setting for this route and is stronger than `xhigh`; never silently
   downgrade the task to `xhigh` or another model.
2. Give every task an exact workspace or worktree, owned files or subsystem,
   one direct check, and a stop line. Keep these as explicit prompt lines:
   `Ownership: <exact files or subsystem>`, `Check: <one direct command or
   observable>`, and `Stop: <after the check or at the first blocker>`. The
   task owns only that scope.
3. Keep all tasks inside the same user request, delivery, and pull request.
   Workers do not create durable outcomes, milestones, reviews, or pull
   requests. Sol remains the integrator and inspects each exact diff and check
   before accepting it.
4. Use event-driven waits through the app task lifecycle. Wait on the visible
   task thread(s), not fixed sleeps or repeated polling. Intervene only for
   scope drift, a dependency handoff, an approval or blocker, or final
   integration.
5. Send a follow-up through the same task/thread (the app's
   `send_message_to_thread` surface) when more work is needed. Preserve its
   existing `claude-opus-5` and `max` settings; do not create a replacement
   task merely to continue the same track.

Resolve availability only from the app-native visible task-creation surface and
its destination-host model catalog/account route. The hidden subagent model
list is not evidence that native Opus is unavailable. If the catalog exposes
`claude-opus-5`, create the task with that exact model and `max` effort. Direct
Sol implementation is the only fallback, and is activated only when the
app-native task-creation surface is unavailable or an actual visible task
creation call fails. Do not substitute a hidden worker, Luna, Terra, or another
provider.

Do not use detached workers, raw `codex exec`, hidden implementation
subagents, continuous polling, supervision agents, goal-continuation tools, or
extra reviews to recreate this pattern. A worker stops at the same authority
boundary as Sol; task creation does not expand filesystem, provider,
credential, approval, GitHub, or external-action authority.
