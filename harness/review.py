"""The morning review: a person decides what happens to each night branch.

A night leaves one agent/night-* branch per task. Here a person goes through them
one by one and merges, deletes or skips each. The CLI only runs this at an
interactive terminal, so an agent can never merge its own work.

Fail closed, like the rest of the harness: it doesn't start on a dirty repo or an
unfinished night, a merge that conflicts is aborted and the branch kept, and
nothing is ever pushed. Each decision is saved in the night's state.json, so a
second review only asks about what is left.
"""

from __future__ import annotations

import json
import subprocess
from datetime import datetime
from pathlib import Path

from .night import denials_between
from .state import state_dir


class ReviewError(Exception):
    pass


def nights_dir() -> Path:
    return state_dir() / "nights"


def latest_night() -> Path | None:
    """The night that started last, among those with a state file."""
    found = []
    for path in nights_dir().glob("*/state.json") if nights_dir().exists() else []:
        try:
            found.append((json.loads(path.read_text(encoding="utf-8")).get("started") or "", path.parent))
        except (OSError, json.JSONDecodeError):
            continue
    return max(found)[1] if found else None


def git(root: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)


def _git_out(root: str, *args: str) -> str:
    done = git(root, *args)
    if done.returncode != 0:
        raise ReviewError(f"git {' '.join(args)} failed: {done.stderr.strip()}")
    return done.stdout.strip()


class Review:
    def __init__(self, night: Path, fallback_root: str | None = None):
        self.dir = night
        self.state_path = night / "state.json"
        try:
            self.state = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ReviewError(f"can't read {self.state_path}: {exc}") from exc
        self.root = self.state.get("root") or fallback_root
        if not self.root:
            raise ReviewError(f"{self.state_path} doesn't say which repo it ran in: add \"root\": \"/path/to/repo\" to it.")

    def preflight(self) -> list[str]:
        problems = []
        if not self.state.get("finished"):
            problems.append("this night hasn't finished: it is still running, or it crashed (run it again to resume).")
        try:
            if _git_out(self.root, "status", "--porcelain"):
                problems.append(f"{self.root} has uncommitted changes; commit or stash them first.")
        except ReviewError as exc:
            problems.append(str(exc))
        return problems

    def pending(self) -> list[tuple[str, dict]]:
        """Tasks with a branch that still exists and no decision yet."""
        tasks = []
        for task_id, record in self.state["tasks"].items():
            if "review" in record or "branch" not in record:
                continue
            if git(self.root, "rev-parse", "--verify", "--quiet", f"refs/heads/{record['branch']}").returncode != 0:
                self._decide(record, "gone", "the branch no longer exists")
                continue
            tasks.append((task_id, record))
        return tasks

    def describe(self, task_id: str, record: dict) -> str:
        lines = [f"{task_id}: {record['status']}  (branch {record['branch']}, {record.get('commits', 0)} commits)"]
        if record.get("postconditions"):
            lines.append("  Postconditions: " + ", ".join(
                f"{k} {'PASS' if v else 'FAIL'}" for k, v in record["postconditions"].items()))
        if record.get("started") and record.get("finished"):
            denied = denials_between(self.state["contract"], record["started"], record["finished"])
            if denied:
                lines.append(f"  The gate denied {len(denied)} actions (details in report.md).")
        if record.get("stashed"):
            lines.append(f"  Uncommitted work was stashed: \"{record['stashed']}\"")
        stat = _git_out(self.root, "diff", "--stat", f"{self.state['base_commit']}...{record['branch']}")
        lines += ["  " + line for line in (stat or "(no changes)").splitlines()]
        summary = (record.get("summary") or "").strip().splitlines()
        if summary:
            lines.append("  Agent: " + summary[0][:200] + (" [...]" if len(summary) > 1 else ""))
        return "\n".join(lines)

    def merge(self, task_id: str, record: dict) -> tuple[bool, str]:
        """Merge the branch into the night's base branch. On a conflict, abort and keep the branch."""
        base, branch = self.state["base_branch"], record["branch"]
        _git_out(self.root, "switch", base)
        message = f"Merge night task {task_id} ({self.state['contract']} v{self.state['version']})"
        done = git(self.root, "merge", "--no-ff", "-m", message, branch)
        if done.returncode != 0:
            git(self.root, "merge", "--abort")
            return False, f"it conflicts with {base}; merge aborted, the branch is kept. Merge it by hand."
        _git_out(self.root, "branch", "-d", branch)
        self._decide(record, "merged", f"into {base}")
        return True, f"merged into {base}, branch deleted"

    def delete(self, record: dict) -> str:
        _git_out(self.root, "branch", "-D", record["branch"])
        self._decide(record, "deleted", "branch deleted without merging")
        return "branch deleted"

    def _decide(self, record: dict, decision: str, detail: str) -> None:
        record["review"] = {"decision": decision, "detail": detail, "at": datetime.now().astimezone().isoformat()}
        temporary = self.state_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.state, indent=2) + "\n", encoding="utf-8")
        temporary.replace(self.state_path)
