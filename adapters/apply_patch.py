"""The "apply_patch" format that Codex and OpenCode both use for file edits.

One patch can add, change, delete and move several files. The gate needs every
path it touches; these header lines are the only place they appear.
"""

from __future__ import annotations

import re

# "*** Add File: path", "*** Update File: path", "*** Delete File: path", "*** Move to: path"
PATCH_PATH = re.compile(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$")


def patch_paths(patch: str) -> list[str]:
    return [m.group(1).strip() for line in patch.splitlines() if (m := PATCH_PATH.match(line))]
