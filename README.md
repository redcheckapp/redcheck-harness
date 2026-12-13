# redcheck-harness

Agent-agnostic harness for RedCheck: specs and contracts enforced outside the model, for day and night sprints.

> A **spec** says what to build. A **contract** says what the agent may do to build it: where it can write, which commands it can run, until when, and how we'll know it's done. Idea taken from [Yema](https://github.com/gonzalezpazmonica/yema).

## How it works

A model can't touch your files: it only asks for tools, and the harness (Claude Code, Codex, OpenCode) runs them. Those harnesses can run a hook before every tool call. Our hook is the **gate**: it checks each call against the active contract and denies anything outside it, with a reason the model reads.

```
model ──asks──► agent (Claude Code / Codex / OpenCode) ──hook──► adapter ──► gate ──► allow / deny
                                                                              │
                                                     active contract ─────────┤
                                                                              ▼
                                                                   evidence (hash-chained log)
```

- **Fail closed.** No contract means read-only. Any error or ambiguity means deny.
- **Only a person activates contracts.** An agent can write a draft; activating it requires typing its id at a terminal.
- **Commands are read like the shell reads them.** Operators outside quotes, `$` and backticks are denied. Git commands that print file contents must name their files.
- **Commits follow `type: what changed`** (`feat`, `fix`, `docs`, `test`, `refactor`, `chore`…). The gate denies any other commit message.
- **Commits on the agent's own branch don't ask.** The gate normally only takes power away: what it allows still goes through the agent's own permission prompts. The one exception is a commit the contract grants, on a branch that isn't the main line (`main`, `master`, the remote's default; at night only `agent/...`). The gate marks it *unattended* and the adapter lets it run without asking, since a commit stays local and the person already approved it with the contract. On the main line, or if git can't tell the branch, the person is asked as before. So far only the Claude Code adapter uses it.
- **The agent ends a finished contract.** By day, once everything is committed and `python3 -m harness check` passed every postcondition on that commit, the agent may run `python3 -m harness deactivate` (from the harness folder), also without asking: it only takes power away. Before that, only the person can. At night the night loop ends its own contract.
- **No typographic tells.** Agents never add arrows (`→`), long dashes (`—`, `–`), emojis or quotes other than plain `"` (`«»`, `“”`) to anything they write: files, commit messages, pull requests. Only what a call adds counts, so a file that already has them can still be edited. In prose (Markdown and text files, commit messages, pull requests) colons are rationed rather than banned; each text may add one `label: explanation` colon, plus one more for each `;` it adds, outside code. Adapters hand the gate the text each write adds; a write whose text it can't see is denied.
- **The agent is told the contract.** When a session starts, a second hook gives the agent a summary of the active contract, so it plans inside the rules instead of learning them one denial at a time. It only informs: the gate still decides.
- **Memory between sessions.** Agents can leave notes for the next agent, append-only: a new file of at most 150 lines in an inbox outside the repo, never a change to an existing one. `review` offers to open a short PR adding them to the repo's `agent-notes/`; what you merge is what agents read as reviewed.
- **Opus plans, Sonnet types.** With Claude Code, the session runs on Opus, which may hand code it has already decided to a cheaper Sonnet subagent when that saves money. The night report shows the cost per model.
- **Evidence.** Every decision is logged and chained by hash, so a changed or deleted line shows. Each allowed change spends budget from the contract; reads are free.
- **Limits.** The gate can't see inside a program it allows (`npm run test` runs whatever the tests do). Pair it with the agent's own sandbox.

## Setup in a workspace

Clone the harness next to the repos it will govern, then connect the workspace root and each repo:

```
workspace/               ← python3 -m harness connect ..
├── redcheck-harness/
├── redcheck-frontend/   ← python3 -m harness connect ../redcheck-frontend
└── redcheck-backend/    ← python3 -m harness connect ../redcheck-backend
```

`connect` edits that repo's `.claude/settings.local.json` (gitignored), keeping what's already there: it adds the gate (`PreToolUse`) and the contract brief (`SessionStart`) hooks, lets sessions reach the memory inbox, and sets the model to Opus unless you chose one. Run it again after updating the harness. From then on:

- Open the agent at the **workspace root** and talk to it from there. Without a contract it can plan with you: draft specs in `<repo>/specs/`, check them (`python3 -m harness spec ../<repo>/specs/<name>.md` also prints the sha256 a contract needs, with or without a contract) and write contract drafts. With one, it works in the contract's repo, running commands as `cd <repo> && <command>` (the only `&&` the gate accepts). Opening it inside a repo works too.
- Work on the harness itself in a session opened in `redcheck-harness/`, which is not connected: the gate never lets an agent change the harness's code.
- Restart sessions that were already open, since Claude Code loads hooks at startup.
- Without an active contract the agent can only read. Contracts and evidence live in `~/.redcheck-harness/` (set `REDCHECK_HARNESS_HOME` to move it).
- `python3 -m harness disconnect <repo>` undoes it.

## Writing a spec and a contract

**Spec**: Markdown in the work repo (e.g. `specs/`), committed before the sprint. It needs a `# ` title and the sections Context, Requirements, Acceptance criteria and Out of scope. The acceptance criteria are a table the harness reads; they become the contract's postconditions:

```markdown
| Id | Check | How |
|---|---|---|
| tests-pass | The whole suite passes | `npm run test` exits 0 |
```

**Contract**: JSON the gate reads. Write a draft from the spec (`python3 -m harness draft specs/x.md [night|hotfix]`) and fill in `scope.write`, or start from `examples/contract-day.json`:

| Field | What it says |
|---|---|
| `id`, `version` | `C-0005`, `1`. Raise the version to amend it; each version has its own budget |
| `spec`, `purpose`, `mode` | Which spec, in one line, `day` or `night` |
| `spec_sha256` | The spec's hash. If the spec changes, `activate`, `check` and `night` refuse until a new version of the contract is written |
| `scope.root` | Absolute path of the repo |
| `scope.write` | Patterns relative to the root (`src/utils/*.test.ts`). Everything else is read-only. Never the spec |
| `scope.forbidden` | Not even readable (`.env`; templates like `example.env` stay editable, and a `.env` anywhere is always off-limits). Never the spec: the agent must read it |
| `authority.effects` | `read`, `write`, `run`, `git-local`, `network`, `git-remote`, `push-main`, `publish` |
| `authority.commands` | Plain commands, arguments allowed after them (`git add` allows `git add src/a.ts`). Commands need `run`, git commands `git-local`, `git push` and `gh` commands need `git-remote` |
| `limits` | `starts_at`, `expires_at` (with timezone) and `max_effects` (writes and commands; reads are free) |
| `postconditions` | `{"id", "command", "expect": "exit 0"}`. Must include every acceptance criterion of the spec |

Night contracts last at most 12 hours, never push the main line and never touch agent instructions. Unknown fields make a contract invalid.

**Pushing.** With `git-remote` and `git push`, the agent publishes its own branch in one form only: `git push -u origin <branch>`. No force, deletions, tags or refspecs, and never `main`, `master` or the remote's default branch. At night, only `agent/...` branches. With `gh pr create` too, it opens a pull request from that branch on the same repo (`--repo` and `--head` are denied); merging stays with the person. Drafts allow both by default.

**Hotfix to main.** `draft specs/x.md hotfix` adds `push-main` (day only). Activating it is how you ask for it. The gate then lets `git push origin main` through only if `python3 -m harness check` passed on that exact commit with a clean tree, and the push doesn't change or delete any existing test (adding tests is fine). So the hotfix spec's criteria should run the whole test suite.

```bash
python3 -m harness spec specs/x.md          # checks a spec and prints its sha256
python3 -m harness draft specs/x.md         # writes a contract draft from it
python3 -m harness validate contract.json   # lists every error and how to fix it
python3 -m harness activate contract.json   # asks you to type the id
python3 -m harness drafts                   # contracts the agent proposed in ~/.redcheck-harness/drafts/
```

## Day and night sprints

| | Day | Night |
|---|---|---|
| Person | Present | Away; approves the contract beforehand |
| Loop | One interactive session | A fresh agent per task, state in files, resumes after a crash |
| Output | The work, checked with `check` | One `agent/night-*` branch per task and a morning report with the cost per model |
| Extra rules | Main only with a hotfix contract | Pushes only its `agent/*` branch, never agent instructions (`CLAUDE.md`, `AGENTS.md`, `.claude/`) |

```bash
python3 -m harness connect ../my-repo            # plug the gate into a repo (Claude Code)
python3 -m harness activate contract.json        # a person activates a contract
python3 -m harness check                         # day: run the postconditions on HEAD, print the report
python3 -m harness night plan.json               # night: work through a plan unattended
python3 -m harness review                        # morning: merge, delete or skip each night branch, then the notes PR
python3 -m harness evidence C-0001               # verify and summarise the evidence log
python3 -m harness deactivate                    # back to read-only (the agent may too, once check passed on its last commit)
```

Examples in `examples/`: a day contract, a night contract and a night plan.

## Adapters

| Agent | How | Status |
|---|---|---|
| Claude Code | `PreToolUse` command hook; Opus plans and may delegate code to Sonnet | Used in real day and night sprints |
| Codex | `PreToolUse` command hook | Tested against the documented payloads |
| OpenCode | JavaScript plugin that calls the Python gate | Tested by loading the plugin under Node |

Setup for each one is in its folder under `adapters/`.

## Layout

```
harness/          core: spec and contract validators, drafts, gate, push rules, style rules, brief, memory, evidence, checks, night loop, review, CLI
adapters/         one folder per agent; the only agent-specific code
examples/         sample contracts and night plan
learn/agent_loop/ a minimal agent loop, to see what a harness does
tests/
```

## References

- [Yema](https://github.com/gonzalezpazmonica/yema): contract harness with a gate outside the model.
- [Savia](https://github.com/gonzalezpazmonica/savia): see its `overnight-sprint` skill and proposal SE-226 (stateless session loop).
- [Gentleman Programming](https://github.com/Gentleman-Programming): `gentle-ai`, `agent-teams-lite` (SDD with sub-agents), `engram`.

## Requirements

Python 3.10+, standard library only (the OpenCode plugin runs inside OpenCode). Tests: `python3 -m unittest discover -s tests -t .`
