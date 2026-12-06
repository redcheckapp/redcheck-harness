"""Claude Code adapter: a PreToolUse hook that asks the gate before every tool call.

Claude Code sends the tool call as JSON on stdin. If the gate denies it, we
answer with a "deny" decision and its reason, which the model reads. If the gate
allows it we answer nothing, so Claude Code's own permission rules still apply:
the gate can only take power away, never add it.

Registered in a project's .claude/settings.json; see README.md next to this file.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from harness.gate import NO_EFFECT, Action, evaluate  # noqa: E402

READ_TOOLS = {"Read": "file_path", "NotebookRead": "notebook_path", "Glob": "path", "Grep": "path", "LS": "path"}
WRITE_TOOLS = {"Write": "file_path", "Edit": "file_path", "MultiEdit": "file_path", "NotebookEdit": "notebook_path"}
NETWORK_TOOLS = {"WebFetch", "WebSearch"}
# Tools with no effect on the world. Agent/Task are here because the subagent's
# own tool calls go through this same hook.
NO_EFFECT_TOOLS = {"TodoWrite", "AskUserQuestion", "ExitPlanMode", "EnterPlanMode", "ToolSearch", "Skill", "Agent", "Task"}


def to_action(event: dict) -> Action:
    """Translate Claude Code's tool call into the gate's neutral Action."""
    tool = event.get("tool_name", "")
    tool_input = event.get("tool_input") or {}
    cwd = event.get("cwd") or "."

    def absolute(raw: str | None) -> str:
        return str((Path(cwd) / (raw or ".")).expanduser())

    if tool in READ_TOOLS:
        return Action("read", tool, path=absolute(tool_input.get(READ_TOOLS[tool])))
    if tool in WRITE_TOOLS:
        content = tool_input.get("content") if tool == "Write" else None  # only Write carries the whole file
        lines = len(content.splitlines()) if isinstance(content, str) else None
        return Action("write", tool, path=absolute(tool_input.get(WRITE_TOOLS[tool])), lines=lines)
    if tool == "Bash":
        return Action("run", tool, command=str(tool_input.get("command", "")), cwd=cwd)
    if tool in NETWORK_TOOLS or tool.startswith("mcp__"):
        return Action("network", tool)
    if tool in NO_EFFECT_TOOLS:
        return Action(NO_EFFECT, tool)
    return Action("unknown", tool)


def deny_output(reason: str) -> str:
    return json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": f"[redcheck-harness] {reason}",
        }
    })


def main() -> int:
    try:
        event = json.load(sys.stdin)
        decision = evaluate(to_action(event))
        if not decision.allowed:
            print(deny_output(decision.reason))
    except Exception as exc:  # fail closed: if the gate breaks, nothing passes
        print(deny_output(f"The gate failed ({type(exc).__name__}: {exc}), so the action is denied."))
    return 0


if __name__ == "__main__":
    sys.exit(main())
