"""OpenCode adapter: the Python translation, and the real JavaScript plugin run under Node."""

import json
import os
import shutil
import subprocess
import unittest

from adapters.opencode.hook import to_actions
from harness import evidence
from harness.gate import evaluate_all
from tests.test_gate import NOW, REPO, GateTestCase

PLUGIN = REPO / "adapters" / "opencode" / "redcheck-gate.js"
HOOK = REPO / "adapters" / "opencode" / "hook.py"

PATCH_HALF_OUT = """*** Begin Patch
*** Update File: src/components/RoutineRow.tsx
@@
-old
+new
*** Add File: nginx.conf
+server {}
*** End Patch"""


class TranslationTest(unittest.TestCase):
    def actions(self, tool, args):
        return to_actions({"tool": tool, "args": args, "directory": "/project"})

    def test_file_tools(self):
        self.assertEqual(self.actions("read", {"filePath": "src/a.ts"})[0].path, "/project/src/a.ts")
        self.assertEqual(self.actions("edit", {"filePath": "/project/b.ts", "oldString": "x"})[0].effect, "write")
        self.assertEqual(self.actions("grep", {"pattern": "TODO"})[0].path, "/project")

    def test_bash_runs_in_its_workdir(self):
        action = self.actions("bash", {"command": "npm run test", "workdir": "packages/web"})[0]
        self.assertEqual((action.effect, action.cwd), ("run", "/project/packages/web"))

    def test_patch_names_every_file(self):
        paths = [a.path for a in self.actions("apply_patch", {"patchText": PATCH_HALF_OUT})]
        self.assertEqual(paths, ["/project/src/components/RoutineRow.tsx", "/project/nginx.conf"])

    def test_batch_and_mcp_tools_are_unknown(self):
        self.assertEqual(self.actions("batch", {})[0].effect, "unknown")
        self.assertEqual(self.actions("github_create_issue", {})[0].effect, "unknown")


class OpenCodeGateTest(GateTestCase):
    def setUp(self):
        super().setUp()
        self.activate()

    def test_one_forbidden_file_denies_the_whole_patch(self):
        actions = to_actions({"tool": "apply_patch", "args": {"patchText": PATCH_HALF_OUT}, "directory": str(self.project)})
        decision = evaluate_all(actions, NOW)
        self.assertFalse(decision.allowed)
        self.assertEqual(evidence.effects_used("C-0001", 1), 0)


@unittest.skipUnless(shutil.which("node"), "Node is needed to run the plugin")
class PluginTest(GateTestCase):
    """Loads redcheck-gate.js the way OpenCode would and calls its tool.execute.before hook."""

    def call_plugin(self, tool, args):
        script = f"""
            const mod = await import({json.dumps(PLUGIN.as_uri())});
            const exported = Object.keys(mod);
            const hooks = await mod.RedcheckGate({{ directory: {json.dumps(str(self.project))} }});
            try {{
              await hooks["tool.execute.before"]({{ tool: {json.dumps(tool)}, sessionID: "s", callID: "c" }},
                                                 {{ args: {json.dumps(args)} }});
              console.log(JSON.stringify({{ exported, allowed: true }}));
            }} catch (error) {{
              console.log(JSON.stringify({{ exported, allowed: false, reason: error.message }}));
            }}
        """
        env = {**os.environ, "REDCHECK_HARNESS_HOME": str(self.home)}
        done = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True,
                              env=env, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_only_the_plugin_is_exported(self):
        self.assertEqual(self.call_plugin("read", {"filePath": "README.md"})["exported"], ["RedcheckGate"])

    def test_denial_reaches_the_model_as_an_error(self):
        result = self.call_plugin("edit", {"filePath": "src/components/A.tsx", "oldString": "a", "newString": "b"})
        self.assertFalse(result["allowed"])
        self.assertIn("[redcheck-harness]", result["reason"])
        self.assertIn("no active contract", result["reason"])

    def test_allowed_call_goes_through(self):
        self.activate(lambda c: c["limits"].update(starts_at="2020-01-01T00:00:00+00:00"))
        self.assertTrue(self.call_plugin("bash", {"command": "npm run test"})["allowed"])

    def test_broken_hook_fails_closed(self):
        os.environ["REDCHECK_HARNESS_HOOK"] = "/nonexistent/hook.py"
        try:
            result = self.call_plugin("read", {"filePath": "README.md"})
        finally:
            del os.environ["REDCHECK_HARNESS_HOOK"]
        self.assertFalse(result["allowed"])
        self.assertIn("could not run", result["reason"])


if __name__ == "__main__":
    unittest.main()
