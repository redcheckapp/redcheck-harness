# redcheck-harness

Agent-agnostic harness for RedCheck (specs + contracts enforced outside the model, day and night sprints). See `README.md` for the overview.

## How we work in this repo

- Everything in the repo is written **in English**: code, comments, docs, commit messages.
- Commit messages always follow `type: what changed` (`feat:`, `fix:`, `docs:`, `test:`, `refactor:`, `chore:`…), as the gate requires of agents.
- Keep `README.md` up to date in the same change as each feature.
- This is a **learning project**: the user is learning how a harness works. Explain why each piece exists before writing it, and move one step at a time.
- The core is **Python 3.10+ using only the standard library**. No dependencies unless explicitly agreed.
- Anything specific to a harness (Claude Code, Codex, OpenCode…) goes in `adapters/`, never in the core.
- The gate fails closed: on any error or ambiguity, it denies.
- The agent can never approve or widen its own contracts.
- **Public** repo: no secrets, real data or personal paths in the code.
