"""Memory notes: append-only in the inbox, reviewed by a person in a pull request."""

import json
import os
import subprocess

from adapters.claude_code.hook import to_action
from harness import __main__ as cli
from harness.brief import brief
from harness.contract import load_contract
from harness.gate import Action, active_contract_path
from harness.memory import MAX_NOTE_LINES, NOTES_FOLDER, inbox, memory_dir
from tests.test_gate import NOW, GateTestCase
from tests.test_sprint import quietly


def git(root, *args):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout.strip()


class MemoryTestCase(GateTestCase):
    def note_path(self, name="2030-01-07-tsc.md"):
        return memory_dir(str(self.project)) / name

    def leave_note(self, name, text="tsc already fails in LoginPage.tsx; not your fault.", mtime=None):
        path = self.note_path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        if mtime:
            os.utime(path, (mtime, mtime))
        return path


class GateNotesTest(MemoryTestCase):
    def write(self, path, lines=3):
        return Action("write", "Write", path=str(path), lines=lines, text="")

    def test_a_new_short_note_is_allowed(self):
        self.activate()
        self.assertAllowed(self.write(self.note_path()))

    def test_notes_are_append_only(self):
        self.activate()
        self.assertDenied(self.write(self.leave_note("old.md")), "append-only")

    def test_unknown_length_is_denied(self):
        self.activate()
        self.assertDenied(Action("write", "Edit", path=str(self.note_path())), "can't see how long")

    def test_too_long_is_denied(self):
        self.activate()
        self.assertDenied(self.write(self.note_path(), MAX_NOTE_LINES + 1), f"the limit is {MAX_NOTE_LINES}")

    def test_no_contract_no_notes(self):
        self.assertDenied(self.write(self.note_path()), "harness state")

    def test_only_markdown_in_this_repos_inbox(self):
        self.activate()
        self.assertDenied(self.write(self.note_path().with_name("x.json")), "harness state")
        self.assertDenied(self.write(self.note_path().parent / "sent" / "x.md"), "harness state")
        other = memory_dir(str(self.project.parent / "other")) / "x.md"
        self.assertDenied(self.write(other), "harness state")

    def test_reviewed_notes_in_the_repo_change_only_through_a_pr(self):
        self.activate(lambda c: c["scope"]["write"].append(f"{NOTES_FOLDER}/*"))
        self.assertDenied(self.write(self.project / NOTES_FOLDER / "x.md"), "pull request")

    def test_the_hook_counts_the_lines_of_a_write(self):
        action = to_action({"tool_name": "Write", "cwd": "/", "tool_input": {
            "file_path": str(self.note_path()), "content": "a\nb\nc\n"}})
        self.assertEqual(action.lines, 3)
        edit = to_action({"tool_name": "Edit", "cwd": "/", "tool_input": {"file_path": "/x.md"}})
        self.assertIsNone(edit.lines)


class NotesInTheBriefTest(MemoryTestCase):
    def text(self):
        self.activate()
        return brief(load_contract(active_contract_path(), NOW), "", NOW)

    def test_reviewed_and_unreviewed_notes_reach_the_next_agent(self):
        (self.project / NOTES_FOLDER).mkdir()
        (self.project / NOTES_FOLDER / "a.md").write_text("merged lesson", encoding="utf-8")
        self.leave_note("b.md", "fresh hint")
        text = self.text()
        self.assertIn("a.md (reviewed) ---\nmerged lesson", text)
        self.assertIn("b.md (unreviewed) ---\nfresh hint", text)
        self.assertIn("The contract and the spec always win", text)

    def test_a_note_over_the_limit_never_reaches_an_agent(self):
        self.leave_note("long.md", "x\n" * (MAX_NOTE_LINES + 1))
        self.assertEqual(inbox(str(self.project)), [])

    def test_the_agent_is_told_where_to_write(self):
        self.assertIn(str(memory_dir(str(self.project))), self.text())


class NotesPullRequestTest(MemoryTestCase):
    def setUp(self):
        super().setUp()
        git(self.project, "init", "-q", "-b", "main")
        git(self.project, "config", "user.email", "test@example.com")
        git(self.project, "config", "user.name", "Test")
        git(self.project, "commit", "-q", "--allow-empty", "-m", "start")
        self.opened = []

    def fake_open_pr(self, root, base, branch, title, body):
        self.opened.append((base, branch, title, body))
        return "https://example.com/pr/1"

    def test_yes_opens_a_short_pr_and_empties_the_inbox(self):
        self.leave_note("a.md", "tsc fails in LoginPage.tsx already.\nMore detail.")
        code, out = quietly(cli.review_notes, str(self.project), "main", lambda _: "y", self.fake_open_pr)
        self.assertTrue(code, out)
        base, branch, title, body = self.opened[0]
        self.assertEqual(base, "main")
        self.assertIn("a.md`: tsc fails in LoginPage.tsx already.", body)
        self.assertLess(len(body.splitlines()), 6)
        self.assertIn(f"{NOTES_FOLDER}/a.md", git(self.project, "show", "--name-only", "--format=", branch))
        self.assertEqual(git(self.project, "branch", "--show-current"), "main")
        self.assertEqual(inbox(str(self.project)), [])
        self.assertTrue((memory_dir(str(self.project)) / "sent").is_dir())

    def test_no_keeps_them_in_the_inbox(self):
        self.leave_note("a.md")
        code, out = quietly(cli.review_notes, str(self.project), "main", lambda _: "", self.fake_open_pr)
        self.assertFalse(code)
        self.assertEqual(self.opened, [])
        self.assertEqual(len(inbox(str(self.project))), 1)

    def test_a_failed_pr_keeps_the_notes(self):
        from harness.review import ReviewError

        def fail(*_):
            raise ReviewError("no network")
        self.leave_note("a.md")
        code, out = quietly(cli.review_notes, str(self.project), "main", lambda _: "y", fail)
        self.assertFalse(code)
        self.assertIn("no network", out)
        self.assertEqual(len(inbox(str(self.project))), 1)


class ConnectMemoryTest(MemoryTestCase):
    def test_connect_opens_the_memory_folder_and_disconnect_closes_it(self):
        settings = self.project / ".claude" / "settings.local.json"
        quietly(cli.connect, str(self.project))
        directories = json.loads(settings.read_text(encoding="utf-8"))["permissions"]["additionalDirectories"]
        self.assertEqual(directories, [str(self.home / "memory"), str(self.home / "drafts")])
        quietly(cli.disconnect, str(self.project))
        self.assertEqual(json.loads(settings.read_text(encoding="utf-8")), {})


class NightMemoryTest(MemoryTestCase):
    def test_the_night_agent_can_reach_the_inbox_and_is_told_about_it(self):
        from adapters.claude_code.agent import ClaudeCodeAgent
        from harness.night import Task, build_prompt
        self.activate()
        contract = load_contract(active_contract_path(), NOW)
        command = ClaudeCodeAgent().command(contract)
        self.assertEqual(command[command.index("--add-dir") + 1], str(memory_dir(str(self.project))))
        self.assertIn("leave it as a new memory note", build_prompt(Task("t", "specs/t.md"), contract))
