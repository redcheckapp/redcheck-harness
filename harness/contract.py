"""Contract format and validator.

A spec says what is expected. A contract says what is authorized to happen,
within which limits and until when. The gate only reads contracts
that passed this validator, so the validator is strict on purpose:

- Anything ambiguous is rejected, never interpreted in good faith.
- Every error says how to fix it, and all errors are reported at once.
- A contract without an expiry, or already expired, is invalid.

Usage:  python3 -m harness.contract path/to/contract.json
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from fnmatch import fnmatch
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from typing import Any

# Effects, from least to most risky.
EFFECTS = ("read", "write", "run", "git-local", "network", "git-remote", "push-main", "publish")
MODES = ("day", "night")
# At night agents may push their own branches (git-remote), never the main line (push-main).
NIGHT_FORBIDDEN_EFFECTS = ("network", "push-main", "publish")
NIGHT_MAX_DURATION = timedelta(hours=12)
# Files that instruct future agents. Nobody reviews them overnight, and the next
# task's agent would follow whatever the previous one wrote.
AGENT_INSTRUCTION_FILES = ("CLAUDE.md", "CLAUDE.local.md", "AGENTS.md")
AGENT_INSTRUCTION_SAMPLES = AGENT_INSTRUCTION_FILES + (".claude/rules/notes.md",)
SUPPORTED_EXPECT = ("exit 0",)
ID_PATTERN = re.compile(r"^C-\d{4,}$")
SHELL_METACHARACTERS = re.compile(r"[;&|<>`$\n]")
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")

TOP_KEYS = ("id", "version", "purpose", "spec", "spec_sha256", "mode", "scope", "authority", "limits", "postconditions")
SCOPE_KEYS = ("root", "write", "forbidden")
AUTHORITY_KEYS = ("effects", "commands")
LIMITS_KEYS = ("starts_at", "expires_at", "max_effects")
POSTCONDITION_KEYS = ("id", "command", "expect")


@dataclass(frozen=True)
class Scope:
    root: str
    write: tuple[str, ...]
    forbidden: tuple[str, ...]


@dataclass(frozen=True)
class Authority:
    effects: frozenset[str]
    commands: tuple[str, ...]


@dataclass(frozen=True)
class Limits:
    starts_at: datetime
    expires_at: datetime
    max_effects: int


@dataclass(frozen=True)
class Postcondition:
    id: str
    command: str
    expect: str


@dataclass(frozen=True)
class Contract:
    id: str
    version: int
    purpose: str
    spec: str
    spec_sha256: str
    mode: str
    scope: Scope
    authority: Authority
    limits: Limits
    postconditions: tuple[Postcondition, ...]


class ContractError(ValueError):
    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("Invalid contract:\n" + "\n".join(f"- {e}" for e in errors))


# ---------------------------------------------------------------- field checks


def _object(value: Any, where: str, keys: tuple[str, ...], errors: list[str]) -> bool:
    """Check that value is an object with exactly the expected keys."""
    if not isinstance(value, dict):
        errors.append(f"{where}: must be an object. Fix: use {{...}} with the fields {', '.join(keys)}.")
        return False
    for key in keys:
        if key not in value:
            errors.append(f"{where}: missing '{key}'. Fix: add it.")
    for key in value:
        if key not in keys:
            errors.append(f"{where}: unknown field '{key}'. Fix: remove it or check its spelling (allowed: {', '.join(keys)}).")
    return True


def _text(value: Any, where: str, errors: list[str]) -> bool:
    if not isinstance(value, str) or not value.strip():
        errors.append(f"{where}: must be a non-empty string.")
        return False
    return True


def _text_list(value: Any, where: str, errors: list[str]) -> list[str] | None:
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        errors.append(f"{where}: must be a list of non-empty strings.")
        return None
    duplicates = sorted({v for v in value if value.count(v) > 1})
    if duplicates:
        errors.append(f"{where}: duplicated entries {duplicates}. Fix: list each one once.")
    return value


def _relative_path(value: str, where: str, errors: list[str]) -> None:
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts:
        errors.append(f"{where}: '{value}' must be relative to scope.root and must not contain '..'.")


def _moment(value: Any, where: str, errors: list[str]) -> datetime | None:
    if not isinstance(value, str):
        errors.append(f"{where}: must be an ISO 8601 date-time string, e.g. 2030-01-07T20:00:00+01:00.")
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        errors.append(f"{where}: '{value}' is not an ISO 8601 date-time. Fix: use e.g. 2030-01-07T20:00:00+01:00.")
        return None
    if moment.tzinfo is None:
        errors.append(f"{where}: '{value}' has no timezone, so it is ambiguous. Fix: add one, e.g. +01:00 or Z.")
        return None
    return moment


def _positive_int(value: Any, where: str, errors: list[str]) -> bool:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        errors.append(f"{where}: must be an integer greater than 0.")
        return False
    return True


# ---------------------------------------------------------------- validation


def validate(data: Any, now: datetime | None = None) -> list[str]:
    """Return every problem found in the contract. An empty list means valid."""
    now = now or datetime.now(timezone.utc)
    errors: list[str] = []
    if not _object(data, "contract", TOP_KEYS, errors):
        return errors

    # Identity and purpose
    if "id" in data and _text(data["id"], "id", errors) and not ID_PATTERN.match(data["id"]):
        errors.append(f"id: '{data['id']}' must look like C-0001.")
    if "version" in data:
        _positive_int(data["version"], "version", errors)
    if "purpose" in data:
        _text(data["purpose"], "purpose", errors)
    if "spec" in data and _text(data["spec"], "spec", errors):
        _relative_path(data["spec"], "spec", errors)
    if "spec_sha256" in data and (not isinstance(data["spec_sha256"], str) or not SHA256_PATTERN.match(data["spec_sha256"])):
        errors.append("spec_sha256: must be the spec's SHA-256 in lowercase hex, which binds the contract to that exact "
                      "version of the spec. Fix: python3 -m harness spec <spec.md> prints it.")
    mode = data.get("mode")
    if "mode" in data and mode not in MODES:
        errors.append(f"mode: '{mode}' is not a mode. Fix: use one of {', '.join(MODES)}.")

    # Scope: where it may work
    write: list[str] = []
    forbidden: list[str] = []
    if "scope" in data and _object(data["scope"], "scope", SCOPE_KEYS, errors):
        scope = data["scope"]
        if "root" in scope and _text(scope["root"], "scope.root", errors) and not PurePosixPath(scope["root"]).is_absolute():
            errors.append(f"scope.root: '{scope['root']}' must be an absolute path.")
        write = _text_list(scope.get("write", []), "scope.write", errors) or []
        forbidden = _text_list(scope.get("forbidden", []), "scope.forbidden", errors) or []
        for i, pattern in enumerate(write):
            _relative_path(pattern, f"scope.write[{i}]", errors)
        for i, pattern in enumerate(forbidden):
            _relative_path(pattern, f"scope.forbidden[{i}]", errors)
        for pattern in sorted(set(write) & set(forbidden)):
            errors.append(f"scope: '{pattern}' is both writable and forbidden. Fix: keep it in only one list.")

    # The agent must be able to read its own spec, and never change it: it would
    # rewrite what "done" means. Paths outside scope.write are already read-only,
    # so keeping the spec out of scope.write is all it takes.
    if isinstance(data.get("spec"), str):
        hit = next((p for p in write if fnmatch(data["spec"], p)), None)
        if hit:
            errors.append(f"spec: '{data['spec']}' matches the writable pattern '{hit}', so the agent could rewrite its "
                          "own acceptance criteria. Fix: narrow scope.write so it leaves the spec out.")
        hit = next((p for p in forbidden if fnmatch(data["spec"], p)), None)
        if hit:
            errors.append(f"spec: '{data['spec']}' matches the forbidden pattern '{hit}', so the agent could not "
                          "even read its own spec. Fix: remove the pattern; anything outside scope.write is already read-only.")

    # Authority: what kind of things it may do, and which exact commands
    effects: set[str] = set()
    commands: list[str] = []
    if "authority" in data and _object(data["authority"], "authority", AUTHORITY_KEYS, errors):
        authority = data["authority"]
        listed = _text_list(authority.get("effects", []), "authority.effects", errors) or []
        for effect in listed:
            if effect not in EFFECTS:
                errors.append(f"authority.effects: '{effect}' is not an effect. Fix: use only {', '.join(EFFECTS)}.")
        effects = {e for e in listed if e in EFFECTS}
        if not listed:
            errors.append("authority.effects: is empty. Fix: list at least 'read'.")
        commands = _text_list(authority.get("commands", []), "authority.commands", errors) or []
        for i, command in enumerate(commands):
            if SHELL_METACHARACTERS.search(command):
                errors.append(f"authority.commands[{i}]: '{command}' contains shell operators (; & | < > ` $). "
                              "Compound commands hide extra actions. Fix: list each command on its own.")

    # Cross-checks between scope and authority
    if "authority" in data and "scope" in data:
        if write and "write" not in effects:
            errors.append("scope.write lists paths but 'write' is not in authority.effects. Fix: add the effect or empty the list.")
        if "write" in effects and not write:
            errors.append("authority.effects has 'write' but scope.write is empty. Fix: list where it may write, or drop the effect.")
        if commands and "run" not in effects:
            errors.append("authority.commands lists commands but 'run' is not in authority.effects. Fix: add the effect or empty the list.")
        if "run" in effects and not commands:
            errors.append("authority.effects has 'run' but authority.commands is empty. Fix: list the exact commands, or drop the effect.")
        for command in commands:
            words = command.split()
            if words[0] == "git" and "git-local" not in effects:
                errors.append(f"authority.commands: '{command}' needs the 'git-local' effect.")
            if words[:2] == ["git", "push"] and "git-remote" not in effects:
                errors.append(f"authority.commands: '{command}' needs the 'git-remote' effect.")
            if words[0] == "gh" and "git-remote" not in effects:
                # gh talks to GitHub: a pull request publishes the agent's branch just as a push does
                errors.append(f"authority.commands: '{command}' needs the 'git-remote' effect.")
        if "push-main" in effects and not any(c.split()[:2] == ["git", "push"] for c in commands):
            errors.append("authority.effects has 'push-main' but 'git push' is not a command. Fix: add it, or drop the effect.")

    # Limits: until when and how much
    starts_at = expires_at = None
    if "limits" in data and _object(data["limits"], "limits", LIMITS_KEYS, errors):
        limits = data["limits"]
        starts_at = _moment(limits.get("starts_at"), "limits.starts_at", errors) if "starts_at" in limits else None
        expires_at = _moment(limits.get("expires_at"), "limits.expires_at", errors) if "expires_at" in limits else None
        if "max_effects" in limits:
            _positive_int(limits["max_effects"], "limits.max_effects", errors)
        if starts_at and expires_at and expires_at <= starts_at:
            errors.append("limits: expires_at must be later than starts_at.")
        if expires_at and expires_at <= now:
            errors.append(f"limits.expires_at: the contract expired at {expires_at.isoformat()}. Fix: write a new version with a new expiry.")

    # Night mode: unattended, so tighter rules
    if mode == "night":
        for effect in NIGHT_FORBIDDEN_EFFECTS:
            if effect in effects:
                errors.append(f"mode night: the '{effect}' effect is not allowed while nobody is watching. "
                              "Fix: remove it, or make this a day contract.")
        for pattern in write:
            hit = next((s for s in AGENT_INSTRUCTION_SAMPLES if fnmatch(s, pattern)), None)
            if hit:
                errors.append(f"mode night: scope.write '{pattern}' covers agent instructions ({hit}). Nobody reviews "
                              "them overnight and the next agent would follow them. Fix: narrow the pattern.")
        if starts_at and expires_at and expires_at - starts_at > NIGHT_MAX_DURATION:
            errors.append(f"mode night: lasts {expires_at - starts_at}, more than {NIGHT_MAX_DURATION}. Fix: shorten it.")

    # Postconditions: how we will know it went well
    posts = data.get("postconditions")
    if "postconditions" in data:
        if not isinstance(posts, list) or not posts:
            errors.append("postconditions: must be a non-empty list. Fix: add at least one checkable command.")
        else:
            seen: set[str] = set()
            for i, post in enumerate(posts):
                where = f"postconditions[{i}]"
                if not _object(post, where, POSTCONDITION_KEYS, errors):
                    continue
                if "id" in post and _text(post["id"], f"{where}.id", errors):
                    if post["id"] in seen:
                        errors.append(f"{where}.id: '{post['id']}' is repeated. Fix: give each postcondition its own id.")
                    seen.add(post["id"])
                if "command" in post and _text(post["command"], f"{where}.command", errors) and SHELL_METACHARACTERS.search(post["command"]):
                    errors.append(f"{where}.command: contains shell operators. Fix: use a single plain command.")
                if "expect" in post and post["expect"] not in SUPPORTED_EXPECT:
                    errors.append(f"{where}.expect: '{post['expect']}' is not supported. Fix: use one of {', '.join(SUPPORTED_EXPECT)}.")

    return errors


# ---------------------------------------------------------------- loading


def parse_contract(data: Any, now: datetime | None = None) -> Contract:
    errors = validate(data, now)
    if errors:
        raise ContractError(errors)
    scope, authority, limits = data["scope"], data["authority"], data["limits"]
    return Contract(
        id=data["id"],
        version=data["version"],
        purpose=data["purpose"],
        spec=data["spec"],
        spec_sha256=data["spec_sha256"],
        mode=data["mode"],
        scope=Scope(scope["root"], tuple(scope["write"]), tuple(scope["forbidden"])),
        authority=Authority(frozenset(authority["effects"]), tuple(authority["commands"])),
        limits=Limits(
            datetime.fromisoformat(limits["starts_at"].replace("Z", "+00:00")),
            datetime.fromisoformat(limits["expires_at"].replace("Z", "+00:00")),
            limits["max_effects"],
        ),
        postconditions=tuple(Postcondition(p["id"], p["command"], p["expect"]) for p in data["postconditions"]),
    )


def load_contract(path: str | Path, now: datetime | None = None) -> Contract:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ContractError([f"contract: not valid JSON (line {exc.lineno}, column {exc.colno}): {exc.msg}."]) from None
    return parse_contract(data, now)


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("Usage: python3 -m harness.contract path/to/contract.json", file=sys.stderr)
        return 2
    try:
        contract = load_contract(argv[0])
    except ContractError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"{contract.id} v{contract.version} ({contract.mode}) is valid.")
    print(f"  Purpose: {contract.purpose}")
    print(f"  Effects: {', '.join(e for e in EFFECTS if e in contract.authority.effects)}")
    print(f"  Window:  {contract.limits.starts_at.isoformat()} -> {contract.limits.expires_at.isoformat()}")
    print(f"  Budget:  {contract.limits.max_effects} effects")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
