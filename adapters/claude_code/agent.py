"""Claude Code as a night-sprint agent: `claude -p`, headless, one fresh session per task.

Two locks, so a single failure doesn't leave the agent free:
1. The gate, as a PreToolUse hook in the repo's .claude/settings.local.json (`harness connect`).
2. Claude Code's own permissions: `--permission-mode dontAsk` denies anything that isn't in
   `--allowedTools`, and that list is built from the contract. If the hook ever failed to load,
   the agent still couldn't run a command outside the contract.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from harness.contract import Contract
from harness.memory import memory_dir

from adapters.claude_code.delegation import IMPLEMENTER_DEFINITION, PLANNER_MODEL, night_guidance
from harness.night import AgentRun

HOOK_COMMAND = f"python3 -I {Path(__file__).resolve().parent / 'hook.py'}"
READ_TOOLS = ["Read", "Glob", "Grep", "Agent"]  # Agent: the implementer's calls go through the gate too
WRITE_TOOLS = ["Edit", "Write", "MultiEdit"]


def allowed_tools(contract: Contract) -> list[str]:
    """Claude Code permission rules matching what the contract grants. Never more."""
    tools = list(READ_TOOLS)
    if "write" in contract.authority.effects:
        tools += WRITE_TOOLS
    if "run" in contract.authority.effects:
        tools += [f"Bash({command}:*)" for command in contract.authority.commands]
    return tools


def costs_by_model(output: dict) -> dict[str, float]:
    """USD per model from `claude -p --output-format json` (its modelUsage), so the report shows who spent what."""
    usage = output.get("modelUsage")
    if not isinstance(usage, dict):
        return {}
    return {model: float(u.get("costUSD", 0.0)) for model, u in usage.items() if isinstance(u, dict)}


def gate_connected(root: str) -> bool:
    settings = Path(root) / ".claude" / "settings.local.json"
    try:
        data = json.loads(settings.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    entries = data.get("hooks", {}).get("PreToolUse", [])
    return any(h.get("command") == HOOK_COMMAND for e in entries for h in e.get("hooks", []))


class ClaudeCodeAgent:
    name = "claude-code"

    def __init__(self, executable: str = "claude"):
        self.executable = executable

    def preflight(self, contract: Contract) -> list[str]:
        problems = []
        if shutil.which(self.executable) is None:
            problems.append(f"'{self.executable}' is not on the PATH.")
        if not gate_connected(contract.scope.root):
            problems.append(f"The gate is not connected to {contract.scope.root}: run "
                            f"'python3 -m harness connect {contract.scope.root}' first.")
        return problems

    def command(self, contract: Contract) -> list[str]:
        # The prompt goes on stdin: --allowedTools takes a list and would swallow it.
        # --add-dir lets the agent reach its repo's memory folder; the gate still decides each write there.
        notes = memory_dir(contract.scope.root)
        notes.mkdir(parents=True, exist_ok=True)
        return [self.executable, "-p", "--output-format", "json", "--permission-mode", "dontAsk",
                "--model", PLANNER_MODEL, "--agents", json.dumps(IMPLEMENTER_DEFINITION),
                "--add-dir", str(notes), "--allowedTools", *allowed_tools(contract)]

    def guidance(self, contract: Contract) -> list[str]:
        return night_guidance()

    def run(self, prompt: str, contract: Contract, timeout_seconds: int, log_path: Path) -> AgentRun:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            done = subprocess.run(self.command(contract), input=prompt, cwd=contract.scope.root,
                                  capture_output=True, text=True, timeout=timeout_seconds)
        except subprocess.TimeoutExpired as exc:
            log_path.write_text(str(exc.stdout or "") + str(exc.stderr or ""), encoding="utf-8")
            return AgentRun(-1, f"Stopped by the harness after {timeout_seconds // 60} minutes.")
        log_path.write_text(done.stdout + "\n--- stderr ---\n" + done.stderr, encoding="utf-8")
        try:
            output = json.loads(done.stdout)
        except json.JSONDecodeError:
            return AgentRun(done.returncode, (done.stdout or done.stderr)[-2000:])
        return AgentRun(done.returncode, output.get("result") or "", costs_by_model(output))
