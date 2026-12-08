import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from harness import __main__ as cli
from harness.gate import Action, active_contract_path, drafts_dir, evaluate
from tests.specs import bind

REPO = Path(__file__).resolve().parents[1]
HOOK = REPO / "adapters" / "claude_code" / "hook.py"
NOW = datetime(2030, 1, 7, 12, 0, tzinfo=timezone.utc)  # inside the day example's window


class GateTestCase(unittest.TestCase):
    """Each test gets a fresh project folder and a fresh harness state folder."""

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

    def activate(self, change=None, example="contract-day.json"):
        data = json.loads((REPO / "examples" / example).read_text(encoding="utf-8"))
        data["scope"]["root"] = str(self.project)
        if change:
            change(data)
        active_contract_path().write_text(json.dumps(data), encoding="utf-8")

    def p(self, relative):
        return str(self.project / relative)

    def assertAllowed(self, action, now=NOW):
        decision = evaluate(action, now)
        self.assertTrue(decision.allowed, decision.reason)

    def assertDenied(self, action, contains, now=NOW):
        decision = evaluate(action, now)
        self.assertFalse(decision.allowed, "expected a denial")
        self.assertIn(contains, decision.reason)


class WithoutContractTest(GateTestCase):
    def test_reading_is_allowed(self):
        self.assertAllowed(Action("read", "Read", path=self.p("src/components/A.tsx")))

    def test_writing_is_denied(self):
        self.assertDenied(Action("write", "Edit", path=self.p("src/components/A.tsx"), text=""), "there is no active contract")

    def test_running_is_denied(self):
        self.assertDenied(Action("run", "Bash", command="npm run test", cwd=str(self.project)), "Only reading is allowed")


class WriteTest(GateTestCase):
    def setUp(self):
        super().setUp()
        self.activate()

    def test_write_inside_scope(self):
        self.assertAllowed(Action("write", "Edit", path=self.p("src/components/RoutineRow.tsx"), text=""))

    def test_write_outside_scope(self):
        self.assertDenied(Action("write", "Edit", path=self.p("package.json"), text=""), "not in C-0001's writable paths")

    def test_forbidden_wins_over_writable(self):
        self.assertDenied(Action("write", "Write", path=self.p("nginx.conf"), text=""), "forbidden by C-0001")

    def test_write_outside_root(self):
        self.assertDenied(Action("write", "Write", path="/tmp/elsewhere.txt", text=""), "outside C-0001's root")

    def test_agent_cannot_write_the_contracts(self):
        self.assertDenied(Action("write", "Write", path=str(active_contract_path()), text=""), "can never be written by the agent")


class NightInstructionsTest(GateTestCase):
    NIGHT_NOW = datetime(2030, 1, 7, 23, 30, tzinfo=timezone.utc)  # inside the night example's window

    def test_nested_claude_md_is_denied_at_night(self):
        self.activate(example="contract-night.json")
        action = Action("write", "Write", path=self.p("src/utils/CLAUDE.md"), text="")
        self.assertDenied(action, "Night contracts never change agent instructions", now=self.NIGHT_NOW)

    def test_ordinary_file_in_the_same_folder_is_allowed(self):
        self.activate(example="contract-night.json")
        self.assertAllowed(Action("write", "Write", path=self.p("src/utils/dates.ts"), text=""), now=self.NIGHT_NOW)

    def test_the_same_write_is_fine_by_day(self):
        self.activate(lambda c: c["scope"]["write"].append("CLAUDE.md"))
        self.assertAllowed(Action("write", "Write", path=self.p("CLAUDE.md"), text=""))


class ReadTest(GateTestCase):
    def test_secrets_are_never_read(self):
        self.assertDenied(Action("read", "Read", path=str(Path.home() / ".ssh" / "id_rsa")), "looks like a secret")

    def test_forbidden_paths_cannot_even_be_read(self):
        self.activate()
        self.assertDenied(Action("read", "Read", path=self.p(".github/workflows/deploy.yml")), "even for reading")


class RunTest(GateTestCase):
    def setUp(self):
        super().setUp()
        self.activate()

    def run_action(self, command, cwd=None):
        return Action("run", "Bash", command=command, cwd=cwd or str(self.project))

    def test_listed_command(self):
        self.assertAllowed(self.run_action("npm run test"))

    def test_listed_command_with_arguments(self):
        self.assertAllowed(self.run_action("git add src/components/RoutineRow.tsx"))

    def test_unlisted_command(self):
        self.assertDenied(self.run_action("rm -rf src"), "is not one of C-0001's commands")

    def test_compound_command(self):
        self.assertDenied(self.run_action("npm run test && git push"), "shell operators")

    def test_command_outside_root(self):
        self.assertDenied(self.run_action("npm run test", cwd="/tmp"), "may only run inside")


class EffectsAndTimeTest(GateTestCase):
    def test_effect_not_granted(self):
        self.activate()
        self.assertDenied(Action("network", "WebFetch"), "does not grant the 'network' effect")

    def test_unknown_tool(self):
        self.activate()
        self.assertDenied(Action("unknown", "LaunchRockets"), "Unknown tool")

    def test_no_effect_tools_always_pass(self):
        self.assertAllowed(Action("none", "TodoWrite"))

    def test_before_the_window(self):
        self.activate()
        early = datetime(2030, 1, 7, 6, 0, tzinfo=timezone.utc)
        self.assertDenied(Action("write", "Edit", path=self.p("src/components/A.tsx"), text=""), "only starts at", now=early)

    def test_expired_contract_means_read_only(self):
        self.activate()
        late = datetime(2031, 1, 1, tzinfo=timezone.utc)
        self.assertDenied(Action("write", "Edit", path=self.p("src/components/A.tsx"), text=""), "expired", now=late)
        self.assertAllowed(Action("read", "Read", path=self.p("src/components/A.tsx")), now=late)

    def test_invalid_contract_means_read_only(self):
        self.activate(lambda c: c.update(mode="weekend"))
        self.assertDenied(Action("write", "Edit", path=self.p("src/components/A.tsx"), text=""), "is not valid")


class CommandArgumentsTest(GateTestCase):
    """(a) An allowed command must not reach secrets, forbidden or protected paths through its arguments."""

    def setUp(self):
        super().setUp()
        self.activate(lambda c: c["authority"]["commands"].extend(["cat", "ls"]))
        (self.project / ".env").write_text("TOKEN=x", encoding="utf-8")

    def run_action(self, command):
        return Action("run", "Bash", command=command, cwd=str(self.project))

    def test_plain_allowed_command_still_works(self):
        self.assertAllowed(self.run_action("cat src/components/A.tsx"))

    def test_secret_as_argument(self):
        self.assertDenied(self.run_action("cat .env"), "looks like a secret")

    def test_env_templates_are_not_secrets(self):
        (self.project / "example.env").write_text("TOKEN=\n", encoding="utf-8")
        self.assertAllowed(self.run_action("cat example.env"))
        self.assertAllowed(Action("read", "Read", path=str(self.project / "example.env")))
        self.assertDenied(Action("read", "Read", path=str(self.project / ".env")), "looks like a secret")

    def test_secret_in_home_as_argument(self):
        self.assertDenied(self.run_action("cat ~/.ssh/id_rsa"), "looks like a secret")

    def test_forbidden_path_as_argument(self):
        self.assertDenied(self.run_action("git add nginx.conf"), "forbidden by C-0001")

    def test_forbidden_path_inside_an_option(self):
        self.assertDenied(self.run_action("git diff --output=nginx.conf"), "forbidden by C-0001")

    def test_wildcards_are_denied(self):
        self.assertDenied(self.run_action("cat .e*"), "wildcard")

    def test_harness_state_as_argument(self):
        self.assertDenied(self.run_action(f"cat {active_contract_path()}"), "harness state")

    def test_commit_message_is_not_mistaken_for_a_path(self):
        self.assertAllowed(self.run_action('git commit -m "fix: update the env docs"'))


class QuotingTest(GateTestCase):
    """The gate reads quotes the way the shell does: quoted text is text, not operators."""

    def setUp(self):
        super().setUp()
        self.activate()

    def run_action(self, command):
        return Action("run", "Bash", command=command, cwd=str(self.project))

    def test_operators_inside_quotes_are_text(self):
        self.assertAllowed(self.run_action('git commit -m "fix: link <label> to <input> | a11y; part 1"'))
        self.assertAllowed(self.run_action("git commit -m 'docs: costs $5 & takes `time`'"))

    def test_multi_line_message_inside_quotes(self):
        self.assertAllowed(self.run_action('git commit -m "fix: one\n\nlonger body"'))

    def test_wildcards_inside_quotes_are_text(self):
        self.assertAllowed(self.run_action('git commit -m "chore: why? [draft] {wip} *really*"'))

    def test_expansion_still_works_inside_double_quotes(self):
        self.assertDenied(self.run_action('git commit -m "$(cat .env)"'), "even inside double quotes")
        self.assertDenied(self.run_action('git commit -m "`whoami`"'), "even inside double quotes")

    def test_operators_outside_quotes(self):
        for command in ('git commit -m "ok"; rm -rf src', "npm run test > out.txt", "npm run test\nrm x",
                        'git commit -m "a" "b"&', "git add (src)"):
            with self.subTest(command):
                self.assertDenied(self.run_action(command), "shell operators")

    def test_escaped_operator_is_text(self):
        self.assertAllowed(self.run_action("git commit -m fix:\\ x\\;done"))

    def test_quote_closing_and_reopening(self):
        self.assertDenied(self.run_action("git commit -m 'safe' ; rm x"), "shell operators")

    def test_unclosed_quote(self):
        self.assertDenied(self.run_action('git commit -m "never closed'), "unclosed quote")


class GitContentTest(GateTestCase):
    """Git commands that print file contents must name readable files."""

    def setUp(self):
        super().setUp()
        self.activate(lambda c: c["authority"]["commands"].extend(["git log", "git show", "git grep"]))
        (self.project / "src" / "components" / "A.tsx").write_text("x", encoding="utf-8")

    def run_action(self, command):
        return Action("run", "Bash", command=command, cwd=str(self.project))

    def test_whole_history_with_patches_is_denied(self):
        self.assertDenied(self.run_action("git log -p"), "Name the files after '--'")

    def test_plain_log_shows_no_content(self):
        self.assertAllowed(self.run_action("git log --oneline -5"))

    def test_diff_needs_named_files(self):
        self.assertDenied(self.run_action("git diff"), "Name the files")
        self.assertAllowed(self.run_action("git diff -- src/components/A.tsx"))

    def test_names_only_is_fine(self):
        self.assertAllowed(self.run_action("git diff --name-only"))
        self.assertAllowed(self.run_action("git show --stat HEAD"))

    def test_forbidden_file_after_double_dash(self):
        self.assertDenied(self.run_action("git log -p -- nginx.conf"), "forbidden by C-0001")

    def test_directory_is_not_a_file(self):
        self.assertDenied(self.run_action("git diff -- src"), "not a single file")

    def test_show_with_revision_and_path(self):
        self.assertAllowed(self.run_action("git show HEAD:src/components/A.tsx"))
        self.assertDenied(self.run_action("git show HEAD:nginx.conf"), "forbidden by C-0001")
        self.assertDenied(self.run_action("git show HEAD"), "Name the files")

    def test_grep_without_files(self):
        self.assertDenied(self.run_action("git grep TOKEN"), "Name the files")


class ProtectedPathsTest(GateTestCase):
    """(b) Some paths can never be written, whatever the contract says."""

    def setUp(self):
        super().setUp()
        self.activate(lambda c: c["scope"].update(write=[".*", ".claude/*"], forbidden=[]))

    def test_agent_settings(self):
        self.assertDenied(Action("write", "Edit", path=self.p(".claude/settings.local.json"), text=""), "configures the agent itself")

    def test_mcp_config(self):
        self.assertDenied(Action("write", "Write", path=self.p(".mcp.json"), text=""), "configures the agent itself")

    def test_other_claude_files_follow_the_contract(self):
        self.assertAllowed(Action("write", "Write", path=self.p(".claude/rules/style.md"), text=""))

    def test_harness_code(self):
        self.assertDenied(Action("write", "Edit", path=str(REPO / "harness" / "gate.py"), text=""), "harness's own code")


class DraftsTest(GateTestCase):
    """(c) Agents may write contract drafts, never activate them."""

    def test_draft_without_contract(self):
        self.assertAllowed(Action("write", "Write", path=str(drafts_dir() / "C-0101.json"), text=""))

    def test_only_json_directly_in_drafts(self):
        self.assertDenied(Action("write", "Write", path=str(drafts_dir() / "notes.txt"), text=""), "harness state")
        self.assertDenied(Action("write", "Write", path=str(drafts_dir() / "sub" / "C-0101.json"), text=""), "harness state")

    def test_denial_without_contract_points_to_drafts(self):
        self.assertDenied(Action("write", "Edit", path=self.p("src/components/A.tsx"), text=""), str(drafts_dir()))


class ActivationCliTest(GateTestCase):
    def setUp(self):
        super().setUp()
        quiet = contextlib.redirect_stdout(io.StringIO())
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)

    def draft(self):
        data = json.loads((REPO / "examples" / "contract-day.json").read_text(encoding="utf-8"))
        data["scope"]["root"] = str(self.project)
        bind(data, self.project)
        path = self.home / "C-0001.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return str(path)

    def test_no_terminal_no_activation(self):
        self.assertEqual(cli.activate(self.draft(), interactive=False), 1)
        self.assertFalse(active_contract_path().exists())

    def test_wrong_confirmation_does_not_activate(self):
        self.assertEqual(cli.activate(self.draft(), interactive=True, ask=lambda _: "yes"), 1)
        self.assertFalse(active_contract_path().exists())

    def test_typing_the_id_activates(self):
        self.assertEqual(cli.activate(self.draft(), interactive=True, ask=lambda _: "C-0001"), 0)
        self.assertTrue(active_contract_path().exists())

    def test_deactivate(self):
        cli.activate(self.draft(), interactive=True, ask=lambda _: "C-0001")
        cli.deactivate()
        self.assertFalse(active_contract_path().exists())

    def test_cli_refuses_without_a_terminal(self):
        env = {**os.environ, "REDCHECK_HARNESS_HOME": str(self.home)}
        done = subprocess.run([sys.executable, "-m", "harness", "activate", self.draft()], cwd=REPO,
                              input="C-0001\n", capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(done.returncode, 1)
        self.assertIn("needs a person", done.stderr)
        self.assertFalse(active_contract_path().exists())


class ClaudeCodeHookTest(GateTestCase):
    """Runs the real hook script the way Claude Code would."""

    def call_hook(self, payload):
        env = {**os.environ, "REDCHECK_HARNESS_HOME": str(self.home)}
        stdin = payload if isinstance(payload, str) else json.dumps(payload)
        done = subprocess.run([sys.executable, "-I", str(HOOK)], input=stdin, capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout) if done.stdout.strip() else None

    def test_denial_is_reported_to_claude_code(self):
        out = self.call_hook({"tool_name": "Edit", "tool_input": {"file_path": "src/components/A.tsx"}, "cwd": str(self.project)})
        decision = out["hookSpecificOutput"]
        self.assertEqual(decision["permissionDecision"], "deny")
        self.assertIn("no active contract", decision["permissionDecisionReason"])

    def test_allowed_call_answers_nothing(self):
        self.assertIsNone(self.call_hook({"tool_name": "Read", "tool_input": {"file_path": "README.md"}, "cwd": str(self.project)}))

    def test_garbage_input_fails_closed(self):
        out = self.call_hook("this is not json")
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn("The gate failed", out["hookSpecificOutput"]["permissionDecisionReason"])


if __name__ == "__main__":
    unittest.main()
