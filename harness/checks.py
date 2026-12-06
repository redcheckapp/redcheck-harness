"""Running a contract's postconditions, the harness's own way of knowing a task is done.

The harness runs them itself instead of trusting what the agent says. Results go
to the evidence log. Used by `python3 -m harness check` and by night sprints. Each result records the
commit it ran on, if the tree was clean: a hotfix may push only a checked commit.
"""

from __future__ import annotations

import shlex
import subprocess
from dataclasses import dataclass
from datetime import datetime

from . import evidence
from .contract import Contract

TIMEOUT_SECONDS = 15 * 60


@dataclass(frozen=True)
class CheckResult:
    id: str
    command: str
    exit_code: int
    passed: bool
    output_tail: str


def run_command(command: str, cwd: str) -> tuple[int, str]:
    """Run one plain command (no shell) and return its exit code and the end of its output."""
    try:
        done = subprocess.run(shlex.split(command), cwd=cwd, capture_output=True, text=True, timeout=TIMEOUT_SECONDS)
        return done.returncode, (done.stdout + done.stderr)[-2000:]
    except FileNotFoundError:
        return 127, f"command not found: {shlex.split(command)[0]}"
    except subprocess.TimeoutExpired:
        return -1, f"timed out after {TIMEOUT_SECONDS} seconds"


def clean_commit(root: str) -> str | None:
    """HEAD, if the tree has nothing uncommitted: then the checks ran on exactly that commit."""
    status = subprocess.run(["git", "status", "--porcelain"], cwd=root, capture_output=True, text=True)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True)
    if status.returncode or head.returncode or status.stdout.strip():
        return None
    return head.stdout.strip()


def run_postconditions(contract: Contract, now: datetime) -> list[CheckResult]:
    results = []
    commit = clean_commit(contract.scope.root)  # before running: checks may leave files behind
    for post in contract.postconditions:
        exit_code, tail = run_command(post.command, contract.scope.root)
        passed = exit_code == 0  # the only expectation supported today: "exit 0"
        evidence.record_postcondition(now, contract.id, contract.version, post.id, post.command, exit_code, passed,
                                      tail, commit)
        results.append(CheckResult(post.id, post.command, exit_code, passed, tail))
    return results
