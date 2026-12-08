import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from harness import __main__ as cli
from harness import evidence
from harness.gate import Action, evaluate
from harness.state import active_contract_path

REPO = Path(__file__).resolve().parents[1]
NOW = datetime(2030, 1, 7, 12, 0, tzinfo=timezone.utc)


class EvidenceTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name).resolve()
        self.project = base / "project"
        (self.project / "src" / "components").mkdir(parents=True)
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

    def activate(self, max_effects=200):
        data = json.loads((REPO / "examples" / "contract-day.json").read_text(encoding="utf-8"))
        data["scope"]["root"] = str(self.project)
        data["limits"]["max_effects"] = max_effects
        active_contract_path().write_text(json.dumps(data), encoding="utf-8")

    def edit(self, name="A.tsx"):
        return evaluate(Action("write", "Edit", path=str(self.project / "src" / "components" / name), text=""), NOW)

    def read(self):
        return evaluate(Action("read", "Read", path=str(self.project / "src" / "components" / "A.tsx")), NOW)


class RecordingTest(EvidenceTestCase):
    def test_every_decision_is_recorded(self):
        self.activate()
        self.edit()
        evaluate(Action("write", "Edit", path=str(self.project / "package.json"), text=""), NOW)
        records = evidence.read_records(evidence.log_path("C-0001"))
        self.assertEqual([r["allowed"] for r in records], [True, False])
        self.assertEqual(records[1]["tool"], "Edit")
        self.assertIn("not in C-0001's writable paths", records[1]["reason"])

    def test_without_contract_decisions_go_to_their_own_log(self):
        self.edit()
        records = evidence.read_records(evidence.log_path(None))
        self.assertEqual(len(records), 1)
        self.assertFalse(records[0]["allowed"])

    def test_records_are_chained(self):
        self.activate()
        self.edit()
        self.edit()
        first, second = evidence.read_records(evidence.log_path("C-0001"))
        self.assertEqual(first["prev"], evidence.GENESIS)
        self.assertEqual(second["prev"], first["hash"])
        self.assertEqual(evidence.verify(evidence.log_path("C-0001")), [])


    def test_an_action_that_cannot_be_recorded_does_not_happen(self):
        (self.home / "evidence").write_text("not a folder", encoding="utf-8")
        with self.assertRaises(OSError):
            self.read()  # the hook turns this failure into a denial


class TamperingTest(EvidenceTestCase):
    def setUp(self):
        super().setUp()
        self.activate()
        for _ in range(3):
            self.edit()
        self.path = evidence.log_path("C-0001")
        self.lines = self.path.read_text(encoding="utf-8").splitlines()

    def test_changed_line_is_detected(self):
        record = json.loads(self.lines[1])
        record["allowed"] = False
        self.lines[1] = json.dumps(record)
        self.path.write_text("\n".join(self.lines) + "\n", encoding="utf-8")
        self.assertIn("line 2: its content was changed", evidence.verify(self.path)[0])

    def test_removed_line_is_detected(self):
        del self.lines[1]
        self.path.write_text("\n".join(self.lines) + "\n", encoding="utf-8")
        self.assertIn("line 2: does not follow the line before it", evidence.verify(self.path)[0])


class BudgetTest(EvidenceTestCase):
    def test_budget_runs_out(self):
        self.activate(max_effects=2)
        self.assertTrue(self.edit().allowed)
        self.assertTrue(self.edit().allowed)
        third = self.edit()
        self.assertFalse(third.allowed)
        self.assertIn("spent its whole budget", third.reason)

    def test_reads_do_not_spend_budget(self):
        self.activate(max_effects=1)
        for _ in range(5):
            self.assertTrue(self.read().allowed)
        self.assertTrue(self.edit().allowed)

    def test_denied_attempts_do_not_spend_budget(self):
        self.activate(max_effects=1)
        evaluate(Action("write", "Edit", path=str(self.project / "package.json"), text=""), NOW)
        self.assertTrue(self.edit().allowed)

    def test_the_reason_shows_the_budget(self):
        self.activate(max_effects=10)
        self.assertIn("(1/10 effects)", self.edit().reason)


class EvidenceCliTest(EvidenceTestCase):
    def run_cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = cli.main(["evidence", *args])
        return code, out.getvalue()

    def test_summary(self):
        self.activate()
        self.edit()
        evaluate(Action("write", "Edit", path=str(self.project / "package.json"), text=""), NOW)
        code, out = self.run_cli("C-0001")
        self.assertEqual(code, 0)
        self.assertIn("2 decisions, 1 allowed, 1 denied", out)
        self.assertIn("Chain: intact", out)
        self.assertIn("Denied attempts", out)

    def test_broken_chain_fails(self):
        self.activate()
        self.edit()
        self.edit()
        path = evidence.log_path("C-0001")
        lines = path.read_text(encoding="utf-8").splitlines()
        path.write_text(lines[1] + "\n", encoding="utf-8")
        code, out = self.run_cli("C-0001")
        self.assertEqual(code, 1)
        self.assertIn("BROKEN", out)


if __name__ == "__main__":
    unittest.main()
