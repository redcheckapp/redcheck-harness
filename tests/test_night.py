"""The night loop, driven by fake agents in a throwaway git repo."""

import json
import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from adapters.claude_code.agent import ClaudeCodeAgent, allowed_tools
from harness import evidence
from harness.contract import parse_contract
from harness.night import AgentRun, NightError, NightRun, load_plan
from harness.spec import sha256
from tests.specs import write_spec

REPO = Path(__file__).resolve().parents[1]
NIGHT_CRITERIA = (("nothing-broken", "test ! -e broken.txt"),)


def git(root, *args):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout.strip()


class FakeAgent:
    """Does what each task id says: 'good' commits a file, 'bad' commits a breaking file,
    'lazy' does nothing, 'messy' leaves uncommitted work, 'denied' gets stopped by the gate."""

    name = "fake"

    def __init__(self, problems=()):
        self.problems = list(problems)
        self.prompts = []

    def preflight(self, contract):
        return self.problems

    def guidance(self, contract):
        return ["Fake guidance line."]

    def run(self, prompt, contract, timeout_seconds, log_path):
        self.prompts.append(prompt)
        root = Path(contract.scope.root)
        task = next(t for t in ("good", "bad", "lazy", "messy", "denied", "second") if f"specs/{t}.md" in prompt)
        if task in ("good", "second", "bad"):
            name = "broken.txt" if task == "bad" else f"{task}.txt"
            (root / name).write_text(task, encoding="utf-8")
            git(root, "add", name)
            git(root, "commit", "-q", "-m", f"work for {task}")
        elif task == "messy":
            (root / "half-done.txt").write_text("wip", encoding="utf-8")
        elif task == "denied":
            evidence.record_decision(datetime.now(timezone.utc), contract.id, contract.version,
                                     "Bash", "run", "curl example.com", False, "not one of the commands")
        return AgentRun(0, f"I worked on {task}.")


class NightTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name).resolve()
        self.root = base / "project"
        (self.root / "specs").mkdir(parents=True)
        for name in ("good", "bad", "lazy", "messy", "denied", "second"):
            write_spec(self.root, f"specs/{name}.md", NIGHT_CRITERIA)
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "config", "user.email", "test@example.com")
        git(self.root, "config", "user.name", "Test")
        git(self.root, "add", ".")
        git(self.root, "commit", "-q", "-m", "start")
        self.home = base / "state"
        self.home.mkdir()
        self._old_home = os.environ.get("REDCHECK_HARNESS_HOME")
        os.environ["REDCHECK_HARNESS_HOME"] = str(self.home)
        self.plan_path = base / "plan.json"
        self.lines = []

    def tearDown(self):
        if self._old_home is None:
            os.environ.pop("REDCHECK_HARNESS_HOME", None)
        else:
            os.environ["REDCHECK_HARNESS_HOME"] = self._old_home
        self.tmp.cleanup()

    def contract(self):
        now = datetime.now(timezone.utc)
        data = json.loads((REPO / "examples" / "contract-night.json").read_text(encoding="utf-8"))
        data["scope"]["root"] = str(self.root)
        data["limits"]["starts_at"] = (now - timedelta(hours=1)).isoformat()
        data["limits"]["expires_at"] = (now + timedelta(hours=6)).isoformat()
        data["spec"] = "specs/good.md"
        data["spec_sha256"] = sha256(self.root / "specs" / "good.md")
        data["postconditions"] = [{"id": "nothing-broken", "command": "test ! -e broken.txt", "expect": "exit 0"}]
        return parse_contract(data, now)

    def night(self, task_ids, agent=None, **plan):
        plan["tasks"] = [{"id": t, "spec": f"specs/{t}.md"} for t in task_ids]
        self.plan_path.write_text(json.dumps(plan), encoding="utf-8")
        self.agent = agent or FakeAgent()
        run = NightRun(self.contract(), load_plan(self.plan_path, str(self.root)), self.agent,
                       lambda: datetime.now(timezone.utc), say=self.lines.append)
        return run

    def tasks(self, run):
        return json.loads(run.state_path.read_text(encoding="utf-8"))["tasks"]


class NightLoopTest(NightTestCase):
    def test_each_task_gets_its_own_branch_and_verdict(self):
        run = self.night(["good", "lazy", "bad"], max_consecutive_failures=3)
        report = run.run().read_text(encoding="utf-8")
        tasks = self.tasks(run)
        self.assertEqual([tasks[t]["status"] for t in ("good", "lazy", "bad")], ["passed", "no-changes", "failed"])
        self.assertEqual(git(self.root, "branch", "--show-current"), "main")
        self.assertFalse((self.root / "good.txt").exists(), "main must stay untouched")
        self.assertIn("good.txt", git(self.root, "ls-tree", "--name-only", tasks["good"]["branch"]))
        self.assertIn("## bad: failed", report)
        self.assertIn("nothing-broken FAIL", report)
        self.assertIn("> I worked on good.", report)

    def test_tasks_start_from_the_base_not_from_each_other(self):
        run = self.night(["good", "second"])
        run.run()
        second = self.tasks(run)["second"]["branch"]
        self.assertNotIn("good.txt", git(self.root, "ls-tree", "--name-only", second))

    def test_the_prompt_says_nobody_is_watching(self):
        run = self.night(["good"])
        run.run()
        self.assertIn("Nobody will answer questions", self.agent.prompts[0])
        self.assertIn("specs/good.md", self.agent.prompts[0])
        self.assertIn("npm run lint, npm run test", self.agent.prompts[0])
        self.assertIn("You may write only: src/utils/*", self.agent.prompts[0])

    def test_too_many_failures_in_a_row_stop_the_night(self):
        run = self.night(["bad", "lazy", "good"], max_consecutive_failures=2)
        report = run.run().read_text(encoding="utf-8")
        self.assertEqual(self.tasks(run)["good"]["status"], "pending")
        self.assertIn("2 tasks failed in a row", report)

    def test_uncommitted_work_is_stashed_not_lost(self):
        run = self.night(["messy"])
        run.run()
        self.assertIn("left uncommitted", self.tasks(run)["messy"]["stashed"])
        self.assertIn("messy", git(self.root, "stash", "list"))
        self.assertEqual(git(self.root, "status", "--porcelain"), "")

    def test_gate_denials_reach_the_report(self):
        run = self.night(["denied"])
        report = run.run().read_text(encoding="utf-8")
        self.assertIn("The gate denied 1 actions", report)
        self.assertIn("curl example.com", report)

    def test_a_broken_base_stops_before_any_agent_runs(self):
        (self.root / "broken.txt").write_text("x", encoding="utf-8")
        git(self.root, "add", ".")
        git(self.root, "commit", "-q", "-m", "already broken")
        run = self.night(["good"])
        report = run.run().read_text(encoding="utf-8")
        self.assertEqual(self.agent.prompts, [])
        self.assertIn("already fail on the base branch", report)

    def test_resuming_skips_done_work_and_marks_the_crashed_task(self):
        run = self.night(["good", "second"])
        run.run()
        state = json.loads(run.state_path.read_text(encoding="utf-8"))
        state["tasks"]["second"] = {"status": "running"}
        run.state_path.write_text(json.dumps(state), encoding="utf-8")
        again = self.night(["good", "second"])
        again.run()
        self.assertEqual(len(self.agent.prompts), 0)
        self.assertEqual(self.tasks(again)["second"]["status"], "interrupted")


class PreflightTest(NightTestCase):
    def test_dirty_repo(self):
        (self.root / "stray.txt").write_text("x", encoding="utf-8")
        with self.assertRaises(NightError) as ctx:
            self.night(["good"]).run()
        self.assertIn("uncommitted changes", str(ctx.exception))

    def test_agent_not_ready(self):
        with self.assertRaises(NightError) as ctx:
            self.night(["good"], agent=FakeAgent(problems=["claude is not installed"])).run()
        self.assertIn("claude is not installed", str(ctx.exception))

    def test_day_contract(self):
        run = self.night(["good"])
        run.contract = parse_contract({**json.loads((REPO / "examples" / "contract-day.json").read_text()),
                                       "limits": {"starts_at": "2020-01-01T00:00:00+00:00",
                                                  "expires_at": "2099-01-01T00:00:00+00:00", "max_effects": 9}},
                                      datetime.now(timezone.utc))
        self.assertTrue(any("night sprints need mode 'night'" in p for p in run.preflight()))


class PlanTest(NightTestCase):
    def errors(self, plan):
        self.plan_path.write_text(json.dumps(plan), encoding="utf-8")
        with self.assertRaises(NightError) as ctx:
            load_plan(self.plan_path, str(self.root))
        return str(ctx.exception)

    def test_bad_plans_list_every_problem(self):
        message = self.errors({"tasks": [{"id": "Bad Id", "spec": "specs/missing.md"},
                                          {"id": "ok", "spec": "../outside.md", "colour": "red"}],
                               "retries": 3})
        for expected in ("unknown field 'retries'", "lowercase letters", "does not exist",
                         "inside the contract root", "unknown field 'colour'"):
            self.assertIn(expected, message)

    def test_repeated_ids(self):
        self.assertIn("is repeated", self.errors({"tasks": [{"id": "a", "spec": "specs/good.md"},
                                                            {"id": "a", "spec": "specs/bad.md"}]}))


class ClaudeCodeAgentTest(NightTestCase):
    def test_permissions_come_from_the_contract(self):
        tools = allowed_tools(self.contract())
        self.assertIn("Edit", tools)
        self.assertIn("Bash(npm run lint:*)", tools)
        self.assertNotIn("WebFetch", tools)
        self.assertFalse(any(t.startswith("Bash(git push") for t in tools))

    def test_unattended_mode_never_asks(self):
        command = ClaudeCodeAgent().command(self.contract())
        self.assertEqual(command[command.index("--permission-mode") + 1], "dontAsk")

    def test_preflight_requires_the_gate(self):
        problems = ClaudeCodeAgent(executable="no-such-claude-xyz").preflight(self.contract())
        self.assertTrue(any("not on the PATH" in p for p in problems))
        self.assertTrue(any("gate is not connected" in p for p in problems))


if __name__ == "__main__":
    unittest.main()
