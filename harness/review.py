"""The morning review: a person decides what happens to each night branch.

A night leaves one agent/night-* branch per task. Here a person goes through them
one by one and merges, deletes or skips each. The CLI only runs this at an
interactive terminal, so an agent can never merge its own work.

Fail closed, like the rest of the harness: it doesn't start on a dirty repo or an
unfinished night, a merge that conflicts is aborted and the branch kept, and
nothing is pushed without asking. Each decision is saved in the night's
state.json, so a second review only asks about what is left.

At the end it offers to open a pull request with the memory notes the agents
left (see memory.py). Merging it is how a person reviews them.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Callable

from .memory import NOTES_FOLDER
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
        message = f"chore: merge night task {task_id} ({self.state['contract']} v{self.state['version']})"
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


# --- memory notes: from the inbox to a pull request ---------------------------

def notes_pr_body(notes: list) -> str:
    """Short and plain, like a person would write it."""
    listed = "\n".join(f"- `{n.path.name}`: {n.text.splitlines()[0][:120] if n.text else '(empty)'}" for n in notes)
    return (f"Notes the agents left for the ones after them. Merge to keep them: agents read what's in "
            f"`{NOTES_FOLDER}/` as reviewed. Drop any you don't agree with first.\n\n{listed}\n")


def gh_open_pr(root: str, base: str, branch: str, title: str, body: str) -> str:
    """Push the branch and open the PR with GitHub's CLI. Returns its URL."""
    if shutil.which("gh") is None:
        raise ReviewError(f"'gh' is not installed: the branch {branch} is ready locally, push it and open the PR yourself.")
    _git_out(root, "push", "-u", "origin", branch)
    done = subprocess.run(["gh", "pr", "create", "--base", base, "--head", branch, "--title", title, "--body", body],
                          cwd=root, capture_output=True, text=True)
    if done.returncode != 0:
        raise ReviewError(f"the branch {branch} is pushed but the PR failed: {done.stderr.strip()}")
    return done.stdout.strip()


def open_notes_pr(root: str, base: str, notes: list, day: str,
                  open_pr: Callable[[str, str, str, str, str], str] = gh_open_pr) -> str:
    """Put the inbox notes in a branch from base, commit them, open the PR and move them out of the inbox."""
    branch = f"agent/notes-{day}"
    number = 2
    while git(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}").returncode == 0:
        branch, number = f"agent/notes-{day}-{number}", number + 1
    start = _git_out(root, "branch", "--show-current")
    _git_out(root, "switch", "-c", branch, base)
    try:
        folder = Path(root) / NOTES_FOLDER
        folder.mkdir(exist_ok=True)
        for note in notes:
            target = folder / note.path.name
            if target.exists():
                target = folder / f"{day}-{note.path.name}"
            shutil.copyfile(note.path, target)
        _git_out(root, "add", NOTES_FOLDER)
        _git_out(root, "commit", "-m", f"docs: add the notes agents left ({day})")
    finally:
        _git_out(root, "switch", start)
    url = open_pr(root, base, branch, f"docs: notes from the agents ({day})", notes_pr_body(notes))
    sent = notes[0].path.parent / "sent" / branch.replace("/", "-")
    sent.mkdir(parents=True, exist_ok=True)
    for note in notes:
        note.path.replace(sent / note.path.name)  # out of the inbox: they live in the PR now
    return url
