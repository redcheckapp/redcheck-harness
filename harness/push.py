"""Pushing, judged by the gate: agents publish their own branches; main only for a checked hotfix.

A contract with the 'git-remote' effect and the 'git push' command lets the agent
publish its work, in one exact form: `git push [-u] <remote> <branch>`. No force,
no deletions, no tags, no refspecs: each of those could rewrite or remove what
others rely on. Never the main line (main, master, the remote's default branch).
At night, only branches named agent/..., the ones the night loop makes.

Pushing the main line is a hotfix. It needs the 'push-main' effect, which only a
day contract can grant: the person activating a hotfix contract is how they ask
for it. Even then the agent's word is not enough. The gate lets it through only if:
- the harness itself ran every postcondition on that exact commit, with a clean
  tree, and they all passed (`python3 -m harness check` records the commit);
- the push does not change or delete any test that already exists upstream, so
  "the tests pass" can't mean "the tests were edited until they pass".

With 'gh pr create' too, the agent opens a pull request from the branch it pushed,
on this repo: --repo and --head are denied, so it can't open one elsewhere or for
someone else's branch. A pull request asks a person to merge; it changes no branch.

Committing needs no push rules: a commit stays local. But a commit the gate allows
on the agent's own branch (never the main line; at night, only agent/...) is marked
unattended, so adapters can let it run without asking the person (see gate.py).

Ending a contract asks for the same proof: a day contract's work is finished, and
the agent may deactivate it, once everything is committed and every postcondition
passed on that commit.

This is the only part of the gate that asks git about the repo. If git can't
answer, the push is denied, and a commit is not marked unattended.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from . import evidence
from .contract import Contract

MAIN_LINE = ("main", "master")
NIGHT_BRANCH_PREFIX = "agent/"
PUSH_FORM = "git push -u origin <branch>"
PR_FORM = 'gh pr create --title "<type: what changed>" --body "<why and what>"'
PR_OTHER_TARGET_FLAGS = ("-R", "--repo", "-H", "--head")
UPSTREAM_FLAGS = ("-u", "--set-upstream")
BRANCH_NAME = re.compile(r"^[A-Za-z0-9._][A-Za-z0-9._/-]*$")
# Files that look like tests in the RedCheck stacks: Java (src/test, *Test.java), TS (*.test.ts,
# *.spec.ts, __tests__), Python (tests/, test_*.py, *_test.py).
TEST_PATH = re.compile(r"(^|/)(tests?|__tests__)/|(^|/)test_[^/]*$|_test\.[^/]+$|\.(test|spec)\.[^/]+$|Tests?\.[^/]+$")
GIT_TIMEOUT_SECONDS = 10


def _git(cwd: Path, *args: str) -> str | None:
    """git's output, or None if it failed (the caller denies)."""
    try:
        done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=GIT_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def _main_line(cwd: Path, remote: str) -> set[str]:
    names = set(MAIN_LINE)
    default = _git(cwd, "symbolic-ref", "--short", f"refs/remotes/{remote}/HEAD")
    if default and "/" in default:
        names.add(default.split("/", 1)[1])
    return names


def on_own_branch(cwd: Path, contract: Contract) -> bool:
    """Whether a commit here lands on the agent's own branch: never the main line of any remote
    (and at night, only agent/...). Detached HEAD, or git not answering, counts as no."""
    branch = _git(cwd, "symbolic-ref", "--quiet", "--short", "HEAD")
    remotes = _git(cwd, "remote")
    if not branch or remotes is None:
        return False
    main_line = set(MAIN_LINE).union(*(_main_line(cwd, remote) for remote in remotes.split()))
    if branch in main_line:
        return False
    return contract.mode != "night" or branch.startswith(NIGHT_BRANCH_PREFIX)


def last_checked_commit(contract: Contract) -> dict[str, str | None]:
    """For each postcondition, the commit its latest passing run was on (None if the latest run failed or ran on a dirty tree)."""
    latest: dict[str, str | None] = {}
    for record in evidence.postconditions(evidence.read_records(evidence.log_path(contract.id))):
        if record.get("version") == contract.version:
            latest[record["id"]] = record.get("commit") if record.get("passed") else None
    return latest


def unchecked(contract: Contract, commit: str) -> list[str]:
    """The postconditions whose latest run did not pass on this exact commit."""
    checked = last_checked_commit(contract)
    return [p.id for p in contract.postconditions if checked.get(p.id) != commit]


def unfinished(contract: Contract) -> str | None:
    """Why the contract's work is not finished yet, or None: everything committed, and every
    postcondition passed on that commit. The same proof a hotfix needs, asked of the root's HEAD."""
    root = Path(contract.scope.root)
    head = _git(root, "rev-parse", "--verify", "HEAD")
    status = _git(root, "status", "--porcelain")
    if head is None or status is None:
        return f"The gate can't ask git about {root}, so it can't tell the work is finished."
    if status:
        return "There are uncommitted changes. Commit everything first, then run 'python3 -m harness check'."
    missing = unchecked(contract, head)
    if missing:
        return (f"Run 'python3 -m harness check' from the harness folder on this commit ({head[:12]}) first; "
                f"not yet passed on it: {', '.join(missing)}.")
    return None


def changed_tests(cwd: Path, upstream: str, commit: str) -> list[str]:
    """Existing test files the push would change or delete. Adding tests is fine."""
    out = _git(cwd, "diff", "--name-status", "--no-renames", upstream, commit)
    if out is None:
        return ["(git could not compare with the remote)"]
    changed = []
    for line in out.splitlines():
        status, _, path = line.partition("\t")
        if status != "A" and TEST_PATH.search(path):
            changed.append(path)
    return changed


def _hotfix(cwd: Path, remote: str, branch: str, contract: Contract) -> str | None:
    if "push-main" not in contract.authority.effects:
        return (f"'{branch}' is the main line, and {contract.id} does not grant 'push-main'. Push your own branch "
                f"instead ({PUSH_FORM}). A hotfix to {branch} needs a hotfix contract the person activates.")
    commit = _git(cwd, "rev-parse", "--verify", f"refs/heads/{branch}")
    upstream = f"refs/remotes/{remote}/{branch}"
    if commit is None or _git(cwd, "rev-parse", "--verify", upstream) is None:
        return f"The gate can't find both the local {branch} and {remote}/{branch} to compare. Fetch first."
    if _git(cwd, "merge-base", "--is-ancestor", upstream, commit) is None:
        return f"Local {branch} does not build on {remote}/{branch}; pushing it would need a force. Never force the main line."
    missing = unchecked(contract, commit)
    if missing:
        return (f"Before pushing {branch}, the harness must check this exact commit ({commit[:12]}): commit everything, "
                f"then run 'python3 -m harness check' from the harness folder. Not yet passed on it: {', '.join(missing)}.")
    tests = changed_tests(cwd, upstream, commit)
    if tests:
        return (f"The push changes or deletes tests that already exist on {remote}/{branch}: {', '.join(tests[:5])}. "
                "A hotfix may add tests, never edit existing ones to make them pass. Ask the person.")
    return None


def check_pr(words: list[str]) -> str | None:
    """Why this `gh pr create` is denied, or None if it may run."""
    flag = next((w for w in words[3:] if w.startswith(PR_OTHER_TARGET_FLAGS)), None)
    if flag:
        return (f"'{flag}' would open the pull request on another repo or branch. Push your branch first, "
                f"then from it: {PR_FORM}.")
    return None


def check_push(words: list[str], cwd: Path, contract: Contract) -> str | None:
    """Why this `git push` is denied, or None if it may run."""
    flags = [w for w in words[2:] if w.startswith("-")]
    positional = [w for w in words[2:] if not w.startswith("-")]
    if any(f not in UPSTREAM_FLAGS for f in flags) or len(positional) != 2:
        return f"Push in exactly this form: {PUSH_FORM} (no force, no tags, no deletions, one branch)."
    remote, branch = positional
    remotes = _git(cwd, "remote")
    if remotes is None or remote not in remotes.split():
        return f"'{remote}' is not one of this repo's remotes. Push in exactly this form: {PUSH_FORM}."
    if not BRANCH_NAME.match(branch) or ".." in branch or branch == "HEAD" or branch.startswith("refs/"):
        return f"'{branch}' is not a plain branch name. Push in exactly this form: {PUSH_FORM}."
    if _git(cwd, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}") is None:
        return f"'{branch}' is not a local branch. Push in exactly this form: {PUSH_FORM}."
    merge = _git(cwd, "config", "--get", f"branch.{branch}.merge")
    if merge and merge != f"refs/heads/{branch}":
        return f"'{branch}' tracks '{merge}', so pushing it could land on another branch. Push branches that track themselves."
    if contract.mode == "night" and not branch.startswith(NIGHT_BRANCH_PREFIX):
        return f"At night agents push only their own branches ({NIGHT_BRANCH_PREFIX}...), not '{branch}'."
    if branch in _main_line(cwd, remote):
        return _hotfix(cwd, remote, branch, contract)
    return None
