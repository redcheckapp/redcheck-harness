"""OpenCode adapter, Python half: turns one OpenCode tool call into gate actions.

OpenCode has no command hooks. Its plugins run inside OpenCode itself, so a tiny
JavaScript plugin (redcheck-gate.js, next to this file) catches every tool call
and hands it to this script on stdin:

    {"tool": "edit", "args": {"filePath": "src/a.ts", ...}, "directory": "/project"}

We answer nothing to allow, or {"decision": "deny", "reason": "..."} to deny, and
the plugin turns that into an error the model reads. The decision stays in the
Python gate, the same one Claude Code and Codex use.

Tool and argument names come from OpenCode 1.19 (plugin API v1).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from adapters.apply_patch import patch_changes  # noqa: E402
from harness.gate import NO_EFFECT, Action, evaluate_all  # noqa: E402

# tool -> argument holding the path; None means "the session directory"
READ_TOOLS = {"read": "filePath", "list": "path", "glob": "path", "grep": "path", "lsp": "filePath"}
WRITE_TOOLS = {"write": "filePath", "edit": "filePath", "multiedit": "filePath"}
PATCH_TOOLS = {"apply_patch", "patch"}
NETWORK_TOOLS = {"webfetch", "websearch", "codesearch"}
# No effect on the world. "task" starts a subagent, whose own tool calls go through this plugin too.
NO_EFFECT_TOOLS = {"todowrite", "todoread", "question", "skill", "task", "plan_enter", "plan_exit", "invalid"}
# Anything else is unknown and denied. That includes "batch" (several tools in one call,
# which this plugin can't see inside) and MCP tools, which OpenCode names "<server>_<tool>".


def _strings(*values: object) -> str | None:
    """The values joined, or None if any is not text (then the gate can't see what is written)."""
    return "\n".join(values) if all(isinstance(v, str) for v in values) else None


def written_text(tool: str, args: dict) -> tuple[str | None, str | None]:
    """The text a write tool adds and the text it replaces (None: the whole file as it is now)."""
    if tool == "write":
        return _strings(args.get("content")), None
    if tool == "edit":
        return _strings(args.get("newString")), _strings(args.get("oldString"))
    edits = args.get("edits")  # multiedit
    if not isinstance(edits, list) or not all(isinstance(e, dict) for e in edits):
        return None, None
    return _strings(*(e.get("newString") for e in edits)), _strings(*(e.get("oldString") for e in edits))


def to_actions(event: dict) -> list[Action]:
    tool = str(event.get("tool", ""))
    args = event.get("args") or {}
    directory = Path(event.get("directory") or ".")

    def absolute(raw: object) -> str:
        return str((directory / str(raw or ".")).expanduser())

    if tool in READ_TOOLS:
        return [Action("read", tool, path=absolute(args.get(READ_TOOLS[tool])))]
    if tool in WRITE_TOOLS:
        content = args.get("content") if tool == "write" else None  # only write carries the whole file
        lines = len(content.splitlines()) if isinstance(content, str) else None
        text, replaced = written_text(tool, args)
        return [Action("write", tool, path=absolute(args.get(WRITE_TOOLS[tool])), lines=lines,
                       text=text, replaced=replaced)]
    if tool in PATCH_TOOLS:
        # No paths found: an empty list, which the gate denies.
        return [Action("write", tool, path=absolute(p), text=added, replaced=removed)
                for p, added, removed in patch_changes(str(args.get("patchText", "")))]
    if tool == "bash":
        return [Action("run", tool, command=str(args.get("command", "")), cwd=absolute(args.get("workdir")))]
    if tool in NETWORK_TOOLS:
        return [Action("network", tool)]
    if tool in NO_EFFECT_TOOLS:
        return [Action(NO_EFFECT, tool)]
    return [Action("unknown", tool)]


def main() -> int:
    try:
        decision = evaluate_all(to_actions(json.load(sys.stdin)))
        if not decision.allowed:
            print(json.dumps({"decision": "deny", "reason": f"[redcheck-harness] {decision.reason}"}))
    except Exception as exc:  # fail closed
        print(json.dumps({"decision": "deny",
                          "reason": f"[redcheck-harness] The gate failed ({type(exc).__name__}: {exc}), so the action is denied."}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
