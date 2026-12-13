"""The brief: the contract told to the agent at the start of a session."""

import json
import subprocess
import sys
from datetime import datetime, timezone

from harness.brief import brief
from harness.contract import load_contract
from harness.gate import active_contract_path
from tests.test_gate import NOW, REPO, GateTestCase

SESSION_START = REPO / "adapters" / "claude_code" / "session_start.py"


class BriefTest(GateTestCase):
    def contract(self, change=None, example="contract-day.json"):
        self.activate(change, example)
        return load_contract(active_contract_path(), NOW)

    def test_without_a_contract_the_agent_is_told_it_may_only_read(self):
        text = brief(None, "there is no active contract", NOW)
        self.assertIn("there is no active contract", text)
        self.assertIn("you may only read", text)
        self.assertIn("contract draft", text)

    def test_it_tells_what_the_contract_allows(self):
        text = brief(self.contract(), "", NOW, effects_used=30)
        self.assertIn("C-0001 v1 (day)", text)
        self.assertIn("specs/routine-row-overflow.md", text)
        self.assertIn("You may write only: src/components/*, src/utils/*", text)
        self.assertIn("You may not even read: .env", text)
        self.assertIn("npm run test, npx tsc -b --noEmit", text)
        self.assertIn("no ;, &&, |", text)
        self.assertIn("170 of 200 effects left", text)
        self.assertIn("You may not push", text)

    def test_it_says_where_a_specs_sha256_comes_from(self):
        for text in (brief(None, "there is no active contract", NOW), brief(self.contract(), "", NOW)):
            self.assertIn("python3 -m harness spec <path>", text)
            self.assertIn("prints its sha256, with or without a contract", text)

    def test_it_says_when_the_window_has_not_opened(self):
        early = datetime(2030, 1, 7, 6, 0, tzinfo=timezone.utc)
        text = brief(self.contract(), "", early)
        self.assertIn("until then you may only read", text)

    def test_no_run_effect_means_no_commands(self):
        def no_run(data):
            data["authority"]["effects"] = ["read", "write"]
            data["authority"]["commands"] = []
        text = brief(self.contract(no_run), "", NOW)
        self.assertIn("You may not run commands", text)

    def test_night_contracts_add_their_extra_rule(self):
        def here(data):
            data["scope"]["root"] = str(self.project)
        contract = self.contract(here, example="contract-night.json")
        text = brief(contract, "", contract.limits.starts_at)
        self.assertIn("agent instructions", text)


class SessionStartHookTest(GateTestCase):
    def run_hook(self, stdin='{"hook_event_name": "SessionStart", "source": "startup"}'):
        done = subprocess.run([sys.executable, "-I", str(SESSION_START)], input=stdin,
                              capture_output=True, text=True, env={"REDCHECK_HARNESS_HOME": str(self.home)})
        self.assertEqual(done.returncode, 0, done.stderr)
        output = json.loads(done.stdout)["hookSpecificOutput"]
        self.assertEqual(output["hookEventName"], "SessionStart")
        return output["additionalContext"]

    def test_it_adds_the_brief_to_the_context(self):
        self.activate()
        text = self.run_hook()
        self.assertIn("C-0001 v1", text)

    def test_without_a_contract(self):
        self.assertIn("you may only read", self.run_hook())

    def test_if_it_breaks_it_still_says_read_only(self):
        text = self.run_hook(stdin="{not json")
        self.assertIn("summary failed", text)
        self.assertIn("Assume you may only read", text)
