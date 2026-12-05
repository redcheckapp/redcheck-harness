"""Command line for the person who governs the harness.

    python3 -m harness validate <contract.json>   check a contract (or a draft)
    python3 -m harness activate <contract.json>   validate it and make it the active contract
    python3 -m harness deactivate                 stop: back to read-only
    python3 -m harness status                     what is active right now
    python3 -m harness drafts                     list the drafts agents wrote

Activating needs a person at a terminal: it asks you to type the contract id.
An agent's tools have no interactive terminal, so an agent can never activate
a contract, not even one that lets it run python3. Stopping needs no confirmation.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .contract import EFFECTS, Contract, ContractError, load_contract
from .gate import active_contract_path, drafts_dir, load_active_contract


def describe(contract: Contract) -> str:
    return "\n".join([
        f"{contract.id} v{contract.version} ({contract.mode}): {contract.purpose}",
        f"  Spec:      {contract.spec}",
        f"  Root:      {contract.scope.root}",
        f"  Writes:    {', '.join(contract.scope.write) or '(nothing)'}",
        f"  Forbidden: {', '.join(contract.scope.forbidden) or '(nothing)'}",
        f"  Effects:   {', '.join(e for e in EFFECTS if e in contract.authority.effects)}",
        f"  Commands:  {', '.join(contract.authority.commands) or '(none)'}",
        f"  Window:    {contract.limits.starts_at.isoformat()} -> {contract.limits.expires_at.isoformat()}",
        f"  Budget:    {contract.limits.max_effects} effects",
    ])


def validate(path: str) -> int:
    try:
        contract = load_contract(path)
    except ContractError as exc:
        print(exc, file=sys.stderr)
        return 1
    print("Valid.\n" + describe(contract))
    return 0


def activate(path: str, interactive: bool | None = None, ask: Callable[[str], str] = input) -> int:
    try:
        contract = load_contract(path)
    except ContractError as exc:
        print(exc, file=sys.stderr)
        return 1
    if interactive is None:
        interactive = sys.stdin.isatty()
    if not interactive:
        print("Activating a contract needs a person at an interactive terminal. Refused.", file=sys.stderr)
        return 1
    print(describe(contract))
    if ask(f"\nType {contract.id} to activate it: ").strip() != contract.id:
        print("Not activated.")
        return 1
    target = active_contract_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".tmp")
    temporary.write_text(Path(path).read_text(encoding="utf-8"), encoding="utf-8")
    os.replace(temporary, target)  # atomic: the gate never reads a half-written contract
    print(f"{contract.id} is active. Stop it anytime with: python3 -m harness deactivate")
    return 0


def deactivate() -> int:
    target = active_contract_path()
    if target.exists():
        target.unlink()
        print("Deactivated. Agents are back to read-only.")
    else:
        print("Nothing was active.")
    return 0


def status() -> int:
    contract, why = load_active_contract(datetime.now(timezone.utc))
    print(describe(contract) if contract else f"Read-only: {why}.")
    return 0


def drafts() -> int:
    found = sorted(drafts_dir().glob("*.json")) if drafts_dir().exists() else []
    if not found:
        print("No drafts.")
    for path in found:
        try:
            contract = load_contract(path)
            print(f"{path}\n  valid: {contract.id} v{contract.version} ({contract.mode}): {contract.purpose}")
        except ContractError as exc:
            print(f"{path}\n  NOT valid: {len(exc.errors)} problem(s), see: python3 -m harness validate {path}")
    return 0


def main(argv: list[str]) -> int:
    commands = {"validate": (validate, 1), "activate": (activate, 1), "deactivate": (deactivate, 0),
                "status": (status, 0), "drafts": (drafts, 0)}
    if not argv or argv[0] not in commands or len(argv) - 1 != commands[argv[0]][1]:
        print(__doc__, file=sys.stderr)
        return 2
    function, _ = commands[argv[0]]
    return function(*argv[1:])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
