# redcheck-harness

Agent-agnostic harness for RedCheck: **specs and contracts** enforced **outside the model**, with **day and night sprints**.

This repo is built step by step, by hand, to learn how a harness works from the inside.

> A **spec** says what is expected. A **contract** says what is authorized to happen, by whom, within which limits and until when.
> Idea taken from [Yema](https://github.com/gonzalezpazmonica/yema)

---

## What is a harness

A model (Claude, Gemini, GPT, a local model…) only takes text in and returns text. **The harness is the program around it that turns it into an agent.**

```
          ┌──────────────────── HARNESS ────────────────────┐
person ──►│ 1. context: which instructions and files it gets│
          │ 2. loop:    model asks for a tool → I run it    │◄──► model
          │             → I return the result → repeat      │
          │ 3. control: what it is allowed to do            │
          │ 4. state:   what survives between sessions      │
          └─────────────────────────────────────────────────┘
```

Claude Code, Codex and OpenCode are full harnesses.

## What "agent-agnostic" means here

We don't rewrite each tool's loop. We write **our own layer** (specs, contracts, gate, evidence, sprints) and plug it into any harness through **adapters**:

```
            spec + contract (approved by a person)
                          │
                          ▼
   ┌──────────────── core (Python stdlib) ──────────────────┐
   │ validator · gate (decides every effect) · evidence      │
   └───────────────┬───────────────────┬────────────────────┘
                   │                   │
         Claude Code adapter    Codex / OpenCode / … adapter
```

The core only needs the harness to hand it every attempt to use a tool (`tool_name`, `tool_input`, `cwd`) and to accept a "yes" or a "no".

## How it works

### The model only asks

A model can't touch your files. When it wants to edit something, it writes a request like "edit src/App.tsx" and the harness decides whether to carry it out. Everything an agent does is the harness doing it on the model's behalf.

### The loop

The harness runs a simple loop: send the conversation to the model, read its answer, run the tools it asked for, add the results to the conversation, and repeat until the model answers without asking for anything. `learn/agent_loop/core.py` is that loop in about 50 lines.

### Hooks

A hook is a spot in that loop where the harness runs code you plug in. The name comes from hanging something on a hook: you don't change the program, you hang your script at a point it already checks. Git, React and plenty of other tools have them.

Claude Code has a hook called `PreToolUse` that runs right before every tool, and it waits for the answer before going on. If the hook says "deny", the tool never runs. That's why a hook can decide what Claude can do: it sits between what the model asks for and what actually happens, and the model can't reach it.

### The gate

Our hook is the gate. Claude Code tells it which tool the model wants to use and with what input. The adapter (`adapters/claude_code/hook.py`) turns that into a neutral action, like "write this file" or "run this command", and `harness/gate.py` checks it against the active contract. The gate knows nothing about Claude Code: the Codex and OpenCode adapters reuse it unchanged, each with its own small translation.

When the action fits the contract, the gate stays silent and Claude Code carries on with its usual permissions. When it doesn't, the gate answers "deny" with a reason.

Commands get the closest look, because one command line can hide several actions. The gate reads quotes the way the shell does: a `;` or `<label>` inside a quoted commit message is just text, but `$` and backticks still run things even inside double quotes, so those are denied. Git commands that print file contents (`diff`, `show`, `log -p`, `grep`) must name their files after `--`, so they can't show a file the contract forbids. The gate still can't see inside a program it allows: `npm run test` runs whatever the tests do. That is what the agent's own sandbox is for.

### What the model sees

The model doesn't know there is a gate. When something is denied, it gets the reason back as the result of the tool, like any other error:

```
PreToolUse:Edit hook error: [redcheck-harness] Only reading is allowed because there is no active contract...
```

It reads that and decides what to do next, the same way it reacts to a failing command. A clear reason ("write a contract draft and ask the person to activate it") gets it to do something useful instead of trying random things.

Think of a locked door with a note on it. The lock stops you whether you read the note or not, and the note tells you what to do instead. The hook is the lock and the reason is the note. Security lives only in the lock: models sometimes try another way in, so the gate has to cover every way in and never counts on the note being followed.

### Specs and contracts

A spec says what to build and how to check it. A contract says what the agent may do to build it: where it can write, which commands it can run, until when, and how we'll know it went well.

Contracts are JSON files checked by a strict validator. An unknown field, a date without a timezone or a command like `npm test && git push` makes the whole contract invalid. An agent can write a draft, but only a person can activate it, by typing its id at a terminal (`python3 -m harness activate`). Without an active contract, the agent can only read.

### Evidence

The gate writes down every decision it makes: what was asked, when, under which contract, whether it was allowed and why. Denied attempts are recorded too, and they're often the most telling part of the log.

Each contract gets its own file in `~/.redcheck-harness/evidence/`, one decision per line. Every line carries the hash of the line before it, like links in a chain, so editing or deleting a line in the middle breaks the chain right there. `python3 -m harness evidence <contract-id>` checks the chain and summarises the log.

The log also powers the budget. Each allowed change (a write, a command) spends one effect from the contract's `max_effects`, while reads are free. When the budget runs out, the gate stops the agent and asks it to report back. And if a decision can't be recorded, the action is denied: nothing should happen without a trace.

## Day and night sprints

Same mechanism, different configuration:

| | Day | Night |
|---|---|---|
| Person | Present, talks and approves | Away; approves the contract beforehand |
| Loop | Interactive session | A fresh agent per task, state in files |
| Risk | Up to remote actions, approved per effect | Only safe tasks, one `agent/night-*` branch per task, nothing remote, never agent instructions (`CLAUDE.md`, `AGENTS.md`, `.claude/`) |
| Limits | Flexible | Expires in the morning, budget, maximum failures |
| Output | The work done | Morning report with evidence and pending decisions |

## Roadmap (iterative)

- [x] **0. Hand-written mini loop**: `learn/agent_loop/`: the loop, read-only tools and a scripted stand-in model, to see what a harness is. For learning only; we don't connect a real model to it, since in practice we plug into existing harnesses. Run `python3 -m learn.agent_loop.demo`.
- [x] **1. Contract format**: `harness/contract.py` validates contracts (examples in `examples/`). Try `python3 -m harness.contract examples/contract-day.json`.
- [x] **2. The gate**: `harness/gate.py` decides each action against the active contract (`~/.redcheck-harness/active.json`); `adapters/claude_code/` plugs it into Claude Code as a `PreToolUse` hook. Agents may write contract drafts; a person activates them with `python3 -m harness activate` (see `adapters/claude_code/README.md`).
- [x] **3. Evidence**: `harness/evidence.py` keeps a hash-chained log of every gate decision and enforces each contract's budget. Check it with `python3 -m harness evidence <contract-id>`.
- [x] **4. Day sprint**: first real sprint on `redcheck-frontend` (linking form labels to their fields, contract C-0003). `python3 -m harness connect <repo>` plugs the gate into a repo, and `python3 -m harness check` runs the contract's postconditions and prints the closing report.
- [x] **5. Night sprint**: `harness/night.py` works through a plan (`examples/night-plan.json`) under a night contract: a fresh agent per task on its own branch, state in `state.json` so a crashed night carries on, postconditions run by the harness, and a `report.md` for the morning. Run it with `python3 -m harness night <plan.json>`.
- [x] **6. Second adapter**: `adapters/codex/` plugs the same gate into Codex. The core didn't change, except for one agent-neutral addition: `evaluate_all`, for a single tool call that touches several files (Codex's `apply_patch`), which passes only if every file passes. Tested against Codex's documented hook payloads; night sprints with `codex exec` are still to do.
- [x] **7. Third adapter**: `adapters/opencode/` plugs the gate into OpenCode through a small JavaScript plugin that hands each tool call to the same Python gate. Tested by loading the plugin under Node; not yet in a live OpenCode session.

## References

- [Savia](https://github.com/gonzalezpazmonica/savia): meta-orchestrator; see the `overnight-sprint` skill and proposal SE-226 (stateless session loop).
- [Yema](https://github.com/gonzalezpazmonica/yema): contract harness with a gate outside the model.
- [Gentleman Programming](https://github.com/Gentleman-Programming): `gentle-ai`, `agent-teams-lite` (SDD with sub-agents), `engram` (memory), ODD.

## Requirements

Python 3.10+ with no external dependencies.

Run the tests from the repo root: `python3 -m unittest discover -s tests -t .`
