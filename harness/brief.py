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
from .memory import brief_lines
from .state import drafts_dir

GATE_INTRO = ("A gate outside you checks every tool call against the contract below and denies anything outside it, "
              "with a reason.")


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
                     "Run one per call: no ;, &&, | or redirections outside quotes, no $ or backticks.")
    else:
        lines.append("You may not run commands.")
    lines.append("Git commands that print file contents (diff, show, log -p, grep) must name the files after '--'; "
                 "use --name-only to list them first.")
    for effect, rule in (("network", "You may not use the network or MCP tools."),
                         ("git-remote", "You may not push or touch remotes.")):
        if effect not in contract.authority.effects:
            lines.append(rule)
    if contract.mode == "night":
        lines.append("You may not edit agent instructions (CLAUDE.md, AGENTS.md, .claude/).")
    lines.append("If the gate denies something, do not look for another way to do it: "
                 "skip that part and say so to the person.")
    return lines


def brief(contract: Contract | None, why_no_contract: str, now: datetime, effects_used: int = 0) -> str:
    """The whole text an agent reads at the start of a session."""
    if contract is None:
        return "\n".join([
            "[redcheck-harness] This repo is governed by a gate outside you.",
            f"There is no usable contract ({why_no_contract}), so you may only read.",
            f"To propose work, write a contract draft as {drafts_dir()}/<id>.json and ask the person to review and "
            "activate it. You can never activate it yourself.",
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
        *brief_lines(contract.scope.root),
        "This is the contract as of the start of the session. If the person changes it, the gate's answers win.",
    ])
