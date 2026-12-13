"""The contract, told to the agent before it acts.

The gate enforces the contract whether or not the agent knows it. But an agent
that doesn't know the rules learns them one denial at a time: each one costs a
turn and leaves noise in the evidence. The brief tells the agent the rules up
front, so it can plan inside them.

The brief only informs. It grants nothing: if it is wrong or stale (the person
changed the contract mid-session), the gate's answers are still the truth.
Adapters deliver it (a session-start hook, the night prompt); this module only
writes the text, so it knows nothing about any particular agent.
"""

from __future__ import annotations

from datetime import datetime

from .contract import EFFECTS, Contract
from .gate import COMMIT_FORMAT, DEACTIVATE
from .push import NIGHT_BRANCH_PREFIX, PR_FORM, PUSH_FORM
from .memory import brief_lines
from .state import HARNESS_CODE, drafts_dir
from .style import COLON_RULE, STYLE_RULE

GATE_INTRO = ("A gate outside you checks every tool call against the contract below and denies anything outside it, "
              "with a reason.")


SPEC_SHA = (f"A contract's spec_sha256 comes from 'cd {HARNESS_CODE} && python3 -m harness spec <path>', with the "
            "spec's path relative to the harness folder (for example ../<repo>/specs/<name>.md). It checks the spec "
            "and prints its sha256, with or without a contract; don't compute the hash any other way.")


PLANNING = [
    "You can plan the work with the person: draft a spec as <repo>/specs/<name>.md (sections Context, Requirements, "
    "Acceptance criteria as a | Id | Check | How | table of `<command>` exits 0, Out of scope), check it with "
    f"'cd {HARNESS_CODE} && python3 -m harness spec <path>', and write a contract draft from it with "
    f"'cd {HARNESS_CODE} && python3 -m harness draft <path> [night]', which leaves scope.write for you to agree "
    "with the person.",
    SPEC_SHA,
    "The person commits the spec and activates the contract in their own terminal. You can never activate it.",
    STYLE_RULE,
    COLON_RULE,
]


def push_rules(contract: Contract) -> list[str]:
    can_push = "git-remote" in contract.authority.effects and any(
        c.split()[:2] == ["git", "push"] for c in contract.authority.commands)
    if not can_push:
        return ["You may not push or touch remotes."]
    lines = [f"When your work is committed, publish your branch with exactly '{PUSH_FORM}'. "
             "Never force, delete, push tags, or push main, master or the default branch."]
    if "gh pr create" in contract.authority.commands:
        lines.append(f"Then you may open a pull request from that branch with '{PR_FORM}'. "
                     "Never merge it: a person does.")
    if contract.mode == "night":
        lines.append(f"At night you may push only branches named {NIGHT_BRANCH_PREFIX}....")
    if "push-main" in contract.authority.effects:
        lines.append(f"This is a hotfix contract: you may push main, only if the person asks you to. First commit "
                     f"everything, then run 'cd {HARNESS_CODE} && python3 -m harness check': the gate lets the push "
                     "through only if every check passed on that exact commit, and only if no existing test file "
                     "was changed or deleted (adding tests is fine).")
    return lines


def rules(contract: Contract) -> list[str]:
    """What the agent may do under this contract, one rule per line. Shared by day and night."""
    lines = [
        f"You may write only: {', '.join(contract.scope.write) or 'nothing'} (relative to {contract.scope.root}).",
    ]
    if contract.scope.forbidden:
        lines.append(f"You may not even read: {', '.join(contract.scope.forbidden)}.")
    if "run" in contract.authority.effects:
        lines.append(f"The only commands you may run (with arguments): "
                     f"{', '.join(contract.authority.commands) or 'none'}. "
                     "Run one per call: no ;, &&, | or redirections outside quotes, no $ or backticks. "
                     f"They run inside {contract.scope.root}; from another folder use exactly "
                     f"'cd {contract.scope.root} && <command>', the only && the gate accepts.")
    else:
        lines.append("You may not run commands.")
    if any(c.split()[:2] == ["git", "commit"] for c in contract.authority.commands):
        lines.append(COMMIT_FORMAT)
        lines.append("Work on your own branch, never main: commits there run without asking the person; "
                     "on the main line the person is asked each time.")
    lines += [STYLE_RULE, COLON_RULE]
    lines.append("Git commands that print file contents (diff, show, log -p, grep) must name the files after '--'; "
                 "use --name-only to list them first.")
    if "network" not in contract.authority.effects:
        lines.append("You may not use the network or MCP tools.")
    lines += push_rules(contract)
    if contract.mode == "night":
        lines.append("You may not edit agent instructions (CLAUDE.md, AGENTS.md, .claude/).")
    else:
        lines.append(f"When the whole contract is done, commit everything, run 'cd {HARNESS_CODE} && python3 -m harness "
                     f"check', and once every check passes end the contract with 'cd {HARNESS_CODE} && {DEACTIVATE}'.")
    lines.append("If the gate denies something, do not look for another way to do it: "
                 "skip that part and say so to the person.")
    return lines


def brief(contract: Contract | None, why_no_contract: str, now: datetime, effects_used: int = 0) -> str:
    """The whole text an agent reads at the start of a session."""
    if contract is None:
        return "\n".join([
            "[redcheck-harness] This repo is governed by a gate outside you.",
            f"There is no usable contract ({why_no_contract}), so you may only read.",
            *PLANNING,
        ])
    left = max(contract.limits.max_effects - effects_used, 0)
    minutes = int((contract.limits.expires_at - now).total_seconds() // 60)
    timing = (f"It starts at {contract.limits.starts_at.isoformat()}: until then you may only read."
              if now < contract.limits.starts_at else
              f"It expires at {contract.limits.expires_at.isoformat()} ({max(minutes, 0)} minutes from now).")
    effects = ", ".join(e for e in EFFECTS if e in contract.authority.effects)
    return "\n".join([
        f"[redcheck-harness] {GATE_INTRO}",
        f"Active contract: {contract.id} v{contract.version} ({contract.mode}): {contract.purpose}",
        f"Spec: {contract.spec}. Read it first; it is the source of truth for the work.",
        f"Allowed effects: {effects}.",
        *rules(contract),
        f"{timing} Budget: {left} of {contract.limits.max_effects} effects left (writes and commands; reads are free).",
        "When the budget or the time runs out, stop and report what is done. If more is needed, write the next "
        f"version of the contract as a draft in {drafts_dir()}/ for the person to review.",
        SPEC_SHA,
        *brief_lines(contract.scope.root),
        "This is the contract as of the start of the session. If the person changes it, the gate's answers win.",
    ])
