"""The tools that close the loop of a day sprint (connect, check)."""

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from harness import __main__ as cli
from harness import evidence
from harness.state import active_contract_path
from tests.specs import bind

REPO = Path(__file__).resolve().parents[1]


def quietly(function, *args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = function(*args)
    return code, out.getvalue()


class SprintTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name).resolve()
        self.project = base / "project"
        self.project.mkdir()
        self.home = base / "state"
        self.home.mkdir()
        self._old_home = os.environ.get("REDCHECK_HARNESS_HOME")
        os.environ["REDCHECK_HARNESS_HOME"] = str(self.home)

    def tearDown(self):
        if self._old_home is None:
            os.environ.pop("REDCHECK_HARNESS_HOME", None)
        else:
            os.environ["REDCHECK_HARNESS_HOME"] = self._old_home
        self.tmp.cleanup()


class ConnectTest(SprintTestCase):
    def settings(self):
        return json.loads((self.project / ".claude" / "settings.local.json").read_text(encoding="utf-8"))

    def test_connect_adds_the_hook(self):
        code, _ = quietly(cli.connect, str(self.project))
        self.assertEqual(code, 0)
        hooks = self.settings()["hooks"]
        self.assertEqual(hooks["PreToolUse"][0]["hooks"][0]["command"], cli.HOOK_COMMAND)
        self.assertEqual(hooks["SessionStart"][0]["hooks"][0]["command"], cli.BRIEF_COMMAND)

    def test_connect_completes_a_repo_connected_before_the_brief_existed(self):
        (self.project / ".claude").mkdir()
        (self.project / ".claude" / "settings.local.json").write_text(json.dumps({"hooks": {"PreToolUse": [
            {"matcher": "*", "hooks": [{"type": "command", "command": cli.HOOK_COMMAND}]}]}}), encoding="utf-8")
        code, out = quietly(cli.connect, str(self.project))
        self.assertEqual(code, 0)
        self.assertIn("SessionStart", out)
        hooks = self.settings()["hooks"]
        self.assertEqual(len(hooks["PreToolUse"]), 1)
        self.assertEqual(len(hooks["SessionStart"]), 1)

    def test_connect_keeps_existing_settings_and_is_idempotent(self):
        (self.project / ".claude").mkdir()
        (self.project / ".claude" / "settings.local.json").write_text(
            json.dumps({"permissions": {"allow": ["Bash(npm run test)"]}}), encoding="utf-8")
        quietly(cli.connect, str(self.project))
        quietly(cli.connect, str(self.project))
        settings = self.settings()
        self.assertEqual(settings["permissions"]["allow"], ["Bash(npm run test)"])
        self.assertEqual(len(settings["hooks"]["PreToolUse"]), 1)
        self.assertEqual(len(settings["hooks"]["SessionStart"]), 1)

    def test_disconnect_removes_only_our_hook(self):
        quietly(cli.connect, str(self.project))
        quietly(cli.disconnect, str(self.project))
        self.assertNotIn("hooks", self.settings())

    def test_broken_settings_are_not_overwritten(self):
        (self.project / ".claude").mkdir()
        path = self.project / ".claude" / "settings.local.json"
        path.write_text("{not json", encoding="utf-8")
        code, out = quietly(cli.connect, str(self.project))
        self.assertEqual(code, 1)
        self.assertIn("not valid JSON", out)
        self.assertEqual(path.read_text(encoding="utf-8"), "{not json")


class CheckTest(SprintTestCase):
    def activate(self, postconditions):
        data = json.loads((REPO / "examples" / "contract-day.json").read_text(encoding="utf-8"))
        data["scope"]["root"] = str(self.project)
        data["limits"]["starts_at"] = "2020-01-01T00:00:00+00:00"
        data["postconditions"] = postconditions
        bind(data, self.project)
        active_contract_path().write_text(json.dumps(data), encoding="utf-8")

    def test_all_pass(self):
        self.activate([{"id": "ok", "command": "true", "expect": "exit 0"}])
        code, out = quietly(cli.check)
        self.assertEqual(code, 0)
        self.assertIn("PASS  ok: true", out)
        self.assertIn("All postconditions pass", out)

    def test_a_failure_means_not_done(self):
        self.activate([{"id": "ok", "command": "true", "expect": "exit 0"},
                       {"id": "broken", "command": "false", "expect": "exit 0"}])
        code, out = quietly(cli.check)
        self.assertEqual(code, 1)
        self.assertIn("FAIL  broken: false (exit 1)", out)
        self.assertIn("the work is not done", out)

    def test_missing_command_fails_cleanly(self):
        self.activate([{"id": "ghost", "command": "no-such-command-xyz", "expect": "exit 0"}])
        code, out = quietly(cli.check)
        self.assertEqual(code, 1)
        self.assertIn("exit 127", out)

    def test_results_go_to_the_evidence_without_spending_budget(self):
        self.activate([{"id": "ok", "command": "true", "expect": "exit 0"}])
        quietly(cli.check)
        path = evidence.log_path("C-0001")
        records = evidence.read_records(path)
        self.assertEqual(evidence.postconditions(records)[0]["passed"], True)
        self.assertEqual(evidence.effects_used("C-0001", 1), 0)
        self.assertEqual(evidence.verify(path), [])

    def test_runs_inside_the_contract_root(self):
        (self.project / "marker.txt").write_text("here", encoding="utf-8")
        self.activate([{"id": "where", "command": "cat marker.txt", "expect": "exit 0"}])
        code, _ = quietly(cli.check)
        self.assertEqual(code, 0)

    def test_nothing_active(self):
        code, out = quietly(cli.check)
        self.assertEqual(code, 1)
        self.assertIn("no active contract", out)


if __name__ == "__main__":
    unittest.main()
