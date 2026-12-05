"""Read-only file tools, confined to one root directory.

The confinement is a first taste of what the gate will do later: the model can
ask for any path it likes, but the harness decides what actually happens.
"""

from __future__ import annotations

from pathlib import Path

from .core import Tool

MAX_CHARS = 20_000


def _inside(root: Path, path: str) -> Path:
    target = (root / path).resolve()
    if not target.is_relative_to(root):
        raise PermissionError(f"'{path}' is outside the allowed root.")
    return target


def make_file_tools(root: str | Path) -> list[Tool]:
    root = Path(root).resolve()

    def list_dir(path: str = ".") -> str:
        target = _inside(root, path)
        entries = sorted(p.name + ("/" if p.is_dir() else "") for p in target.iterdir())
        return "\n".join(entries) or "(empty)"

    def read_file(path: str) -> str:
        text = _inside(root, path).read_text(encoding="utf-8", errors="replace")
        if len(text) > MAX_CHARS:
            return text[:MAX_CHARS] + f"\n[... truncated, {len(text) - MAX_CHARS} more chars]"
        return text

    path_param = {"type": "object", "properties": {"path": {"type": "string"}}}
    return [
        Tool("list_dir", "List the entries of a directory, relative to the root.", path_param, list_dir),
        Tool("read_file", "Read a text file, relative to the root.", {**path_param, "required": ["path"]}, read_file),
    ]
