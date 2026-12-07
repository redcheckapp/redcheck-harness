"""A contract draft written from a spec.

The spec already says what "done" means, so the draft takes its acceptance
criteria as postconditions, binds itself to that exact spec (spec_sha256), and
lets the criteria's commands run, plus git up to pushing the agent's own branch
and opening a pull request from it.
The rest is a starting point the person edits. A hotfix draft also grants
'push-main': its spec's criteria must cover the whole test suite, since they are
what the gate checks before main moves (see push.py).

One thing is left empty on purpose: scope.write. Where the agent may write is the
most important permission in the contract, so the draft is not valid until a
person fills it in. The harness never guesses a permission.
"""

from __future__ import annotations

import json
import re
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

from .spec import Spec
from .state import active_contract_path, drafts_dir, state_dir

# ".env" holds the secrets; "*.env" would also hide templates such as example.env, which agents keep up to date.
# A .env in a subfolder is still a secret: the gate never lets an agent touch one, whatever the contract says.
DEFAULT_FORBIDDEN = [".env", "*.env.*", ".github/*"]
GIT_COMMANDS = ["git status", "git diff", "git log", "git add", "git commit", "git push", "gh pr create"]
MODES = ("day", "night", "hotfix")  # a hotfix is a day contract that may also push the main line
DAY_LENGTH = timedelta(hours=8)
NIGHT_STARTS_AT = 23  # local hour
NIGHT_LENGTH = timedelta(hours=8)
DEFAULT_MAX_EFFECTS = 100
TAKEN_ID = re.compile(r"C-(\d{4,})")


class DraftError(Exception):
    pass


def repo_root(spec_path: Path) -> Path:
    done = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=spec_path.parent, capture_output=True, text=True)
    if done.returncode != 0:
        raise DraftError(f"{spec_path} is not inside a git repo; specs live in the repo they describe.")
    return Path(done.stdout.strip()).resolve()


def next_id() -> str:
    """One more than the highest contract id seen in drafts, evidence or the active contract."""
    names = [p.name for folder in (drafts_dir(), state_dir() / "evidence") if folder.exists() for p in folder.iterdir()]
    if active_contract_path().exists():
        names.append(active_contract_path().read_text(encoding="utf-8"))
    numbers = [int(n) for name in names for n in TAKEN_ID.findall(name)]
    return f"C-{max(numbers, default=0) + 1:04d}"


def window(mode: str, now: datetime) -> tuple[datetime, datetime]:
    now = now.astimezone().replace(second=0, microsecond=0)
    if mode != "night":
        return now, now + DAY_LENGTH
    tonight = now.replace(hour=NIGHT_STARTS_AT, minute=0)
    starts = max(now, tonight)
    return starts, starts + NIGHT_LENGTH


def make_draft(spec: Spec, root: Path, relative: str, mode: str, now: datetime, contract_id: str) -> dict:
    starts, expires = window(mode, now)
    commands = list(dict.fromkeys(c.command for c in spec.criteria)) + GIT_COMMANDS
    purpose = re.sub(r"^spec:\s*", "", spec.title, flags=re.IGNORECASE)
    effects = ["read", "write", "run", "git-local", "git-remote"] + (["push-main"] if mode == "hotfix" else [])
    return {
        "id": contract_id,
        "version": 1,
        "purpose": purpose,
        "spec": relative,
        "spec_sha256": spec.sha256,
        "mode": "night" if mode == "night" else "day",
        "scope": {"root": str(root), "write": [], "forbidden": list(DEFAULT_FORBIDDEN)},
        "authority": {"effects": effects, "commands": commands},
        "limits": {"starts_at": starts.isoformat(), "expires_at": expires.isoformat(),
                   "max_effects": DEFAULT_MAX_EFFECTS},
        "postconditions": [{"id": c.id, "command": c.command, "expect": "exit 0"} for c in spec.criteria],
    }


def write_draft(data: dict) -> Path:
    path = drafts_dir() / f"{data['id']}.json"
    if path.exists():
        raise DraftError(f"{path} already exists.")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return path
