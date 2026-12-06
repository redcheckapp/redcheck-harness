"""Memory notes: append-only, bounded, reviewed by a person."""

import json
import os

from adapters.claude_code.hook import to_action
from harness import __main__ as cli
from harness.brief import brief
from harness.contract import load_contract
from harness.gate import Action, active_contract_path
from harness.memory import DISCARDED, MAX_NOTE_LINES, REVIEWED, memory_dir, notes, set_status
from tests.test_gate import NOW, GateTestCase
from tests.test_sprint import quietly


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
        return Action("write", "Write", path=str(path), lines=lines)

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

    def test_only_markdown_notes_and_only_this_repo(self):
        self.activate()
        self.assertDenied(self.write(self.note_path().with_name("review.json")), "harness state")
        other = memory_dir(str(self.project.parent / "other")) / "x.md"
        self.assertDenied(self.write(other), "harness state")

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

    def test_notes_reach_the_next_agent_with_their_status(self):
        self.leave_note("a.md", "first lesson", mtime=1)
        self.leave_note("b.md", "second lesson", mtime=2)
        self.leave_note("c.md", "bad advice", mtime=3)
        set_status(str(self.project), "a.md", REVIEWED)
        set_status(str(self.project), "c.md", DISCARDED)
        text = self.text()
        self.assertIn("a.md (reviewed) ---\nfirst lesson", text)
        self.assertIn("b.md (unreviewed) ---\nsecond lesson", text)
        self.assertNotIn("bad advice", text)
        self.assertIn("The contract and the spec always win", text)
        self.assertLess(text.index("first lesson"), text.index("second lesson"))

    def test_a_note_over_the_limit_never_reaches_an_agent(self):
        self.leave_note("long.md", "x\n" * (MAX_NOTE_LINES + 1))
        self.assertEqual(notes(str(self.project)), [])

    def test_the_agent_is_told_where_to_write(self):
        self.assertIn(str(memory_dir(str(self.project))), self.text())


class ReviewNotesTest(MemoryTestCase):
    def test_the_person_marks_each_unreviewed_note(self):
        self.leave_note("a.md", mtime=1)
        self.leave_note("b.md", mtime=2)
        self.leave_note("c.md", mtime=3)
        answers = iter(["maybe", "r", "d", "s"])
        quietly(cli.review_notes, str(self.project), lambda _: next(answers))
        marks = {n.path.name: n.status for n in notes(str(self.project))}
        self.assertEqual(marks, {"a.md": "reviewed", "b.md": "discarded", "c.md": "unreviewed"})


class ConnectMemoryTest(MemoryTestCase):
    def test_connect_opens_the_memory_folder_and_disconnect_closes_it(self):
        settings = self.project / ".claude" / "settings.local.json"
        quietly(cli.connect, str(self.project))
        directories = json.loads(settings.read_text(encoding="utf-8"))["permissions"]["additionalDirectories"]
        self.assertEqual(directories, [str(memory_dir(str(self.project)))])
        quietly(cli.disconnect, str(self.project))
        self.assertEqual(json.loads(settings.read_text(encoding="utf-8")), {})


class NightMemoryTest(MemoryTestCase):
    def test_the_night_agent_can_reach_the_memory_folder_and_is_told_about_it(self):
        from adapters.claude_code.agent import ClaudeCodeAgent
        from harness.night import Task, build_prompt
        self.activate()
        contract = load_contract(active_contract_path(), NOW)
        command = ClaudeCodeAgent().command(contract)
        self.assertEqual(command[command.index("--add-dir") + 1], str(memory_dir(str(self.project))))
        prompt = build_prompt(Task("t", "specs/t.md"), contract)
        self.assertIn("leave it as a new memory note", prompt)
