"""Night sprints: a loop above the agents that works through a plan while nobody watches.

By day a person opens the agent, asks for the task and closes with `check`.
At night this loop does it for them:

    preflight  active night contract, clean repo, agent ready, postconditions pass on the base
    per task   new branch from the base -> fresh agent run -> postconditions -> back to the base
    stop when  the contract is about to expire, the budget is spent, or too many tasks fail in a row
    report     report.md for the morning

Every task starts a new agent with no memory of the previous one; what the loop
knows lives in state.json, so a crashed night can be started again and it carries on.
The core doesn't know which agent runs the task: it gets an object with run().
"""

from __future__ import annotations

import json
import re
import subprocess
from fnmatch import fnmatch
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Protocol

from . import evidence
from .brief import GATE_INTRO, rules
from .checks import run_postconditions
from .memory import brief_lines
from .contract import Contract
from .spec import SpecError, binding_problems, load_spec
from .state import state_dir

# Don't start a task with less time than this left on the contract.
MIN_TASK_WINDOW = timedelta(minutes=20)
DEFAULT_TASK_TIMEOUT_MINUTES = 60
DEFAULT_MAX_CONSECUTIVE_FAILURES = 2
PLAN_FIELDS = {"tasks", "max_consecutive_failures"}
TASK_FIELDS = {"id", "spec", "notes", "timeout_minutes"}


@dataclass(frozen=True)
class AgentRun:
    exit_code: int
    summary: str  # the agent's own final words, for the morning report
    costs: dict[str, float] = field(default_factory=dict)  # USD per model, when the agent reports it


class Agent(Protocol):
    name: str

    def preflight(self, contract: Contract) -> list[str]:
        """Problems that would make an unattended run unsafe or useless. Empty means ready."""
        ...

    def guidance(self, contract: Contract) -> list[str]:
        """Extra prompt lines only this agent understands (e.g. how to delegate to a cheaper model)."""
        ...

    def run(self, prompt: str, contract: Contract, timeout_seconds: int, log_path: Path) -> AgentRun:
        ...


@dataclass(frozen=True)
class Task:
    id: str
    spec: str
    notes: str = ""
    timeout_minutes: int = DEFAULT_TASK_TIMEOUT_MINUTES


@dataclass(frozen=True)
class Plan:
    tasks: list[Task]
    max_consecutive_failures: int = DEFAULT_MAX_CONSECUTIVE_FAILURES


class NightError(Exception):
    pass


def load_plan(path: str | Path, root: str) -> Plan:
    """Read and check a plan. Like contracts: unknown fields are errors, and all errors come at once."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise NightError(f"can't read the plan: {exc}") from exc
    errors: list[str] = []
    if not isinstance(data, dict):
        raise NightError("the plan must be a JSON object")
    errors += [f"unknown field '{k}'" for k in data if k not in PLAN_FIELDS]
    tasks: list[Task] = []
    raw_tasks = data.get("tasks")
    if not isinstance(raw_tasks, list) or not raw_tasks:
        errors.append("tasks: must be a non-empty list")
        raw_tasks = []
    seen: set[str] = set()
    for i, raw in enumerate(raw_tasks):
        where = f"tasks[{i}]"
        if not isinstance(raw, dict):
            errors.append(f"{where}: must be an object")
            continue
        errors += [f"{where}: unknown field '{k}'" for k in raw if k not in TASK_FIELDS]
        task_id, spec = raw.get("id"), raw.get("spec")
        if not isinstance(task_id, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,40}", task_id):
            errors.append(f"{where}.id: lowercase letters, digits and dashes (it becomes part of a branch name)")
        elif task_id in seen:
            errors.append(f"{where}.id: '{task_id}' is repeated")
        else:
            seen.add(task_id)
        if not isinstance(spec, str) or ".." in Path(spec).parts or Path(spec).is_absolute():
            errors.append(f"{where}.spec: a path inside the contract root")
        elif not (Path(root) / spec).is_file():
            errors.append(f"{where}.spec: '{spec}' does not exist in {root}")
        timeout = raw.get("timeout_minutes", DEFAULT_TASK_TIMEOUT_MINUTES)
        if not isinstance(timeout, int) or isinstance(timeout, bool) or not 1 <= timeout <= 240:
            errors.append(f"{where}.timeout_minutes: a whole number from 1 to 240")
        if not errors:
            tasks.append(Task(task_id, spec, str(raw.get("notes", "")), timeout))
    failures = data.get("max_consecutive_failures", DEFAULT_MAX_CONSECUTIVE_FAILURES)
    if not isinstance(failures, int) or isinstance(failures, bool) or failures < 1:
        errors.append("max_consecutive_failures: a whole number, at least 1")
    if errors:
        raise NightError("the plan is not valid:\n" + "\n".join(f"- {e}" for e in errors))
    return Plan(tasks, failures)


def build_prompt(task: Task, contract: Contract, guidance: list[str] | tuple[str, ...] = (), branch: str = "") -> str:
    lines = [
        f"You are working unattended overnight under contract {contract.id}. Nobody will answer questions until morning.",
        f"Your task: implement the spec at {task.spec}. Read it first; it is the source of truth.",
    ]
    if task.notes:
        lines.append(f"Notes from the person who planned tonight: {task.notes}")
    lines += [
        GATE_INTRO,
        *rules(contract),
        f"You are already on a branch made for this task ({branch}). Do not switch or create branches.",
        *brief_lines(contract.scope.root),
        *guidance,
        "Before your summary, if you learned something the next agent would need, leave it as a new memory note.",
        "When you finish, run the project's checks, commit your work on this branch"
        + (f", push it with 'git push -u origin {branch}'" if "git-remote" in contract.authority.effects else "")
        + ", and end with a short summary: what you did, what is left, and anything the person should review "
        "in the morning.",
    ]
    return "\n".join(lines)


def night_dir(contract: Contract, started: datetime) -> Path:
    return state_dir() / "nights" / f"{contract.id}-v{contract.version}-{started.date().isoformat()}"


def _git(root: str, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
    if done.returncode != 0:
        raise NightError(f"git {' '.join(args)} failed: {done.stderr.strip()}")
    return done.stdout.strip()


class NightRun:
    def __init__(self, contract: Contract, plan: Plan, agent: Agent, clock: Callable[[], datetime],
                 say: Callable[[str], None] = print):
        self.contract, self.plan, self.agent, self.clock, self.say = contract, plan, agent, clock, say
        self.root = contract.scope.root
        self.dir = night_dir(contract, clock())
        self.state_path = self.dir / "state.json"
        self.state: dict = {}

    # --- state -------------------------------------------------------------

    def _save(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        temporary = self.state_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.state, indent=2) + "\n", encoding="utf-8")
        temporary.replace(self.state_path)

    def _load_or_start(self, base_branch: str, base_commit: str) -> None:
        if self.state_path.exists():
            self.state = json.loads(self.state_path.read_text(encoding="utf-8"))
            for record in self.state["tasks"].values():
                if record["status"] == "running":  # the previous run died in the middle of it
                    record["status"] = "interrupted"
            self.say(f"Resuming the night in {self.dir}")
        else:
            self.state = {"contract": self.contract.id, "version": self.contract.version, "root": self.root,
                          "agent": self.agent.name, "base_branch": base_branch, "base_commit": base_commit,
                          "started": self.clock().isoformat(), "finished": None, "stopped_because": None,
                          "tasks": {}}
        for task in self.plan.tasks:
            self.state["tasks"].setdefault(task.id, {"status": "pending"})
        self._save()

    # --- preflight ---------------------------------------------------------

    def preflight(self) -> list[str]:
        contract, now = self.contract, self.clock()
        problems = []
        if contract.mode != "night":
            problems.append(f"{contract.id} is a {contract.mode} contract; night sprints need mode 'night'.")
        if now < contract.limits.starts_at:
            problems.append(f"{contract.id} only starts at {contract.limits.starts_at.isoformat()}.")
        if contract.limits.expires_at - now < MIN_TASK_WINDOW:
            problems.append(f"{contract.id} expires at {contract.limits.expires_at.isoformat()}: not enough time left.")
        try:
            if _git(self.root, "status", "--porcelain"):
                problems.append(f"{self.root} has uncommitted changes. Tonight's branches must start from a clean base.")
            if _git(self.root, "branch", "--show-current") == "":
                problems.append(f"{self.root} is not on a branch (detached HEAD).")
        except NightError as exc:
            problems.append(str(exc))
        problems += binding_problems(contract)
        for task in self.plan.tasks:
            try:
                load_spec(Path(self.root) / task.spec)
            except SpecError as exc:
                problems += [f"task {task.id}, spec {task.spec}: {e}" for e in exc.errors]
            hit = next((p for p in contract.scope.write if fnmatch(task.spec, p)), None)
            if hit:
                problems.append(f"task {task.id}: its spec {task.spec} matches the writable pattern '{hit}', so the "
                                "agent could rewrite it. Narrow scope.write.")
        problems += self.agent.preflight(contract)
        return problems

    # --- the loop ----------------------------------------------------------

    def _why_stop(self, consecutive_failures: int) -> str | None:
        left = self.contract.limits.expires_at - self.clock()
        if left < MIN_TASK_WINDOW:
            return f"the contract expires at {self.contract.limits.expires_at.isoformat()}"
        used = evidence.effects_used(self.contract.id, self.contract.version)
        if used >= self.contract.limits.max_effects:
            return f"the budget is spent ({used}/{self.contract.limits.max_effects} effects)"
        if consecutive_failures >= self.plan.max_consecutive_failures:
            return f"{consecutive_failures} tasks failed in a row"
        return None

    def run(self) -> Path:
        problems = self.preflight()
        if problems:
            raise NightError("not starting:\n" + "\n".join(f"- {p}" for p in problems))
        base_branch = _git(self.root, "branch", "--show-current")
        base_commit = _git(self.root, "rev-parse", "HEAD")
        self._load_or_start(base_branch, base_commit)

        if "baseline" not in self.state:
            self.say("Baseline: running the postconditions on the base before any agent touches it...")
            baseline = run_postconditions(self.contract, self.clock())
            self.state["baseline"] = {r.id: r.passed for r in baseline}
            self._save()
            if not all(r.passed for r in baseline):
                self.state["stopped_because"] = "the postconditions already fail on the base branch"
                return self._finish()

        consecutive_failures = 0
        for task in self.plan.tasks:
            record = self.state["tasks"][task.id]
            if record["status"] != "pending":
                continue
            reason = self._why_stop(consecutive_failures)
            if reason:
                self.state["stopped_because"] = reason
                break
            self._run_task(task, record)
            consecutive_failures = 0 if record["status"] == "passed" else consecutive_failures + 1
        return self._finish()

    def _run_task(self, task: Task, record: dict) -> None:
        base = self.state["base_branch"]
        branch = f"agent/night-{self.state['started'][:10]}-{task.id}"
        self.say(f"[{task.id}] branch {branch}")
        record.update(status="running", branch=branch, started=self.clock().isoformat())
        self._save()
        try:
            _git(self.root, "switch", "-c", branch, self.state["base_commit"])
        except NightError as exc:
            record.update(status="error", error=str(exc), finished=self.clock().isoformat())
            self._save()
            return
        try:
            left = self.contract.limits.expires_at - self.clock() - timedelta(minutes=5)
            timeout = int(min(timedelta(minutes=task.timeout_minutes), left).total_seconds())
            self.say(f"[{task.id}] agent running (up to {timeout // 60} min)...")
            prompt = build_prompt(task, self.contract, self.agent.guidance(self.contract), branch)
            outcome = self.agent.run(prompt, self.contract, timeout,
                                     self.dir / f"{task.id}.log")
            record.update(agent_exit=outcome.exit_code, summary=outcome.summary[-3000:], costs=outcome.costs)

            if _git(self.root, "status", "--porcelain"):
                # Work the agent left without committing: keep it, but out of the branch.
                message = f"night {self.contract.id} {task.id}: left uncommitted by the agent"
                _git(self.root, "stash", "push", "--include-untracked", "-m", message)
                record["stashed"] = message

            record["commits"] = int(_git(self.root, "rev-list", "--count", f"{self.state['base_commit']}..HEAD"))
            self.say(f"[{task.id}] checking the postconditions...")
            results = run_postconditions(self.contract, self.clock())
            record["postconditions"] = {r.id: r.passed for r in results}
            if record["commits"] == 0:
                record["status"] = "no-changes"
            elif all(r.passed for r in results):
                record["status"] = "passed"
            else:
                record["status"] = "failed"
        except NightError as exc:
            record.update(status="error", error=str(exc))
        finally:
            record["finished"] = self.clock().isoformat()
            self._save()
            _git(self.root, "switch", base)
        self.say(f"[{task.id}] {record['status']}")

    # --- the morning -------------------------------------------------------

    def _finish(self) -> Path:
        self.state["finished"] = self.clock().isoformat()
        self._save()
        report = self.dir / "report.md"
        report.write_text(morning_report(self.state, self.contract), encoding="utf-8")
        self.say(f"Report: {report}")
        return report


def denials_between(contract_id: str, start: str, end: str) -> list[dict]:
    records = evidence.decisions(evidence.read_records(evidence.log_path(contract_id)))
    return [r for r in records if not r["allowed"] and start <= r["time"] <= end]


def _total_costs(records) -> dict[str, float]:
    total: dict[str, float] = {}
    for record in records:
        for model, usd in (record.get("costs") or {}).items():
            total[model] = total.get(model, 0.0) + usd
    return total


def format_costs(costs: dict[str, float]) -> str:
    """'$0.41 (claude-opus-5-5 $0.30, claude-sonnet-5-5 $0.11)': enough to judge whether delegating paid off."""
    if not costs:
        return "not reported by the agent"
    parts = ", ".join(f"{model} ${usd:.2f}" for model, usd in sorted(costs.items(), key=lambda kv: -kv[1]))
    return f"${sum(costs.values()):.2f} ({parts})"


def morning_report(state: dict, contract: Contract) -> str:
    tasks = state["tasks"]
    counts: dict[str, int] = {}
    for record in tasks.values():
        counts[record["status"]] = counts.get(record["status"], 0) + 1
    lines = [
        f"# Night report: {contract.id} v{contract.version}",
        "",
        f"{contract.purpose}",
        "",
        f"- Started {state['started']}, finished {state['finished']}, agent: {state['agent']}.",
        f"- Base: `{state['base_branch']}` at `{state['base_commit'][:8]}`.",
        "- Tasks: " + ", ".join(f"{n} {status}" for status, n in sorted(counts.items())) + ".",
        f"- Budget used: {evidence.effects_used(contract.id, contract.version)}/{contract.limits.max_effects} effects.",
        f"- Cost: {format_costs(_total_costs(tasks.values()))}.",
    ]
    if state.get("stopped_because"):
        lines.append(f"- **Stopped early:** {state['stopped_because']}.")
    path = evidence.log_path(contract.id)
    chain = "intact" if path.exists() and not evidence.verify(path) else "BROKEN or missing, check it"
    lines += [f"- Evidence chain: {chain}.", "", "Nothing was merged. Review each branch and merge the ones you want "
              "(branches the agents pushed are also on the remote).", ""]

    for task_id, record in tasks.items():
        lines += [f"## {task_id}: {record['status']}", ""]
        if "branch" in record:
            lines.append(f"- Branch: `{record['branch']}` ({record.get('commits', 0)} commits)")
        if record.get("costs"):
            lines.append(f"- Cost: {format_costs(record['costs'])}")
        if record.get("postconditions"):
            checks = ", ".join(f"{k} {'PASS' if v else 'FAIL'}" for k, v in record["postconditions"].items())
            lines.append(f"- Postconditions: {checks}")
        if record.get("stashed"):
            lines.append(f"- Uncommitted work was stashed: `git stash list` shows \"{record['stashed']}\"")
        if record.get("error"):
            lines.append(f"- Error: {record['error']}")
        if record.get("started") and record.get("finished"):
            denials = denials_between(contract.id, record["started"], record["finished"])
            if denials:
                lines.append(f"- The gate denied {len(denials)} actions:")
                lines += [f"  - {d['tool']} `{d['target'][:100]}`: {d['reason'][:160]}" for d in denials[:10]]
        if record.get("summary"):
            lines += ["", "Agent's summary:", "", *("> " + line for line in record["summary"].strip().splitlines())]
        lines.append("")
    return "\n".join(lines)
