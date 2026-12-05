# redcheck-harness

Agent-agnostic harness for RedCheck: **specs and contracts** enforced **outside the model**, with **day and night sprints**.

This repo is built step by step, by hand, to learn how a harness works from the inside.

> A **spec** says what is expected. A **contract** says what is authorized to happen, by whom, within which limits and until when.
> — idea taken from [Yema](https://github.com/gonzalezpazmonica/yema)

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

## Specs and contracts

- **Spec (SDD):** what has to be built and how it is verified.
- **Contract:** purpose, scope (where it can write), allowed and forbidden effects, exact commands, budget, expiry, and postconditions with evidence.

The contract does not rely on the model's good will: it is enforced by the **gate**, code that lives outside the model and fails closed.

## Day and night sprints

Same mechanism, different configuration:

| | Day | Night |
|---|---|---|
| Person | Present, talks and approves | Away; approves the contract beforehand |
| Loop | Interactive session | A fresh agent per task, state in files |
| Risk | Up to remote actions, approved per effect | Only safe tasks, `agent/*` branches, draft PRs, nothing remote |
| Limits | Flexible | Expires in the morning, budget, maximum failures |
| Output | The work done | Morning report with evidence and pending decisions |

## Roadmap (iterative)

- [x] **0. Hand-written mini loop** — `learn/agent_loop/`: the loop, read-only tools and a scripted stand-in model, to see what a harness is. For learning only; we don't connect a real model to it, since in practice we plug into existing harnesses. Run `python3 -m learn.agent_loop.demo`.
- [x] **1. Contract format** — `harness/contract.py` validates contracts (examples in `examples/`). Try `python3 -m harness.contract examples/contract-day.json`.
- [x] **2. The gate** — `harness/gate.py` decides each action against the active contract (`~/.redcheck-harness/active.json`); `adapters/claude_code/` plugs it into Claude Code as a `PreToolUse` hook. Agents may write contract drafts; a person activates them with `python3 -m harness activate` (see `adapters/claude_code/README.md`).
- [ ] **3. Evidence** — a log of every gate decision.
- [ ] **4. Day sprint** — applied to a real change in another RedCheck repo.
- [ ] **5. Night sprint** — loop without in-session state, `state.json`, morning report.
- [ ] **6. Second adapter** — Codex or OpenCode, to prove it is agnostic.

## References

- [Savia](https://github.com/gonzalezpazmonica/savia): meta-orchestrator; see the `overnight-sprint` skill and proposal SE-226 (stateless session loop).
- [Yema](https://github.com/gonzalezpazmonica/yema): contract harness with a gate outside the model.
- [Gentleman Programming](https://github.com/Gentleman-Programming): `gentle-ai`, `agent-teams-lite` (SDD with sub-agents), `engram` (memory), ODD.

## Requirements

Python 3.10+ with no external dependencies.

Run the tests from the repo root: `python3 -m unittest discover -s tests -t .`
