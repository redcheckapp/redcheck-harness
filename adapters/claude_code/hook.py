"""Claude Code adapter: a PreToolUse hook that asks the gate before every tool call.

Claude Code sends the tool call as JSON on stdin. If the gate denies it, we
answer with a "deny" decision and its reason, which the model reads. If the gate
allows it we answer nothing, so Claude Code's own permission rules still apply:
the gate takes power away, it doesn't add it. The exception is what the gate
marks unattended (a commit on the agent's own branch, never main; deactivating a
finished contract): it is answered "allow", so the person isn't asked again for
what the contract already grants.
Claude Code's deny rules still win over that answer.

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


def _strings(*values: object) -> str | None:
    """The values joined, or None if any is not text (then the gate can't see what is written)."""
    return "\n".join(values) if all(isinstance(v, str) for v in values) else None


def written_text(tool: str, tool_input: dict) -> tuple[str | None, str | None]:
    """The text a write tool adds and the text it replaces (None: the whole file as it is now)."""
    if tool == "Write":
        return _strings(tool_input.get("content")), None
    if tool == "Edit":
        return _strings(tool_input.get("new_string")), _strings(tool_input.get("old_string"))
    if tool == "MultiEdit":
        edits = tool_input.get("edits")
        if not isinstance(edits, list) or not all(isinstance(e, dict) for e in edits):
            return None, None
        return (_strings(*(e.get("new_string") for e in edits)),
                _strings(*(e.get("old_string") for e in edits)))
    if tool == "NotebookEdit":
        return _strings(tool_input.get("new_source", "")), None
    return None, None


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
        text, replaced = written_text(tool, tool_input)
        return Action("write", tool, path=absolute(tool_input.get(WRITE_TOOLS[tool])), lines=lines,
                      text=text, replaced=replaced)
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


def allow_output(reason: str) -> str:
    return json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "allow",
            "permissionDecisionReason": f"[redcheck-harness] {reason}",
        }
    })


def main() -> int:
    try:
        event = json.load(sys.stdin)
        decision = evaluate(to_action(event))
        if not decision.allowed:
            print(deny_output(decision.reason))
        elif decision.unattended:
            print(allow_output(decision.reason))
    except Exception as exc:  # fail closed: if the gate breaks, nothing passes
        print(deny_output(f"The gate failed ({type(exc).__name__}: {exc}), so the action is denied."))
    return 0


if __name__ == "__main__":
    sys.exit(main())
