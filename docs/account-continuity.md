# Account continuity

Account continuity keeps Codex usable after one of your own accounts reaches its weekly limit. It waits for provider-reported exhaustion, then uses an explicitly enabled banked reset or hands off to another pre-registered account you control.

Each account keeps its own billing, subscription, workspace, history, and allowance. The module does not merge them, rotate early, create accounts, or share access.

## Decision order

1. Observe the active account and its weekly allowance read-only.
2. While capacity remains, take no action.
3. At provider-reported exhaustion, consume one banked reset only when the operator explicitly armed that policy.
4. If no reset is available or the policy is disabled, switch to the next eligible pre-registered account.
5. Prove the active identity and refreshed capacity before reporting success.

The automatic switch also proves the currently active identity is one of those registered profiles. Logging into a different account after arming stops the handoff instead of overwriting that account's authentication.

Before account switching can be armed, every registered profile must participate in a successful supervised `prove-switch-and-restore` run. The proof covers both directions and leaves the original profile active. Reset-only operation with fewer than two profiles does not require a switch proof.

For automatic desktop continuity, run `accounts watch --restart-desktop` after arming. The restart flag authorizes the watcher to quit exactly one detected ChatGPT or Codex desktop process only when an exhausted account must be replaced, then reopen it after the new or restored identity is verified. It is not an install-time default.

## Exclusions

- no account creation;
- no credential sharing or access pooling;
- no accounts the operator does not control;
- no early-threshold rotation;
- no OpenRouter multi-account rotation;
- no claim that a consumed reset can be rolled back;
- no automatic arming during install.

[OpenAI documents separate-account switching](https://help.openai.com/en/articles/20001068-use-multiple-accounts-with-account-switching) on ChatGPT web. It does not currently document Codex desktop switching or automatic handoff after exhaustion. This module is unofficial interoperability, not an endorsed way to bypass a limit.
