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
- **Evidence.** Every decision is logged and chained by hash, so a changed or deleted line shows. Each allowed change spends budget from the contract; reads are free.
- **Limits.** The gate can't see inside a program it allows (`npm run test` runs whatever the tests do). Pair it with the agent's own sandbox.

## Setup in a workspace

Clone the harness next to the repos it will govern, then connect each repo the agent works on:

```
workspace/
├── redcheck-harness/
├── redcheck-frontend/   ← python3 -m harness connect ../redcheck-frontend
└── redcheck-backend/    ← python3 -m harness connect ../redcheck-backend
```

`connect` adds the gate as a hook in that repo's `.claude/settings.local.json` (gitignored, keeps what's already there). From then on:

- Open the agent **inside the repo** (`cd redcheck-frontend && claude`). A session started at the workspace root doesn't load that repo's settings and isn't gated.
- Restart sessions that were already open, since Claude Code loads hooks at startup.
- Without an active contract the agent can only read. Contracts and evidence live in `~/.redcheck-harness/` (set `REDCHECK_HARNESS_HOME` to move it).
- `python3 -m harness disconnect <repo>` removes the hook.

## Day and night sprints

| | Day | Night |
|---|---|---|
| Person | Present | Away; approves the contract beforehand |
| Loop | One interactive session | A fresh agent per task, state in files, resumes after a crash |
| Output | The work, checked with `check` | One `agent/night-*` branch per task and a morning report |
| Extra rules | | Nothing remote, never agent instructions (`CLAUDE.md`, `AGENTS.md`, `.claude/`) |

```bash
python3 -m harness connect ../my-repo            # plug the gate into a repo (Claude Code)
python3 -m harness activate contract.json        # a person activates a contract
python3 -m harness check                         # day: run the postconditions, print the report
python3 -m harness night plan.json               # night: work through a plan unattended
python3 -m harness evidence C-0001               # verify and summarise the evidence log
python3 -m harness deactivate                    # back to read-only
```

Examples in `examples/`: a day contract, a night contract and a night plan.

## Adapters

| Agent | How | Status |
|---|---|---|
| Claude Code | `PreToolUse` command hook | Used in real day and night sprints |
| Codex | `PreToolUse` command hook | Tested against the documented payloads |
| OpenCode | JavaScript plugin that calls the Python gate | Tested by loading the plugin under Node |

Setup for each one is in its folder under `adapters/`.

## Layout

```
harness/          core: contract validator, gate, evidence, checks, night loop, CLI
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
