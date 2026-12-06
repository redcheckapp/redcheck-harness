"""Opus decides, Sonnet types: delegation for Claude Code sessions under the harness.

The main session runs on PLANNER_MODEL and does the expensive part: reading the
spec, choosing the approach and reviewing the result. Writing code that is
already decided can go to a subagent on IMPLEMENTER_MODEL, which costs less.

Delegating is not free: the subagent starts cold, with none of the planner's
context, so it re-reads files and needs precise instructions. The planner
weighs that itself, case by case, with the criteria in COST_CRITERIA. The night
report shows the cost per model, so the person can see whether it pays off.

Subagent tool calls go through the same PreToolUse hook, so the gate holds the
implementer to the same contract. Nothing here grants anything.
"""

from __future__ import annotations

PLANNER_MODEL = "opus"
IMPLEMENTER_MODEL = "sonnet"
IMPLEMENTER = "implementer"

# The night's subagent definition, passed with --agents.
IMPLEMENTER_DEFINITION = {
    IMPLEMENTER: {
        "description": "Writes code that has already been decided. Give it the exact files, the change and how to check it.",
        "prompt": ("You implement exactly the change you are given, nothing more: no refactors, no extra files, "
                   "no scope beyond the instructions. A gate checks every action against a contract; if it denies "
                   "something, stop and report it instead of looking for a way around. When done, list the files you "
                   "changed and the checks you ran, with their results."),
        "model": IMPLEMENTER_MODEL,
    }
}

COST_CRITERIA = [
    "You decide whether delegating saves money; the implementer starts cold, so each delegation re-reads files and "
    "needs a precise brief. Delegate only when writing code is most of the remaining work (roughly 100+ lines, or "
    "several files) and you can specify it exactly: files, functions, behaviour, and the command that checks it.",
    "Write it yourself when the change is small, when explaining it would take about as long as doing it, or when it "
    "needs judgment you haven't settled yet. Never delegate the decisions, only the typing.",
    "If you delegate, review the diff yourself before committing. In your final summary say whether you delegated "
    "and why, in one line.",
]


def night_guidance() -> list[str]:
    return [f"You are the planner. A cheaper subagent, '{IMPLEMENTER}' ({IMPLEMENTER_MODEL}), can write code for you "
            f"through the Agent tool (subagent_type '{IMPLEMENTER}')."] + COST_CRITERIA


def day_guidance() -> list[str]:
    return [f"You are the planner. To delegate code writing, use the Agent tool with model '{IMPLEMENTER_MODEL}' "
            "and a precise brief."] + COST_CRITERIA
