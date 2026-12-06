"""Spec format, validator and the binding between a contract and its spec.

A spec says what to build: Markdown in the work repo, written by a person. The
agent reads it; the harness reads only what it needs to hold the work to it:

    # Spec: <title>
    ## Context
    ## Requirements
    ## Acceptance criteria      a table: | Id | Check | How |, each How "`<command>` exits 0"
    ## Out of scope

Other sections are allowed. The acceptance criteria are the part that matters to
the harness: they become the contract's postconditions, so "done" means the same
thing in the spec the person wrote and in the check that closes the sprint.

A contract is bound to one exact version of its spec by spec_sha256. If the spec
changes afterwards (by anyone), activating, checking and night sprints refuse
until a person writes a contract for the new version. A spec can never be inside
scope.write: the agent would be able to rewrite what "done" means.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from .contract import SHELL_METACHARACTERS, Contract

REQUIRED_SECTIONS = ("Context", "Requirements", "Acceptance criteria", "Out of scope")
CRITERIA_HEADER = ("id", "check", "how")
CRITERION_ID = re.compile(r"^[a-z0-9][a-z0-9-]*$")
HOW = re.compile(r"^`([^`]+)` exits 0$")


@dataclass(frozen=True)
class Criterion:
    id: str
    check: str
    command: str


@dataclass(frozen=True)
class Spec:
    title: str
    criteria: tuple[Criterion, ...]
    sha256: str


class SpecError(ValueError):
    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("Invalid spec:\n" + "\n".join(f"- {e}" for e in errors))


def sha256(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _sections(lines: list[str]) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    current = None
    for line in lines:
        if line.startswith("## "):
            current = line[3:].strip().lower()
            sections.setdefault(current, [])
        elif current is not None:
            sections[current].append(line)
    return sections


def _cells(row: str) -> list[str]:
    return [cell.strip() for cell in row.strip().strip("|").split("|")]


def _criteria(body: list[str], errors: list[str]) -> list[Criterion]:
    rows = [line for line in body if line.strip().startswith("|")]
    example = "| Id | Check | How |, then |---|---|---|, then rows like | tests-pass | The suite passes | `npm run test` exits 0 |"
    if len(rows) < 3:
        errors.append(f"Acceptance criteria: needs a table with at least one row. Fix: write {example}.")
        return []
    if tuple(c.lower() for c in _cells(rows[0])) != CRITERIA_HEADER:
        errors.append(f"Acceptance criteria: the table header must be | Id | Check | How |. Fix: write {example}.")
        return []
    criteria: list[Criterion] = []
    seen: set[str] = set()
    for number, row in enumerate(rows[2:], 1):
        where = f"Acceptance criteria, row {number}"
        cells = _cells(row)
        if len(cells) != 3:
            errors.append(f"{where}: has {len(cells)} cells, needs 3 (Id, Check, How).")
            continue
        criterion_id, check, how = cells
        problems_before = len(errors)
        if not CRITERION_ID.match(criterion_id):
            errors.append(f"{where}: id '{criterion_id}' must be lowercase letters, digits and dashes, e.g. tests-pass.")
        elif criterion_id in seen:
            errors.append(f"{where}: id '{criterion_id}' is repeated. Fix: give each criterion its own id.")
        seen.add(criterion_id)
        if not check:
            errors.append(f"{where}: the Check cell is empty. Fix: say in words what it checks.")
        match = HOW.match(how)
        if not match:
            errors.append(f"{where}: How must be exactly \"`<command>` exits 0\", got '{how}'.")
        elif SHELL_METACHARACTERS.search(match.group(1)):
            errors.append(f"{where}: the command '{match.group(1)}' contains shell operators (; & | < > ` $). "
                          "Fix: one plain command per criterion.")
        if len(errors) == problems_before:
            criteria.append(Criterion(criterion_id, check, match.group(1)))
    return criteria


def parse_spec(text: str) -> tuple[str, list[Criterion], list[str]]:
    """Return the title, the criteria and every problem found. No problems means valid."""
    errors: list[str] = []
    lines = text.splitlines()
    first = next((line for line in lines if line.strip()), "")
    title = first[2:].strip() if first.startswith("# ") else ""
    if not title:
        errors.append("title: the spec must start with a '# ' heading. Fix: e.g. '# Spec: tests for feedback.ts'.")
    sections = _sections(lines)
    for name in REQUIRED_SECTIONS:
        body = sections.get(name.lower())
        if body is None:
            errors.append(f"missing section '## {name}'. Fix: add it.")
        elif not any(line.strip() for line in body):
            errors.append(f"section '## {name}' is empty. Fix: fill it in (write 'Nothing.' if there is nothing).")
    criteria = _criteria(sections.get("acceptance criteria", []), errors) if "acceptance criteria" in sections else []
    return title, criteria, errors


def load_spec(path: str | Path) -> Spec:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise SpecError([f"can't read {path}: {exc}"]) from None
    title, criteria, errors = parse_spec(text)
    if errors:
        raise SpecError(errors)
    return Spec(title, tuple(criteria), sha256(path))


def binding_problems(contract: Contract) -> list[str]:
    """Why the contract no longer holds the work to its spec. Empty means it does."""
    path = Path(contract.scope.root) / contract.spec
    try:
        spec = load_spec(path)
    except SpecError as exc:
        return [f"spec {contract.spec}: {e}" for e in exc.errors]
    if spec.sha256 != contract.spec_sha256:
        return [f"spec {contract.spec} changed after {contract.id} v{contract.version} was written (its sha256 is now "
                f"{spec.sha256}). Review the change, then write a new version of the contract for it."]
    posts = {p.id: p for p in contract.postconditions}
    problems = []
    for criterion in spec.criteria:
        post = posts.get(criterion.id)
        if post is None or post.command != criterion.command:
            problems.append(f"spec {contract.spec}: acceptance criterion '{criterion.id}' (`{criterion.command}`) is not "
                            "a postcondition of the contract. Fix: add it with the same id and command.")
    return problems
