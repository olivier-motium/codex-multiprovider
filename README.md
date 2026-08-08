# codex-multiprovider

Use Kimi K3, DeepSeek V4 Flash, and Claude inside Codex. Add exact-exhaustion account switching, Fable 5 Max review, and private ChatGPT Pro handoffs without modifying the signed app.

`codex-multiprovider` is an unofficial, macOS-first toolkit. Provider routing and verified account handoff stay local. Its Codex skills add outcome-driven delivery, bounded parallel investigation, a wider search protocol, visible Luna, Opus, and DeepSeek task orchestration, agent-readable onboarding, and a small private checkpoint between the browser and Codex.

## What it gives you

- **More models in the Codex picker.** Use Kimi K3 and DeepSeek V4 Flash through OpenRouter or Claude Sonnet, Opus, and Fable through your local Claude Code runtime. Stock OpenAI models continue through the signed Codex core.
- **Account continuity at actual exhaustion.** Once OpenAI reports that the active account's weekly allowance is 100% used, the watcher can consume one explicitly enabled banked reset or switch to another pre-registered account you control. It does nothing while capacity remains.
- **A hard-to-please second opinion.** Run an exact Fable 5 Max adviser with read-only tools, max effort, no session persistence, and a required final verdict.
- **Outcome-driven delivery.** Ship one requested outcome as one delivery and one pull request, using only the checks, review, and orchestration that materially serve it.
- **Visible Luna implementation tasks.** When work already has independent tracks, one Sol task creates visible Luna Max tasks with exact ownership and integrates their results into one delivery.
- **Native Opus implementation tasks.** When an independent track benefits from the app-native Claude Opus route, one Sol task creates visible `claude-opus-5` tasks at xhigh effort, keeps follow-ups in the same task, and integrates the exact results into one delivery.
- **Native DeepSeek implementation tasks.** The same ownership, continuation, event-driven wait, fail-closed availability, and integration contract is available for visible `deepseek/deepseek-v4-flash` tasks at max effort. This is orchestration parity, not a model-quality claim.
- **Parallel evidence when it earns its keep.** Explicitly invoke Heavy to split a question into distinct evidence lanes while one root agent owns judgment and stops when the evidence converges.
- **A wider solution search without novelty theatre.** Invoke Entropy to run mechanically blind, semantically distinct lanes, then converge through one frozen evaluator and real-world evidence.
- **A clean Codex ↔ ChatGPT Pro handoff.** Start or resume a Pro browser conversation and leave a small private checkpoint for the next Codex session instead of carrying a transcript through the repository.

The bridge attaches through Codex's external CLI path. It does not modify the signed application bundle. The OpenRouter API key is stored in the owner-only mode-0600 bridge configuration; diagnostics and other public responses expose only bounded status.

This project is not affiliated with or endorsed by OpenAI, Anthropic, Moonshot AI, or OpenRouter. Product names are used only to describe interoperability.

See [the architecture](docs/architecture.md), [agent onboarding](skills/codex-multiprovider-onboard/SKILL.md), [account-continuity contract](docs/account-continuity.md), [outcome-driven delivery contract](skills/outcome-driven-delivery/SKILL.md), [Luna orchestration contract](skills/luna-orchestrator/SKILL.md), [Opus orchestration contract](skills/opus-orchestrator/SKILL.md), [DeepSeek orchestration contract](skills/deepseek-orchestrator/SKILL.md), [Heavy contract](skills/heavy/SKILL.md), [Entropy contract](skills/entropy/SKILL.md), and [Pro browser skill contract](docs/chatgpt-pro-browser.md).

## Status

This repository is the `0.1.3` alpha release. Provider routing is the primary release surface. Account continuity is included as an opt-in preview; installation never arms or starts it.

Stock OpenAI passthrough, installation, model discovery, task binding, and fail-closed provider routing have been tested against the signed Codex core. Kimi reached a local loopback tripwire without buying inference. A live app-native `claude-opus-5` XHigh turn completed genuine Claude-native WebSearch work. Treat the route as alpha: require a green `doctor` result and a version-coherent Desktop before using task output as acceptance evidence.

The bundled delivery, Luna, Opus, DeepSeek, Heavy, Entropy, onboarding, and ChatGPT Pro skills are source-distributed under `skills/`. Installation links exactly the Luna, Opus, and DeepSeek orchestrators into Codex, preserving any separately owned global delivery skill. The orchestrators load the delivery skill first and activate only for an explicit orchestration request or multiple already-independent implementation tracks; otherwise Sol works directly. Heavy remains an explicit read-only coordination method, not a model router or a claim of multi-model confidence. Entropy engineers distinct search lanes but never claims statistical independence or substitutes model confidence for evidence. The Pro helper is locally validated, but browser model labels and authenticated state are always re-read live; the artifact is continuity state, never provider proof.

## Install

You need the Codex desktop CLI, plus an OpenRouter credential when using Kimi or DeepSeek, and/or a local Claude Code installation for Claude. Heavy uses Codex delegation only when the task already permits it. The Pro skill separately requires an already-authenticated ChatGPT browser session.

```bash
python3 -m venv .venv
.venv/bin/pip install .
.venv/bin/codex-multiprovider install
.venv/bin/codex-multiprovider doctor
```

The installer prints the `CODEX_CLI_PATH` value to configure, plus a stable
`cli_path` that does not depend on an activated virtual environment. It also
installs the Luna, Opus, and DeepSeek orchestrator skills as owned links under the active
Codex home. It does not alter the signed application bundle or change accounts.

`doctor` validates the on-disk bridge, the live Desktop process tree, and the
running-versus-on-disk Codex Framework version. It fails closed when Sparkle has
replaced the application bundle beneath a running process, multiple framework
versions are visible, or the running version cannot be observed. Fully quit and
reopen the app at a chosen moment before dispatch or acceptance; evidence collected
from a version-incoherent process is invalid. The live mux also refuses new thread
or turn starts if the application bundle changes after it launched, preventing more
work from entering a stale runtime. If Codex was already open when the
wrapper or provider configuration changed, `doctor` likewise reports the running
app-server as stale instead of treating a valid on-disk install as live proof.
It also fails if the superseded `codex-kimi-k3-adapter` login activator or
15-minute catalog refresher is still enabled. Those legacy jobs start competing
app servers and must be retired once this wrapper owns the Desktop route:

```bash
launchctl disable "gui/$(id -u)/com.olivier.codex-kimi-k3-adapter"
launchctl disable "gui/$(id -u)/com.olivier.codex-kimi-k3-refresh"
launchctl bootout "gui/$(id -u)" "$HOME/Library/LaunchAgents/com.olivier.codex-kimi-k3-adapter.plist"
launchctl bootout "gui/$(id -u)" "$HOME/Library/LaunchAgents/com.olivier.codex-kimi-k3-refresh.plist"
```

The separate OpenRouter credential broker and compatibility proxy are not app-server
owners and are left untouched.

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
codex-multiprovider config set openrouter-api-key "$OPENROUTER_API_KEY"
codex-multiprovider config set claude-cli /absolute/path/to/claude
codex-multiprovider config set claude-config-dir /absolute/path/to/claude-profile
codex-multiprovider doctor
```

The API key is stored in the owner-only mode-0600 configuration file. If the key is currently available through a command instead, use the optional one-time import path:

```bash
codex-multiprovider config set openrouter-credential-command "op read op://vault/item/credential"
codex-multiprovider credentials import-openrouter
```

The import reads the command once, stores the returned key in `config.json`, and clears the command. CLI, doctor, and acceptance output expose only configured/unavailable status; they never print the key.

## Adviser

```bash
codex-multiprovider adviser fable --prompt-file review.md
```

Use the adviser when you want an independent release, architecture, or code review that is explicitly biased against unnecessary abstraction and dead code. It invokes the exact `claude-fable-5` model at max effort, permits only read-only inspection tools, disables persistence, and continues until `FABLE_VERDICT` is complete.

## Visible Luna Max orchestration

Use `$luna-orchestrator` when you explicitly want orchestration or when the
requested outcome already contains at least two implementation tracks that can
run concurrently without sharing unfinished files. One Sol task owns the
outcome, dependencies, approvals, and final integration. It creates one visible
`gpt-5.6-luna` task at max effort per track, waits through the app's task
lifecycle, and integrates every result into the same delivery and pull request.

Do not split work merely to justify orchestration. A single track stays with
Sol. If visible task creation is unavailable, Sol works directly. The toolkit no
longer provides a detached Luna worker or hidden implementation-subagent route.
Luna availability comes from the app-native `create_thread` model catalog, not
the hidden `spawn_agent` model list. When that catalog lists `gpt-5.6-luna`, the
orchestrator creates the visible task at `max` effort; hidden Sol, Terra, or
Entropy lanes never substitute for it.

## Native Opus XHigh orchestration

Use `$opus-orchestrator` when you explicitly want native Claude Opus
orchestration or when the requested outcome already contains at least two
independent tracks that can run concurrently without sharing unfinished files.
Sol owns the outcome and integration. The skill creates one visible
app-native `claude-opus-5` task per track at `xhigh` effort, with an exact
owner, direct check, and stop line.

Wait through the app-native task lifecycle, and send follow-ups to the same
task rather than creating a replacement. Direct Sol implementation is the only
fallback, and is used only when native task creation is unavailable or an
actual visible creation call fails. Hidden workers, Luna, Terra, and other
provider routes do not substitute for the native Opus task.

Run `doctor` immediately before dispatch and acceptance. The signed app-server
has hardcoded 10-second shutdown bounds. Never block an app-native wait for 8
seconds or longer: use immediate task snapshots (`timeoutMs: 0`) or bounded
sub-8-second reads, yielding between useful polls. Do not wrap an app-native
wait in a generic tool runner. On shutdown, the mux overwrites a private, payload-free
64-event RPC envelope trace at
`~/.codex-multiprovider/diagnostics/desktop-transport-last.json`.

## Native DeepSeek V4 Flash orchestration

Use `$deepseek-orchestrator` when you explicitly want visible DeepSeek
orchestration or when independent tracks are deliberately assigned to it. The
skill gives DeepSeek the same task ownership, direct-check, stop-line,
same-thread continuation, event-driven wait, integration, and fail-closed
availability contract as Opus. It selects the exact
`deepseek/deepseek-v4-flash` model at `max` effort from the destination host's
live app-native catalog.

This guarantees orchestration controls, not equal reasoning quality. If the
model is missing, run `doctor`, fully quit and reopen Codex after install, and
re-read the catalog. Never silently substitute another model.

## Codex skills

`codex-multiprovider install` installs the Luna, Opus, and DeepSeek orchestrator skills without overwriting an
existing path. From a repository checkout or unpacked source distribution, link
the delivery, Heavy, Entropy, and ChatGPT Pro skills explicitly when they are not
already present:

```bash
mkdir -p "${CODEX_HOME:-$HOME/.codex}/skills"
ln -s "$PWD/skills/outcome-driven-delivery" \
  "${CODEX_HOME:-$HOME/.codex}/skills/outcome-driven-delivery"
ln -s "$PWD/skills/heavy" \
  "${CODEX_HOME:-$HOME/.codex}/skills/heavy"
ln -s "$PWD/skills/entropy" \
  "${CODEX_HOME:-$HOME/.codex}/skills/entropy"
ln -s "$PWD/skills/chatgpt-pro-browser" \
  "${CODEX_HOME:-$HOME/.codex}/skills/chatgpt-pro-browser"
ln -s "$PWD/skills/luna-orchestrator" \
  "${CODEX_HOME:-$HOME/.codex}/skills/luna-orchestrator"
ln -s "$PWD/skills/opus-orchestrator" \
  "${CODEX_HOME:-$HOME/.codex}/skills/opus-orchestrator"
ln -s "$PWD/skills/deepseek-orchestrator" \
  "${CODEX_HOME:-$HOME/.codex}/skills/deepseek-orchestrator"
```

Restart Codex after adding a skill. If its destination exists, the link command fails instead of replacing it.

Invoke `$outcome-driven-delivery` for every substantive build, fix, ship, finish, or delivery request. The Luna, Opus, and DeepSeek orchestrators load it before dispatch and cannot add milestones, reviews, checks, packets, or pull requests. Invoke `$heavy` only when distinct evidence lanes can improve the answer. It keeps synthesis with one root agent, uses read-only workers, and does not expand the task's write or external-action authority. Invoke `$entropy` when a consequential problem needs genuinely different hypotheses before evidence-based convergence; it freezes the evaluator, shared inputs, data routes, and merge rules before generation. The Pro skill requires Codex's supported Computer Use skill and an already-authenticated ChatGPT browser session.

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
