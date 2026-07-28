# Contributing

Keep each change focused on one observable outcome. Start with a failing test or explicit acceptance condition, implement the smallest coherent fix, and delete the superseded path in the same change.

Before review:

1. Run the canonical gate in `AGENTS.md`.
2. Review the full diff, including generated lockfiles.
3. State which layer was proved: source, artifact, installed, or live provider.
4. State what was removed or why no deletion was appropriate.
5. Disclose any compatibility behavior and the released contract requiring it.

Do not submit real credentials, transcripts, provider payloads, account identifiers, or machine-specific paths.

## Commit identity

The retired `markov-kernel` / `olivier@markov.bot` identity is rejected by the repository hook and CI. Contributors should use an email connected to their own GitHub account.

For the maintainer checkout, pin the repository-local identity and enable the checked-in hook:

```bash
git config --local user.name "Olivier Debeuf De Rijcker"
git config --local user.email "243932812+olivier-motium@users.noreply.github.com"
git config --local user.useConfigOnly true
git config --local core.hooksPath .githooks
```
