"""Test helper: real specs on disk, so contracts can be bound to them."""

from pathlib import Path

from harness.spec import sha256


def spec_text(title="Spec: a test task", criteria=(("tests-pass", "true"),)):
    rows = "\n".join(f"| {cid} | It works | `{command}` exits 0 |" for cid, command in criteria)
    return (f"# {title}\n\n## Context\n\nWhy.\n\n## Requirements\n\n1. Do it.\n\n"
            f"## Acceptance criteria\n\n| Id | Check | How |\n|---|---|---|\n{rows}\n\n## Out of scope\n\nNothing.\n")


def write_spec(root, relative, criteria=(("tests-pass", "true"),)):
    """Write a valid spec at root/relative and return its sha256."""
    path = Path(root) / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(spec_text(criteria=criteria), encoding="utf-8")
    return sha256(path)


def bind(data, root):
    """Write the contract's spec with its postconditions as criteria, and bind the contract to it."""
    criteria = tuple((p["id"], p["command"]) for p in data["postconditions"])
    data["spec_sha256"] = write_spec(root, data["spec"], criteria)
    return data
