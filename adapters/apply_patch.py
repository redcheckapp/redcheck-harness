"""The "apply_patch" format that Codex and OpenCode both use for file edits.

One patch can add, change, delete and move several files. The gate needs every
path it touches; these header lines are the only place they appear. It also needs
the text each file gains and loses: the lines starting with "+" and "-".
"""

from __future__ import annotations

import re

# "*** Add File: path", "*** Update File: path", "*** Delete File: path", "*** Move to: path"
PATCH_PATH = re.compile(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$")


def patch_paths(patch: str) -> list[str]:
    return [m.group(1).strip() for line in patch.splitlines() if (m := PATCH_PATH.match(line))]


def patch_changes(patch: str) -> list[tuple[str, str, str]]:
    """(path, added text, removed text) for every path, in the order patch_paths gives them."""
    changes: list[list] = []
    for line in patch.splitlines():
        header = PATCH_PATH.match(line)
        if header:
            changes.append([header.group(1).strip(), [], []])
        elif changes and not line.startswith("*** ") and line[:1] in "+-":
            changes[-1][1 if line[0] == "+" else 2].append(line[1:])
    return [(path, "\n".join(added), "\n".join(removed)) for path, added, removed in changes]
