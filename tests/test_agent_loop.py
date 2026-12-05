import tempfile
import unittest
from pathlib import Path

from learn.agent_loop.core import ModelTurn, StepLimitExceeded, ToolCall, run_loop
from learn.agent_loop.providers import ScriptedProvider
from learn.agent_loop.tools import make_file_tools


class AgentLoopTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "notes.txt").write_text("hello from the file", encoding="utf-8")
        self.tools = make_file_tools(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_answer_without_tools_ends_the_loop(self):
        provider = ScriptedProvider([ModelTurn("done")])
        self.assertEqual(run_loop(provider, "", "hi", self.tools), "done")
        self.assertEqual(len(provider.seen), 1)

    def test_tool_result_is_fed_back_to_the_model(self):
        provider = ScriptedProvider([
            ModelTurn(tool_calls=[ToolCall("a", "read_file", {"path": "notes.txt"})]),
            ModelTurn("the file says hello"),
        ])
        run_loop(provider, "", "read it", self.tools)
        last = provider.seen[-1][-1]
        self.assertEqual(last["role"], "tool")
        self.assertEqual(last["tool_call_id"], "a")
        self.assertEqual(last["content"], "hello from the file")

    def test_unknown_tool_becomes_an_error_message_not_a_crash(self):
        provider = ScriptedProvider([
            ModelTurn(tool_calls=[ToolCall("a", "delete_everything", {})]),
            ModelTurn("ok, I can't do that"),
        ])
        run_loop(provider, "", "go", self.tools)
        self.assertIn("unknown tool", provider.seen[-1][-1]["content"])

    def test_reading_outside_the_root_is_refused(self):
        provider = ScriptedProvider([
            ModelTurn(tool_calls=[ToolCall("a", "read_file", {"path": "../outside.txt"})]),
            ModelTurn("refused"),
        ])
        run_loop(provider, "", "go", self.tools)
        self.assertIn("PermissionError", provider.seen[-1][-1]["content"])

    def test_step_limit_stops_a_model_that_never_finishes(self):
        looping = [ModelTurn(tool_calls=[ToolCall(str(i), "list_dir", {})]) for i in range(5)]
        with self.assertRaises(StepLimitExceeded):
            run_loop(ScriptedProvider(looping), "", "go", self.tools, max_steps=3)


if __name__ == "__main__":
    unittest.main()
