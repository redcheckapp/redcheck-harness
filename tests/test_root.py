"""Working from the workspace root: cd-prefixed commands, planning commands and spec drafts."""

import subprocess

from harness.brief import brief
from harness.gate import Action, evaluate
from harness.state import HARNESS_CODE
from tests.test_gate import NOW, GateTestCase


class RootTestCase(GateTestCase):
    def setUp(self):
        super().setUp()
        subprocess.run(["git", "init", "-q"], cwd=self.project, check=True)
        self.workspace = self.project.parent

    def run_from(self, command, cwd):
        return Action("run", "Bash", command=command, cwd=str(cwd))


class CdPrefixTest(RootTestCase):
    def test_a_bare_cd_has_no_effect(self):
        self.assertAllowed(self.run_from("cd project", self.workspace))

    def test_cd_then_one_allowed_command_runs_inside_the_repo(self):
        self.activate()
        self.assertAllowed(self.run_from(f"cd {self.project} && npm run test", self.workspace))
        self.assertAllowed(self.run_from("cd project && git status", self.workspace))

    def test_without_cd_from_the_root_says_how(self):
        self.activate()
        self.assertDenied(self.run_from("npm run test", self.workspace), f"cd {self.project} && <command>")

    def test_only_one_command_after_cd(self):
        self.activate()
        self.assertDenied(self.run_from("cd project && npm run test && rm -rf src", self.workspace), "shell operators")
        self.assertDenied(self.run_from("cd project; npm run test", self.workspace), "shell operators")
        self.assertDenied(self.run_from("cd $HOME && npm run test", self.workspace), "'$' makes the shell")

    def test_cd_elsewhere_is_judged_there(self):
        self.activate()
        self.assertDenied(self.run_from("cd /tmp && npm run test", self.workspace), "Commands may only run inside")

    def test_the_evidence_records_the_real_command(self):
        from harness import evidence
        self.activate()
        evaluate(self.run_from("cd project && npm run test", self.workspace), NOW)
        record = evidence.decisions(evidence.read_records(evidence.log_path("C-0001")))[-1]
        self.assertEqual(record["target"], "npm run test")


class PlanningCommandsTest(RootTestCase):
    def test_planning_commands_run_without_a_contract(self):
        for command in ("python3 -m harness spec ../project/specs/x.md", "python3 -m harness draft ../a.md night",
                        "python3 -m harness validate x.json", "python3 -m harness status"):
            self.assertAllowed(self.run_from(command, HARNESS_CODE))
        self.assertAllowed(self.run_from(f"cd {HARNESS_CODE} && python3 -m harness drafts", self.workspace))

    def test_the_spec_hash_with_a_contract_too(self):
        self.activate()
        self.assertAllowed(self.run_from("python3 -m harness spec ../project/specs/x.md", HARNESS_CODE))
        self.assertAllowed(self.run_from(f"cd {HARNESS_CODE} && python3 -m harness spec ../project/specs/x.md",
                                         self.workspace))

    def test_never_activate_and_only_from_the_harness_folder(self):
        self.assertDenied(self.run_from("python3 -m harness activate x.json", HARNESS_CODE), "Only reading")
        self.assertDenied(self.run_from("python3 -m harness status", self.project), "Only reading")
        self.assertDenied(self.run_from("python3 -m harness spec `whoami`", HARNESS_CODE), "'`'")


class SpecDraftsTest(RootTestCase):
    def write(self, relative):
        return Action("write", "Write", path=str(self.project / relative), lines=10, text="")

    def test_without_a_contract_the_agent_may_draft_a_spec(self):
        self.assertAllowed(self.write("specs/new-task.md"))
        self.assertDenied(self.write("specs/notes.txt"), "Only reading")
        self.assertDenied(self.write("docs/specs/x.md"), "Only reading")

    def test_only_at_the_top_of_a_git_repo(self):
        (self.workspace / "loose" / "specs").mkdir(parents=True)
        self.assertDenied(Action("write", "Write", path=str(self.workspace / "loose" / "specs" / "x.md")), "Only reading")

    def test_by_day_never_the_active_contracts_own_spec(self):
        self.activate()
        self.assertDenied(self.write("specs/routine-row-overflow.md"), "not in C-0001's writable paths")
        self.assertAllowed(self.write("specs/next-task.md"))

    def test_never_at_night(self):
        self.activate(example="contract-night.json")
        self.assertDenied(self.write("specs/next-task.md"), "C-0002")


class RootBriefTest(RootTestCase):
    def test_without_a_contract_the_brief_explains_planning(self):
        text = brief(None, "there is no active contract", NOW)
        self.assertIn("draft a spec as <repo>/specs/<name>.md", text)
        self.assertIn("python3 -m harness draft", text)
        self.assertIn("You can never activate it", text)
