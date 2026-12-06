"""Opus plans, Sonnet types: the Claude Code adapter's delegation, and the cost it reports."""

import json

from adapters.claude_code.agent import ClaudeCodeAgent, allowed_tools, costs_by_model
from adapters.claude_code.delegation import IMPLEMENTER, IMPLEMENTER_MODEL, PLANNER_MODEL
from adapters.claude_code.session_start import build
from harness import __main__ as cli
from harness.contract import load_contract
from harness.gate import active_contract_path
from harness.night import format_costs
from tests.test_gate import NOW, GateTestCase
from tests.test_night import NightTestCase
from tests.test_sprint import quietly


class NightDelegationTest(GateTestCase):
    def contract(self):
        self.activate()
        return load_contract(active_contract_path(), NOW)

    def test_the_planner_runs_on_opus_with_a_sonnet_implementer(self):
        command = ClaudeCodeAgent().command(self.contract())
        self.assertEqual(command[command.index("--model") + 1], PLANNER_MODEL)
        agents = json.loads(command[command.index("--agents") + 1])
        self.assertEqual(agents[IMPLEMENTER]["model"], IMPLEMENTER_MODEL)
        self.assertIn("Agent", allowed_tools(self.contract()))

    def test_the_planner_is_told_to_weigh_the_cost(self):
        text = "\n".join(ClaudeCodeAgent().guidance(self.contract()))
        self.assertIn("You decide whether delegating saves money", text)
        self.assertIn("Never delegate the decisions", text)
        self.assertIn("say whether you delegated", text)

    def test_costs_come_from_model_usage(self):
        output = {"result": "done", "modelUsage": {"claude-opus-5-5": {"costUSD": 0.30},
                                                   "claude-sonnet-5-5": {"costUSD": 0.11}}}
        costs = costs_by_model(output)
        self.assertEqual(costs, {"claude-opus-5-5": 0.30, "claude-sonnet-5-5": 0.11})
        self.assertEqual(format_costs(costs), "$0.41 (claude-opus-5-5 $0.30, claude-sonnet-5-5 $0.11)")
        self.assertEqual(costs_by_model({"result": "x"}), {})


class DayDelegationTest(GateTestCase):
    def test_the_day_brief_explains_delegation_only_under_a_contract(self):
        self.assertNotIn("delegating saves money", build(NOW))
        self.activate()
        self.assertIn(f"model '{IMPLEMENTER_MODEL}'", build(NOW))

    def test_connect_sets_opus_unless_the_person_chose_a_model(self):
        settings = self.project / ".claude" / "settings.local.json"
        quietly(cli.connect, str(self.project))
        self.assertEqual(json.loads(settings.read_text(encoding="utf-8"))["model"], PLANNER_MODEL)
        settings.write_text(json.dumps({"model": "fable"}), encoding="utf-8")
        quietly(cli.connect, str(self.project))
        self.assertEqual(json.loads(settings.read_text(encoding="utf-8"))["model"], "fable")


class ReportCostTest(NightTestCase):
    def test_the_morning_report_shows_the_cost_per_model(self):
        report = self.night(["good"]).run().read_text(encoding="utf-8")
        self.assertIn("- Cost: not reported by the agent", report)
        self.assertIn("Fake guidance line.", self.agent.prompts[0])
