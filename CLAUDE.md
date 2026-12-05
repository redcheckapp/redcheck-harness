# redcheck-harness

Agent-agnostic harness for RedCheck (specs + contracts enforced outside the model, day and night sprints). See `README.md` for the map and the roadmap.

## How we work in this repo

- Everything in the repo is written **in English**: code, comments, docs, commit messages.
- This is a **learning project**: it is built iteratively and by hand with the user. Move forward one roadmap iteration at a time, explaining why each piece exists before writing it. Don't jump ahead or generate code all at once.
- The core is **Python 3.10+ using only the standard library**. No dependencies unless explicitly agreed (planned exception: the model provider's SDK in iteration 0).
- Anything specific to a harness (Claude Code, Codex, OpenCode…) goes in `adapters/`, never in the core.
- The gate fails closed: on any error or ambiguity, it denies.
- The agent can never approve or widen its own contracts.
- **Public** repo: no secrets, real data or personal paths in the code.
