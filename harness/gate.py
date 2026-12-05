"""The gate: decides, outside the model, whether one action fits the active contract.

The gate only knows neutral Actions (an effect plus a path or a command). Each
harness adapter translates its own tool calls into Actions, so the same gate
works for Claude Code, Codex or anything else.

Rules:
- Without a valid, current contract, only reading is allowed.
- With one, every effect must be granted, writes must stay inside scope.write,
  and commands must be listed in the contract.
- scope.forbidden and well-known secret paths can never be touched, not even read.
- The harness state (where contracts live) can never be written by the agent.
- Unknown tools are denied. The adapter denies too if the gate itself fails.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timezone
from fnmatch import fnmatch
from pathlib import Path

from .contract import EFFECTS, SHELL_METACHARACTERS, Contract, ContractError, load_contract

NO_EFFECT = "none"  # tools that only talk to the person or plan (no effect on the world)

SECRET_PATTERNS = (
    "*/.ssh/*", "*/.gnupg/*", "*/.aws/*", "*/.azure/*", "*/.config/gh/*",
    "*/.env", "*/.env.*", "*.pem", "*.key", "*id_rsa*", "*id_ed25519*",
)


@dataclass(frozen=True)
class Action:
    """One thing the agent wants to do, in harness-neutral terms."""

    effect: str  # one of contract.EFFECTS, NO_EFFECT, or anything else (= unknown)
    tool: str = ""  # the harness's own tool name, only for messages
    path: str | None = None  # absolute path, for read/write
    command: str | None = None  # for run
    cwd: str | None = None  # where a command would run


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str


def state_dir() -> Path:
    """Where the harness keeps its state. Overridable for tests."""
    return Path(os.environ.get("REDCHECK_HARNESS_HOME", Path.home() / ".redcheck-harness")).expanduser().resolve()


def active_contract_path() -> Path:
    return state_dir() / "active.json"


def load_active_contract(now: datetime) -> tuple[Contract | None, str]:
    """Return the active contract, or None plus the reason there isn't a usable one."""
    path = active_contract_path()
    if not path.exists():
        return None, "there is no active contract"
    try:
        return load_contract(path, now), ""
    except ContractError as exc:
        more = f" (and {len(exc.errors) - 1} more problems)" if len(exc.errors) > 1 else ""
        return None, f"the active contract is not valid: {exc.errors[0]}{more}"


def _inside(path: Path, root: Path) -> bool:
    return path == root or path.is_relative_to(root)


def _matches(relative: str, patterns: tuple[str, ...]) -> str | None:
    return next((p for p in patterns if fnmatch(relative, p)), None)


def _allowed_command(command: str, allowed: tuple[str, ...]) -> bool:
    """A listed command, exactly or followed by arguments ('git add' allows 'git add src/a.ts')."""
    return any(command == a or command.startswith(a + " ") for a in allowed)


def deny(reason: str) -> Decision:
    return Decision(False, reason)


def decide(action: Action, contract: Contract | None, now: datetime, why_no_contract: str = "") -> Decision:
    """The heart of the gate. Pure: same inputs, same decision."""
    if action.effect == NO_EFFECT:
        return Decision(True, "no effect on the world")
    if action.effect not in EFFECTS:
        return deny(f"Unknown tool '{action.tool}': the gate does not know what it does, so it is denied. "
                    "Use another tool, or ask the person to teach the adapter about it.")

    path = Path(action.path).resolve() if action.path else None
    if path is not None:
        secret = _matches(str(path), SECRET_PATTERNS)
        if secret:
            return deny(f"'{path}' looks like a secret ({secret}); the harness never lets an agent touch it.")
        if action.effect == "write" and _inside(path, state_dir()):
            return deny("The harness state (contracts, evidence) can never be written by the agent. "
                        "Contracts are written and activated by a person.")

    root = Path(contract.scope.root).resolve() if contract else None

    if action.effect == "read":
        if contract and path is not None and _inside(path, root):
            forbidden = _matches(path.relative_to(root).as_posix(), contract.scope.forbidden)
            if forbidden:
                return deny(f"'{path}' is forbidden by {contract.id} ({forbidden}), even for reading.")
        return Decision(True, "reading is allowed")

    if contract is None:
        return deny(f"Only reading is allowed because {why_no_contract}. "
                    f"To {action.effect}, propose a contract and ask the person to activate it.")
    if now < contract.limits.starts_at:
        return deny(f"{contract.id} only starts at {contract.limits.starts_at.isoformat()}. Wait until then.")
    if action.effect not in contract.authority.effects:
        return deny(f"{contract.id} does not grant the '{action.effect}' effect. If it is needed, "
                    "stop and propose an amendment to the person; do not look for a way around it.")

    if action.effect == "write":
        if path is None or not _inside(path, root):
            return deny(f"'{path}' is outside {contract.id}'s root ({root}).")
        relative = path.relative_to(root).as_posix()
        forbidden = _matches(relative, contract.scope.forbidden)
        if forbidden:
            return deny(f"'{relative}' is forbidden by {contract.id} ({forbidden}).")
        if not _matches(relative, contract.scope.write):
            return deny(f"'{relative}' is not in {contract.id}'s writable paths: {', '.join(contract.scope.write)}.")

    if action.effect == "run":
        command = (action.command or "").strip()
        if SHELL_METACHARACTERS.search(command):
            return deny("Commands with shell operators (; & | < > ` $) are never run: they can hide extra actions. "
                        "Run each command on its own.")
        cwd = Path(action.cwd or ".").resolve()
        if not _inside(cwd, root):
            return deny(f"Commands may only run inside {contract.id}'s root ({root}), not in '{cwd}'.")
        if not _allowed_command(command, contract.authority.commands):
            return deny(f"'{command}' is not one of {contract.id}'s commands: {', '.join(contract.authority.commands)}.")

    return Decision(True, f"within {contract.id}")


def evaluate(action: Action, now: datetime | None = None) -> Decision:
    """Load the active contract and decide. What adapters call."""
    now = now or datetime.now(timezone.utc)
    contract, why = load_active_contract(now)
    return decide(action, contract, now, why)
