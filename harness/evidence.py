"""Evidence: an append-only, hash-chained log of every gate decision.

One JSON object per line, one file per contract. Each record carries the hash of
the record before it, so changing or deleting a line in the middle breaks the
chain at that point, and `verify` finds it.

The chain detects tampering; it doesn't prevent someone who can write the file
from rewriting all of it. The agent can't write here at all (the gate protects
the harness state), which is what we need for now.
"""

from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from .contract import EFFECTS
from .state import evidence_dir

try:  # file locking, so parallel tool calls can't interleave the chain
    import fcntl
except ImportError:  # pragma: no cover (Windows)
    fcntl = None

GENESIS = "0" * 64
NO_CONTRACT = "no-contract"
# Reads are logged but don't spend budget; every other effect does.
BUDGETED_EFFECTS = frozenset(EFFECTS) - {"read"}


def log_path(contract_id: str | None) -> Path:
    return evidence_dir() / f"{contract_id or NO_CONTRACT}.jsonl"


def digest(record: dict[str, Any]) -> str:
    """Hash of a record without its own 'hash' field, in a canonical JSON form."""
    body = {k: v for k, v in record.items() if k != "hash"}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def read_records(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


@contextmanager
def _locked(path: Path) -> Iterator[Any]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+", encoding="utf-8") as handle:
        if fcntl:
            fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield handle
        finally:
            if fcntl:
                fcntl.flock(handle, fcntl.LOCK_UN)


def append(contract_id: str | None, entry: dict[str, Any]) -> dict[str, Any]:
    """Add one record at the end of the contract's log, chained to the previous one."""
    path = log_path(contract_id)
    with _locked(path) as handle:
        handle.seek(0)
        lines = [line for line in handle.read().splitlines() if line.strip()]
        last = json.loads(lines[-1]) if lines else None
        record = {"seq": (last["seq"] + 1) if last else 1, **entry, "prev": last["hash"] if last else GENESIS}
        record["hash"] = digest(record)
        handle.seek(0, 2)
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        handle.flush()
    return record


def record_decision(now: datetime, contract_id: str | None, version: int | None,
                    tool: str, effect: str, target: str, allowed: bool, reason: str) -> dict[str, Any]:
    return append(contract_id, {
        "kind": "decision",
        "time": now.isoformat(),
        "contract": contract_id,
        "version": version,
        "tool": tool,
        "effect": effect,
        "target": target,
        "allowed": allowed,
        "reason": reason,
    })


def record_postcondition(now: datetime, contract_id: str, version: int, post_id: str,
                         command: str, exit_code: int, passed: bool, output_tail: str,
                         commit: str | None = None) -> dict[str, Any]:
    return append(contract_id, {
        "kind": "postcondition",
        "time": now.isoformat(),
        "contract": contract_id,
        "version": version,
        "id": post_id,
        "command": command,
        "exit_code": exit_code,
        "passed": passed,
        "output_tail": output_tail,
        "commit": commit,  # the commit it ran on, or None if the tree had uncommitted changes
    })


def decisions(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [r for r in records if r.get("kind", "decision") == "decision"]


def postconditions(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [r for r in records if r.get("kind") == "postcondition"]


def effects_used(contract_id: str, version: int) -> int:
    """How much of this contract version's budget is spent: allowed, budgeted effects."""
    return sum(
        1 for r in decisions(read_records(log_path(contract_id)))
        if r.get("version") == version and r.get("allowed") and r.get("effect") in BUDGETED_EFFECTS
    )


def verify(path: Path) -> list[str]:
    """Check the whole chain. An empty list means it is intact."""
    problems: list[str] = []
    previous = GENESIS
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            problems.append(f"line {number}: not valid JSON.")
            break
        if record.get("prev") != previous:
            problems.append(f"line {number}: does not follow the line before it (a line was removed, added or reordered).")
            break
        if record.get("hash") != digest(record):
            problems.append(f"line {number}: its content was changed after it was written.")
            break
        previous = record["hash"]
    return problems
