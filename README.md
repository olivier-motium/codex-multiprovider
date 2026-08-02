# codex-multiprovider

Use Kimi K3 and Claude inside Codex. Add exact-exhaustion account switching, Fable 5 Max review, and private ChatGPT Pro handoffs without modifying the signed app.

`codex-multiprovider` is an unofficial, macOS-first toolkit. Provider routing and verified account handoff stay local. Its four Codex skills add bounded parallel investigation, an evidence-based wider search protocol, a default Luna Max implementation lane, and a small private checkpoint between the browser and Codex.

## What it gives you

- **More models in the Codex picker.** Use Kimi K3 through OpenRouter or Claude Sonnet, Opus, and Fable through your local Claude Code runtime. Stock OpenAI models continue through the signed Codex core.
- **Account continuity at actual exhaustion.** Once OpenAI reports that the active account's weekly allowance is 100% used, the watcher can consume one explicitly enabled banked reset or switch to another pre-registered account you control. It does nothing while capacity remains.
- **A hard-to-please second opinion.** Run an exact Fable 5 Max adviser with read-only tools, max effort, no session persistence, and a required final verdict.
- **A bounded implementation lane.** When a Sol root delegates a non-trivial implementation slice, use the configured Luna Max worker with an explicit file and proof boundary.
- **Parallel evidence when it earns its keep.** Explicitly invoke Heavy to split a question into distinct evidence lanes while one root agent owns judgment and stops when the evidence converges.
- **A wider solution search without novelty theatre.** Invoke Entropy to run mechanically blind, semantically distinct lanes, then converge through one frozen evaluator and real-world evidence.
- **A clean Codex ↔ ChatGPT Pro handoff.** Start or resume a Pro browser conversation and leave a small private checkpoint for the next Codex session instead of carrying a transcript through the repository.

The bridge attaches through Codex's external CLI path. It does not modify the signed application bundle. Provider credentials stay in their native stores or come from a command you choose, and returned secrets are never persisted.

The Luna worker uses only the configured `real_codex` executable. It validates the inherited Codex `auth.json` metadata, then gives the child a mode-0700 temporary `CODEX_HOME` containing only an `auth.json` symlink; it does not copy or parse auth bytes. Project and host instructions are deliberately not auto-injected, including `AGENTS.md` and resident skills. The parent prompt must carry the relevant constraints.

This project is not affiliated with or endorsed by OpenAI, Anthropic, Moonshot AI, or OpenRouter. Product names are used only to describe interoperability.

See [the architecture](docs/architecture.md), [account-continuity contract](docs/account-continuity.md), [Luna worker contract](skills/luna-worker/SKILL.md), [Heavy contract](skills/heavy/SKILL.md), [Entropy contract](skills/entropy/SKILL.md), [Pro browser skill contract](docs/chatgpt-pro-browser.md), and [release proof boundaries](RELEASE_READINESS.md).

## Status

This repository is a `0.1.0` alpha release candidate. Provider routing is the primary release surface. Account continuity is included as a separately gated preview; installation never arms or starts it.

Stock OpenAI passthrough, installation, model discovery, task binding, and fail-closed provider routing have been tested against the signed Codex core. Kimi reached a local loopback tripwire without buying inference. Claude's SDK, approval projection, and history-injection contract are structurally validated, but a live Claude-in-Codex inference and OS-sandbox canary has not run. Treat the Claude route as experimental until you complete the supervised gate in `RELEASE_READINESS.md`.

The bundled Luna, Heavy, Entropy, and ChatGPT Pro skills are source-distributed under `skills/`. Installation links Luna into Codex as the default for bounded non-trivial implementation slices delegated by a Sol root. Heavy remains an explicit coordination method, not a model router or a claim of multi-model confidence. Entropy engineers distinct search lanes but never claims statistical independence or substitutes model confidence for evidence. The Pro helper is locally validated, but browser model labels and authenticated state are always re-read live; the artifact is continuity state, never provider proof.

## Install

You need the Codex desktop CLI, plus an OpenRouter credential for Kimi and/or a local Claude Code installation for Claude. Heavy uses Codex delegation only when the task already permits it. The Pro skill separately requires an already-authenticated ChatGPT browser session.

```bash
python3 -m venv .venv
.venv/bin/pip install .
.venv/bin/codex-multiprovider install
.venv/bin/codex-multiprovider doctor
```

The installer prints the `CODEX_CLI_PATH` value to configure, plus a stable
`worker_cli_path` that does not depend on an activated virtual environment. It
also installs the Luna skill as an owned link under the active Codex home. It
does not alter the signed application bundle or change accounts.

To expose that wrapper to Codex Desktop for the current macOS login session, use the exact path printed by `install`, then fully quit and reopen ChatGPT/Codex:

```bash
launchctl setenv CODEX_CLI_PATH "$HOME/.codex-multiprovider/install/codex-multiprovider-codex"
```

This environment setting is intentionally separate from installation. Revert it before uninstalling:

```bash
launchctl unsetenv CODEX_CLI_PATH
.venv/bin/codex-multiprovider uninstall
```

## Provider configuration

```bash
source .venv/bin/activate
codex-multiprovider config set real-codex /absolute/path/to/codex
codex-multiprovider config set openrouter-credential-command "op read op://vault/item/credential"
codex-multiprovider config set claude-cli /absolute/path/to/claude
codex-multiprovider config set claude-config-dir /absolute/path/to/claude-profile
codex-multiprovider doctor
```

The 1Password example is optional. Any command that prints only the credential to stdout can be used. The bridge never persists the returned secret.

## Adviser

```bash
codex-multiprovider adviser fable --prompt-file review.md
```

Use the adviser when you want an independent release, architecture, or code review that is explicitly biased against unnecessary abstraction and dead code. It invokes the exact `claude-fable-5` model at max effort, permits only read-only inspection tools, disables persistence, and continues until `FABLE_VERDICT` is complete.

## Luna Max worker

For a bounded non-trivial implementation slice delegated by a Sol root, route the work through Luna Max. It is the default implementation subagent whenever delegation is useful and the slice does not still require architectural judgment:

```bash
prompt_file="$(mktemp /private/tmp/codex-luna-prompt.XXXXXX)"
printf '%s\n' 'bounded outcome, allowed files, checks, and stop line' >"$prompt_file"
chmod 600 "$prompt_file"
trap 'rm -f -- "$prompt_file"' EXIT
"$HOME/.codex-multiprovider/install/codex-multiprovider" worker luna \
  start --cwd "$PWD" --prompt-file "$prompt_file"
rm -f -- "$prompt_file"

# Re-read the durable handback at any later checkpoint.
"$HOME/.codex-multiprovider/install/codex-multiprovider" --json \
  worker luna status --cwd "$PWD"
```

The prompt must state the outcome, exact allowed files, relevant constraints,
checks, and stop line. Use the absolute `worker_cli_path` returned by install,
never raw `codex exec`. The Sol root retains judgment and authority; it must
inspect the diff and proof before claiming success. Pass the clean worktree root
as `--cwd`; the launcher rejects private prompt files resolving inside that
directory.

Project and host instructions are deliberately not auto-injected. The parent prompt carries the relevant constraints, which keeps the worker's scope explicit and reviewable. Rerun strict-config checks and a live canary after Codex upgrades because this route depends on the installed Codex behavior and model/config surface.

`start` transfers the prompt and inherited worktree lock to a detached local
supervisor before returning. The initiating shell, PTY, tool cell, or runner may
then exit without terminating Luna. The canonical worktree path is the durable
handle: use `status --cwd` at useful checkpoints and `cancel --cwd` only for an
explicit stop. There is no worker-runtime timeout, so elapsed time and silence
never become failure. Do not launch a duplicate or edit Luna-owned files while
status is `starting`, `running`, or `orphaned`, or while a cancel request is
pending; read-only inspection is allowed.

Private atomic status records distinguish `succeeded`, `failed`, `cancelled`,
and `interrupted`. A kernel lock admits exactly one generation for a worktree,
and cancellation is bound to that generation so it cannot cross into a newer
job. `status` reconciles owner loss against a fresh lock-protected read. If the
detached supervisor is lost while its committed process-group witness still
holds the owner lock, the job is reported as `orphaned`; verified `cancel`
terminates that exact group even if the primary worker already exited. Otherwise
the job becomes `interrupted`, and Sol inspects the preserved diff before
deciding whether a remaining-delta retry has material value.

Divide checks into Luna worker-safe checks and Sol-owned host-only proof or
separately authorized provider/device checks. Do not ask the sandboxed worker to
prove inaccessible localhost databases, providers, emulators, deployments, or
similar host/device behavior. Explicit cancellation is observed by the detached
supervisor, which sends `SIGTERM` to the verified primary worker, then sends
`SIGKILL` to its witness-anchored process group after the worker exits or a
one-second grace window elapses. It reaps the direct child and removes the
temporary authentication home. Catchable signals delivered to the detached
supervisor follow the same controlled cleanup path. The job record persists no
prompt or worker output; the worktree diff and terminal status are the handback.
This launcher does not claim protection against same-user malware or recovery
from damage already written by a worker before an explicit cancellation.

## Codex skills

`codex-multiprovider install` installs the Luna skill without overwriting an
existing path. From a repository checkout or unpacked source distribution, link
the optional Heavy, Entropy, and ChatGPT Pro skills explicitly:

```bash
mkdir -p "${CODEX_HOME:-$HOME/.codex}/skills"
ln -s "$PWD/skills/heavy" \
  "${CODEX_HOME:-$HOME/.codex}/skills/heavy"
ln -s "$PWD/skills/entropy" \
  "${CODEX_HOME:-$HOME/.codex}/skills/entropy"
ln -s "$PWD/skills/chatgpt-pro-browser" \
  "${CODEX_HOME:-$HOME/.codex}/skills/chatgpt-pro-browser"
```

Restart Codex after adding a skill. If its destination exists, the link command fails instead of replacing it.

Invoke `$heavy` only when distinct evidence lanes can improve the answer. It keeps synthesis with one root agent, prefers read-only workers, and does not expand the task's write or external-action authority. Invoke `$entropy` when a consequential problem needs decorrelated hypotheses before evidence-based convergence; it freezes the evaluator, evidence packet, data routes, and merge rules before generation. The Pro skill requires Codex's supported Computer Use skill and an already-authenticated ChatGPT browser session. See [the Heavy contract](skills/heavy/SKILL.md), [Entropy contract](skills/entropy/SKILL.md), and [Pro browser contract](docs/chatgpt-pro-browser.md).

## Account continuity

Account continuity keeps Codex available across your own separately entitled accounts without rotating early or merging allowances. Setup is deliberately explicit:

```bash
codex-multiprovider accounts register --name primary --auth-file /secure/primary/auth.json
codex-multiprovider accounts register --name secondary --auth-file /secure/secondary/auth.json
codex-multiprovider accounts activate secondary --confirm-account-mutation
codex-multiprovider accounts prove-switch-and-restore --target secondary --restart-desktop --confirm-account-mutation
codex-multiprovider accounts arm --use-banked-reset --confirm independent-accounts
codex-multiprovider accounts watch --restart-desktop
```

`cycle` and `watch` do nothing while the active account still has capacity. At actual exhaustion they consume one available banked reset only when explicitly armed; otherwise they hand off to the eligible pre-registered account with the most remaining capacity. Every profile must first pass a supervised switch-and-restore proof. Automatic switching refuses to overwrite an unregistered active identity. Manual `activate --confirm-account-mutation` is the operator-controlled exception. `--restart-desktop` permits the watcher to quit exactly one detected ChatGPT or Codex app, perform the atomic verified handoff, and reopen it. Without that flag, a running desktop makes mutation fail closed. Installation neither arms nor starts the watcher.

[OpenAI currently documents account switching](https://help.openai.com/en/articles/20001068-use-multiple-accounts-with-account-switching) on ChatGPT web, not Codex desktop or automatic exhaustion handling. This project preserves account separation and does not merge subscriptions or allowances. See [docs/account-continuity.md](docs/account-continuity.md).

## Development

```bash
python -m pytest
ruff check .
python -m build
```

Read `AGENTS.md` before contributing. This repository intentionally rejects private-format compatibility, speculative abstractions, and dead code.
