"""Codex adapter: a PreToolUse hook that asks the gate before every tool call.

Codex's hook contract is close to Claude Code's: the call arrives as JSON on
stdin (tool_name, tool_input, cwd) and a "deny" answer goes back on stdout. What
differs is the tools:

- Shell commands come as "Bash", sometimes as an argv list instead of a string.
- File edits come as one "apply_patch" call whose patch can add, change, delete
  and move several files at once. We read every path out of the patch and the
  call passes only if the gate allows all of them.
- Hosted tools such as web search never reach hooks, so the contract can't see
  them. Turn them off in Codex itself for unattended runs.

The gate is the same one Claude Code uses; only this translation is Codex-specific.
"""

from __future__ import annotations

import json
import re
import shlex
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from harness.gate import NO_EFFECT, Action, evaluate_all  # noqa: E402

PATCH_TOOLS = {"apply_patch", "Edit", "Write"}
NO_EFFECT_TOOLS = {"update_plan"}
# "*** Add File: path", "*** Update File: path", "*** Delete File: path", "*** Move to: path"
PATCH_PATH = re.compile(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$")
SHELL_WRAPPERS = ({"bash", "sh", "zsh"}, {"-c", "-lc"})


def patch_paths(patch: str) -> list[str]:
    return [m.group(1).strip() for line in patch.splitlines() if (m := PATCH_PATH.match(line))]


def shell_command(raw: object) -> str:
    """Codex may send ["bash", "-lc", "npm run test"]; the gate needs the script itself."""
    if isinstance(raw, list):
        words = [str(w) for w in raw]
        if len(words) == 3 and Path(words[0]).name in SHELL_WRAPPERS[0] and words[1] in SHELL_WRAPPERS[1]:
            return words[2]
        return shlex.join(words)
    return str(raw or "")


def to_actions(event: dict) -> list[Action]:
    """Translate one Codex tool call into the gate's neutral Actions (one per thing it touches)."""
    tool = event.get("tool_name", "")
    tool_input = event.get("tool_input") or {}
    cwd = event.get("cwd") or "."
    if tool == "Bash":
        return [Action("run", tool, command=shell_command(tool_input.get("command")), cwd=cwd)]
    if tool in PATCH_TOOLS:
        patch = tool_input.get("command") or tool_input.get("patch") or ""
        # No paths found means we can't tell what it touches: an empty list, which the gate denies.
        return [Action("write", tool, path=str((Path(cwd) / p).expanduser())) for p in patch_paths(str(patch))]
    if tool.startswith("mcp__"):
        return [Action("network", tool)]
    if tool in NO_EFFECT_TOOLS:
        return [Action(NO_EFFECT, tool)]
    return [Action("unknown", tool)]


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
        decision = evaluate_all(to_actions(event))
        if not decision.allowed:
            print(deny_output(decision.reason))
    except Exception as exc:  # fail closed: if the gate breaks, nothing passes
        print(deny_output(f"The gate failed ({type(exc).__name__}: {exc}), so the action is denied."))
    return 0


if __name__ == "__main__":
    sys.exit(main())
