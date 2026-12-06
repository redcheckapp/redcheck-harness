"""Command line for the person who governs the harness.

    python3 -m harness spec <spec.md>             check a spec and print its sha256
    python3 -m harness draft <spec.md> [night|hotfix]  write a contract draft from a spec (day by default)
    python3 -m harness validate <contract.json>   check a contract (or a draft)
    python3 -m harness activate <contract.json>   validate it and make it the active contract
    python3 -m harness deactivate                 stop: back to read-only
    python3 -m harness status                     what is active right now
    python3 -m harness drafts                     list the drafts agents wrote
    python3 -m harness evidence [<contract-id>]   check the evidence log and summarise it
    python3 -m harness connect <repo>             plug the gate and the brief into a repo (Claude Code hooks)
    python3 -m harness disconnect <repo>          unplug it
    python3 -m harness check                      run the active contract's postconditions and report
    python3 -m harness night <plan.json>          run a night sprint under the active (night) contract
    python3 -m harness review [<night-folder>]    in the morning: merge, delete or skip each night branch

Activating needs a person at a terminal: it asks you to type the contract id.
An agent's tools have no interactive terminal, so an agent can never activate
a contract, not even one that lets it run python3. Reviewing a night needs one
too, so an agent can never merge its own work. Stopping needs no confirmation.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from . import evidence as ev
from .checks import run_postconditions
from .contract import EFFECTS, Contract, ContractError, load_contract
from .gate import HARNESS_CODE, active_contract_path, drafts_dir, load_active_contract
from .memory import NOTES_FOLDER, inbox
from .state import state_dir
from .spec import SpecError, binding_problems, load_spec

HOOK_COMMAND = f"python3 -I {HARNESS_CODE / 'adapters' / 'claude_code' / 'hook.py'}"
BRIEF_COMMAND = f"python3 -I {HARNESS_CODE / 'adapters' / 'claude_code' / 'session_start.py'}"


def describe(contract: Contract) -> str:
    return "\n".join([
        f"{contract.id} v{contract.version} ({contract.mode}): {contract.purpose}",
        f"  Spec:      {contract.spec} (sha256 {contract.spec_sha256[:12]})",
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


def spec(path: str) -> int:
    try:
        loaded = load_spec(path)
    except SpecError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"Valid: {loaded.title}\n  sha256: {loaded.sha256}\n  Acceptance criteria:")
    for criterion in loaded.criteria:
        print(f"    {criterion.id}: `{criterion.command}` exits 0  ({criterion.check})")
    return 0


def draft(path: str, mode: str = "day") -> int:
    """Write a contract draft from a spec. The person fills in scope.write, reviews the rest, then activates."""
    from .draft import MODES, DraftError, make_draft, next_id, repo_root, write_draft

    if mode not in MODES:
        print(f"Mode must be one of {', '.join(MODES)}, not '{mode}'.", file=sys.stderr)
        return 2
    spec_path = Path(path).expanduser().resolve()
    try:
        loaded = load_spec(spec_path)
        root = repo_root(spec_path)
        data = make_draft(loaded, root, spec_path.relative_to(root).as_posix(), mode,
                          datetime.now(timezone.utc), next_id())
        target = write_draft(data)
    except (SpecError, DraftError) as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"Draft written: {target}")
    print(f"  {len(data['postconditions'])} postconditions from the spec's acceptance criteria, bound to its sha256.")
    print("Before activating it:\n  - fill in scope.write: where the agent may write (the draft is invalid until you do)"
          "\n  - review the commands, the window and the budget")
    if mode == "hotfix":
        print("  - hotfix: it may push main once every postcondition passed on the pushed commit, so make sure the\n"
              "    spec's criteria run the whole test suite")
    print(f"Then: python3 -m harness validate {target}   and   python3 -m harness activate {target}")
    return 0


def activate(path: str, interactive: bool | None = None, ask: Callable[[str], str] = input) -> int:
    try:
        contract = load_contract(path)
    except ContractError as exc:
        print(exc, file=sys.stderr)
        return 1
    problems = binding_problems(contract)
    if problems:
        print("Not activated, the contract is not bound to its spec:\n" + "\n".join(f"- {p}" for p in problems),
              file=sys.stderr)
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


def evidence(contract_id: str | None = None) -> int:
    """Without an id: list the logs. With one: verify its chain and summarise it."""
    if contract_id is None:
        logs = sorted(ev.evidence_dir().glob("*.jsonl")) if ev.evidence_dir().exists() else []
        if not logs:
            print("No evidence yet.")
        for path in logs:
            state = "intact" if not ev.verify(path) else "BROKEN"
            print(f"{path.stem}: {len(ev.read_records(path))} decisions, chain {state}")
        return 0

    path = ev.log_path(contract_id)
    if not path.exists():
        print(f"No evidence for {contract_id}.", file=sys.stderr)
        return 1
    problems = ev.verify(path)
    records = ev.decisions(ev.read_records(path))
    allowed = [r for r in records if r["allowed"]]
    denied = [r for r in records if not r["allowed"]]
    print(f"{contract_id}: {len(records)} decisions, {len(allowed)} allowed, {len(denied)} denied.")
    print("Chain: intact." if not problems else "Chain: BROKEN. " + " ".join(problems))
    for version in sorted({r["version"] for r in records if r["version"] is not None}):
        used = ev.effects_used(contract_id, version)
        print(f"Budget used by v{version}: {used} effects.")
    if denied:
        print("\nDenied attempts (latest 10):")
        for r in denied[-10:]:
            print(f"  {r['time']}  {r['tool']} {r['target']}\n      {r['reason']}")
    checks = ev.postconditions(ev.read_records(path))
    if checks:
        print("\nPostconditions (latest run of each):")
        latest = {r["id"]: r for r in checks}
        for r in latest.values():
            print(f"  {'PASS' if r['passed'] else 'FAIL'}  {r['id']}: {r['command']} (exit {r['exit_code']})")
    return 1 if problems else 0


def _settings_path(repo: str) -> Path | None:
    root = Path(repo).expanduser().resolve()
    if not root.is_dir():
        print(f"'{root}' is not a folder.", file=sys.stderr)
        return None
    return root / ".claude" / "settings.local.json"


def _read_settings(path: Path) -> dict | None:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"{path} is not valid JSON (line {exc.lineno}, column {exc.colno}); fix it first.", file=sys.stderr)
        return None


def _write_settings(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


# The hooks `connect` adds, per Claude Code event: the gate decides every tool call,
# the brief tells the agent the contract when a session starts. Only the gate protects;
# the brief saves the agent from learning the rules one denial at a time.
HOOKS = {
    "PreToolUse": {"matcher": "*", "hooks": [{"type": "command", "command": HOOK_COMMAND}]},
    "SessionStart": {"hooks": [{"type": "command", "command": BRIEF_COMMAND}]},
}


def _state_folders() -> list[str]:
    return [str(state_dir() / "memory"), str(drafts_dir())]


def _planner_model() -> str:
    sys.path.insert(0, str(HARNESS_CODE))  # so adapters/ imports even under python3 -I
    from adapters.claude_code.delegation import PLANNER_MODEL
    return PLANNER_MODEL


def _is_our_hook(event: str, entry: dict) -> bool:
    ours = HOOKS[event]["hooks"][0]["command"]
    return any(h.get("command") == ours for h in entry.get("hooks", []))


def connect(repo: str) -> int:
    """Add our hooks to the repo's local Claude Code settings, keeping what is there."""
    path = _settings_path(repo)
    data = _read_settings(path) if path else None
    if data is None:
        return 1
    added = []
    for event, entry in HOOKS.items():
        entries = data.setdefault("hooks", {}).setdefault(event, [])
        if not any(_is_our_hook(event, e) for e in entries):
            entries.append(json.loads(json.dumps(entry)))  # a copy, never the shared constant
            added.append(event)
    # Claude Code only lets a session write inside its own folder, unless told otherwise. Notes and
    # contract drafts live in the harness state; listing them makes them reachable (from a repo or from
    # the workspace root, which works on several repos), and the gate still decides every write.
    directories = data.setdefault("permissions", {}).setdefault("additionalDirectories", [])
    memory_base = state_dir() / "memory"
    directories[:] = [d for d in directories if Path(d).parent != memory_base]  # per-repo inboxes from older versions
    for folder in _state_folders():
        if folder not in directories:
            directories.append(folder)
            added.append(f"access to {Path(folder).name}/")
    # Opus plans and decides; it may hand the typing to a cheaper subagent (adapters/claude_code/delegation.py).
    # Only set when the person hasn't chosen a model for this repo already.
    if "model" not in data:
        data["model"] = _planner_model()
        added.append(f"model {data['model']}")
    if not added:
        print(f"Already connected: {path}")
        return 0
    _write_settings(path, data)
    print(f"Connected ({', '.join(added)}). Claude Code sessions started in {path.parent.parent} "
          "now go through the gate and are told the contract when they start.")
    print("Without an active contract they can only read. Restart sessions that are already open.")
    return 0


def disconnect(repo: str) -> int:
    path = _settings_path(repo)
    data = _read_settings(path) if path else None
    if data is None:
        return 1
    hooks = data.get("hooks", {})
    removed = False
    for event in HOOKS:
        entries = hooks.get(event, [])
        kept = [e for e in entries if not _is_our_hook(event, e)]
        if len(kept) == len(entries):
            continue
        removed = True
        if kept:
            hooks[event] = kept
        else:
            del hooks[event]
    if data.get("model") == _planner_model():
        del data["model"]
        removed = True
    permissions = data.get("permissions", {})
    for folder in _state_folders():
        if folder in permissions.get("additionalDirectories", []):
            permissions["additionalDirectories"].remove(folder)
            removed = True
    if "additionalDirectories" in permissions and not permissions["additionalDirectories"]:
        del permissions["additionalDirectories"]
    if "permissions" in data and not permissions:
        del data["permissions"]
    if not removed:
        print("The gate was not connected there.")
        return 0
    if "hooks" in data and not data["hooks"]:
        del data["hooks"]
    _write_settings(path, data)
    print(f"Disconnected: {path}")
    return 0


def check() -> int:
    """Run the active contract's postconditions in its root, record them, and print the closing report."""
    now = datetime.now(timezone.utc)
    contract, why = load_active_contract(now)
    if contract is None:
        print(f"Nothing to check: {why}.", file=sys.stderr)
        return 1
    problems = binding_problems(contract)
    if problems:
        print("Not checking: passing postconditions would not mean the spec is done.\n"
              + "\n".join(f"- {p}" for p in problems), file=sys.stderr)
        return 1
    print(f"Checking {contract.id} v{contract.version}: {contract.purpose}\n")
    results = run_postconditions(contract, now)
    for result in results:
        print(f"{'PASS' if result.passed else 'FAIL'}  {result.id}: {result.command} (exit {result.exit_code})")
        if not result.passed:
            print("      " + result.output_tail.strip().replace("\n", "\n      ")[-800:])
    print()
    evidence(contract.id)
    all_passed = all(r.passed for r in results)
    print("\nAll postconditions pass. Review the diff, then deactivate." if all_passed
          else "\nSome postconditions fail: the work is not done.")
    return 0 if all_passed else 1


# Agents a night sprint can drive. Each lives in adapters/; the core only knows this name.
AGENTS = {"claude-code": ("adapters.claude_code.agent", "ClaudeCodeAgent")}


def night(plan_path: str, agent_name: str = "claude-code") -> int:
    """Work through a plan unattended, one fresh agent per task, and leave a report for the morning."""
    from .night import NightError, NightRun, load_plan

    if agent_name not in AGENTS:
        print(f"Unknown agent '{agent_name}'. Known: {', '.join(AGENTS)}.", file=sys.stderr)
        return 2
    clock = lambda: datetime.now(timezone.utc)  # noqa: E731
    contract, why = load_active_contract(clock())
    if contract is None:
        print(f"Not starting: {why}.", file=sys.stderr)
        return 1
    sys.path.insert(0, str(HARNESS_CODE))  # so adapters/ imports even under python3 -I
    module_name, class_name = AGENTS[agent_name]
    agent = getattr(__import__(module_name, fromlist=[class_name]), class_name)()
    try:
        plan = load_plan(plan_path, contract.scope.root)
        NightRun(contract, plan, agent, clock).run()
    except NightError as exc:
        print(f"Night sprint: {exc}", file=sys.stderr)
        return 1
    return 0


REVIEW_CHOICES = {"m": "merge", "d": "delete", "s": "skip", "": "skip"}


def review(night: str | None = None, interactive: bool | None = None, ask: Callable[[str], str] = input) -> int:
    """Go through a night's branches with the person: merge, delete or skip each one. Never pushes."""
    from .review import Review, ReviewError, latest_night

    if interactive is None:
        interactive = sys.stdin.isatty()
    if not interactive:
        print("Reviewing a night needs a person at an interactive terminal. Refused.", file=sys.stderr)
        return 1
    folder = Path(night).expanduser() if night else latest_night()
    if folder is None:
        print("No night sprints to review.", file=sys.stderr)
        return 1
    active, _ = load_active_contract(datetime.now(timezone.utc))
    try:
        state = json.loads((folder / "state.json").read_text(encoding="utf-8"))
        fallback = active.scope.root if active and active.id == state.get("contract") else None
        session = Review(folder, fallback)
    except (OSError, json.JSONDecodeError, ReviewError) as exc:
        print(f"Can't review {folder}: {exc}", file=sys.stderr)
        return 1
    problems = session.preflight()
    if problems:
        print("Not starting:\n" + "\n".join(f"- {p}" for p in problems), file=sys.stderr)
        return 1

    print(f"Night {folder.name}: base {state['base_branch']}. Full report: {folder / 'report.md'}")
    start, pushed = session.state["base_branch"], False
    try:
        start = _git_current(session.root) or start
        tasks = session.pending()
        if not tasks:
            print("Nothing left to review.")
        for number, (task_id, record) in enumerate(tasks, 1):
            print(f"\n[{number}/{len(tasks)}] " + session.describe(task_id, record))
            choice = None
            while choice is None:
                try:
                    answer = ask(f"[m]erge into {session.state['base_branch']}, [d]elete, [s]kip? ").strip().lower()
                except EOFError:
                    answer = "s"
                choice = REVIEW_CHOICES.get(answer)
            if choice == "merge":
                ok, detail = session.merge(task_id, record)
                print(("  Merged: " if ok else "  Not merged: ") + detail)
            elif choice == "delete":
                print("  " + session.delete(record).capitalize())
            else:
                print("  Skipped: it will come up again next time.")
        pushed = review_notes(session.root, session.state["base_branch"], ask)
    except ReviewError as exc:
        print(f"Review stopped: {exc}", file=sys.stderr)
        return 1
    finally:
        if _git_current(session.root) != start and subprocess.run(
                ["git", "switch", start], cwd=session.root, capture_output=True).returncode != 0:
            print(f"Note: couldn't switch back to {start}.", file=sys.stderr)
    print("\nOnly the notes branch was pushed." if pushed else "\nNothing was pushed.")
    return 0


def review_notes(root: str, base: str, ask: Callable[[str], str], open_pr=None) -> bool:
    """Offer to open a pull request with the notes in the repo's inbox. Returns whether anything was pushed."""
    from .review import ReviewError, gh_open_pr, open_notes_pr

    pending = inbox(root)
    if not pending:
        return False
    print(f"\n{len(pending)} memory notes the agents left, not reviewed yet:")
    for note in pending:
        print(f"\n{note.path.name}\n" + "\n".join("  | " + line for line in note.text.splitlines()))
    try:
        answer = ask(f"\nOpen a pull request against {base} with them (it pushes a branch)? [y/N] ").strip().lower()
    except EOFError:
        answer = ""
    if answer != "y":
        print("  Left in the inbox: agents keep seeing them as unreviewed hints.")
        return False
    day = datetime.now().astimezone().date().isoformat()
    try:
        url = open_notes_pr(root, base, pending, day, open_pr or gh_open_pr)
    except ReviewError as exc:
        print(f"  No PR: {exc}", file=sys.stderr)
        return False
    print(f"  Opened: {url}\n  Merge it to keep the notes; agents read {NOTES_FOLDER}/ as reviewed.")
    return True


def _git_current(root: str) -> str:
    done = subprocess.run(["git", "branch", "--show-current"], cwd=root, capture_output=True, text=True)
    return done.stdout.strip()


def main(argv: list[str]) -> int:
    commands = {"spec": (spec, 1, 1), "draft": (draft, 1, 2), "validate": (validate, 1, 1), "activate": (activate, 1, 1), "deactivate": (deactivate, 0, 0),
                "status": (status, 0, 0), "drafts": (drafts, 0, 0), "evidence": (evidence, 0, 1),
                "connect": (connect, 1, 1), "disconnect": (disconnect, 1, 1), "check": (check, 0, 0),
                "night": (night, 1, 2), "review": (review, 0, 1)}
    if not argv or argv[0] not in commands or not commands[argv[0]][1] <= len(argv) - 1 <= commands[argv[0]][2]:
        print(__doc__, file=sys.stderr)
        return 2
    function = commands[argv[0]][0]
    return function(*argv[1:])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
