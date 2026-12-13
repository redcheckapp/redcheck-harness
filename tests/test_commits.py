"""Commit messages follow 'type: what changed', enforced by the gate."""

from harness.brief import brief
from harness.contract import load_contract
from harness.gate import Action, active_contract_path
from tests.test_gate import NOW, GateTestCase


class CommitFormatTest(GateTestCase):
    def setUp(self):
        super().setUp()
        self.activate()

    def commit(self, arguments):
        return Action("run", "Bash", command=f"git commit {arguments}", cwd=str(self.project))

    def test_conventional_subjects_pass(self):
        for arguments in ('-m "feat: add priority badge"', "-m 'test: cover sortTasksByPriority'",
                          '-m "fix(ui): keep RoutineRow inside narrow screens"', '--message="docs: explain x"',
                          '-m "refactor!: drop the old API"', '-am "chore: tidy imports"'):
            self.assertAllowed(self.commit(arguments))

    def test_anything_else_is_denied_with_the_format(self):
        for arguments in ('-m "add priority badge"', '-m "Feat: capitalised"', '-m "feat:no space"',
                          '-m "wip: not a type"', '-m ""'):
            self.assertDenied(self.commit(arguments), "type: what changed")

    def test_a_message_must_be_given(self):
        self.assertDenied(self.commit("--no-edit"), "Pass the commit message with -m")

    def test_the_brief_states_the_format(self):
        text = brief(load_contract(active_contract_path(), NOW), "", NOW)
        self.assertIn("Commit messages follow 'type: what changed'", text)
        self.assertIn("commits there run without asking", text)
