"""Agents never add arrows, long dashes, emojis or typographic quotes to what they write."""

import unittest

from adapters.claude_code.hook import to_action
from adapters.codex.hook import to_actions as codex_actions
from adapters.opencode.hook import to_actions as opencode_actions
from harness.brief import brief
from harness.contract import load_contract
from harness.gate import Action, active_contract_path
from harness.style import added_banned, colon_problem, prose_colons, style_problem
from tests.test_gate import NOW, GateTestCase

ARROW, EM_DASH, EN_DASH, ROCKET, CHECK = "→", "—", "–", "\U0001F680", "✅"
GUILLEMETS, CURLY = "«»", "“”"


class StyleTest(unittest.TestCase):
    def test_banned_characters_are_found(self):
        for char in (ARROW, EM_DASH, EN_DASH, ROCKET, CHECK, "«", "»", "“", "”", "⇒"):
            self.assertEqual(added_banned(f"a {char} b"), [char], f"U+{ord(char):04X}")

    def test_plain_text_passes(self):
        for text in ('He said "yes" - and left -> home.', "it's fine", "café, ñandú, ¿qué?",
                     "├── tree drawing"):
            self.assertIsNone(style_problem(text), text)

    def test_only_what_is_added_counts(self):
        self.assertIsNone(style_problem(f"a {ARROW} c", f"a {ARROW} b"))
        self.assertEqual(added_banned(f"{ARROW} {ARROW}", ARROW), [ARROW])

    def test_the_reason_says_what_to_write_instead(self):
        reason = style_problem(f"x {EM_DASH} y {GUILLEMETS}")
        self.assertIn("U+2014", reason)
        self.assertIn("plain double quotes", reason)


class ProseColonTest(unittest.TestCase):
    def test_label_colons_are_counted(self):
        for text in ("Note: this matters", "**Fast:** it caches", "- Why: because", "We need three things:"):
            self.assertEqual(prose_colons(text), 1, text)

    def test_colons_that_are_not_prose_are_ignored(self):
        text = ("Open https://example.com at 12:30; then run `a: b`.\n"
                "---\nname: my-note\ndescription: one line\n---\n"
                "[docs]: https://example.com\n```ts\nconst a: number = 1\n```")
        self.assertEqual(prose_colons(text), 0)

    def test_one_colon_is_free_and_each_semicolon_buys_another(self):
        self.assertIsNone(colon_problem("Why: because users asked."))
        self.assertIn("may add only 1", colon_problem("Why: because.\nHow: with a cache."))
        self.assertIsNone(colon_problem("Why: because; it was slow.\nHow: with a cache."))

    def test_only_added_colons_count(self):
        old = "A: one.\nB: two.\nC: three."
        self.assertIsNone(colon_problem(old + "\nD: four.", old))
        self.assertIsNotNone(colon_problem(old + "\nD: four.\nE: five.", old))


class GateStyleTest(GateTestCase):
    def setUp(self):
        super().setUp()
        def with_pr(contract):
            contract["authority"]["commands"].append("gh pr create")
            contract["authority"]["effects"].append("git-remote")
        self.activate(with_pr)
        self.file = self.project / "src" / "components" / "A.tsx"

    def edit(self, new, old="x"):
        return Action("write", "Edit", path=str(self.file), text=new, replaced=old)

    def test_an_edit_adding_an_arrow_is_denied(self):
        self.assertDenied(self.edit(f"a {ARROW} b"), "U+2192")

    def test_an_edit_keeping_an_existing_arrow_passes(self):
        self.assertAllowed(self.edit(f"a {ARROW} c", old=f"a {ARROW} b"))

    def test_a_whole_file_is_judged_against_what_it_holds_now(self):
        self.file.write_text(f"// done {CHECK}\n", encoding="utf-8")
        write = lambda text: Action("write", "Write", path=str(self.file), text=text, lines=2)  # noqa: E731
        self.assertAllowed(write(f"// done {CHECK}\nconst a = 1\n"))
        self.assertDenied(write(f"// done {CHECK} {ROCKET}\n"), "U+1F680")

    def test_a_write_the_gate_cannot_see_is_denied(self):
        self.assertDenied(Action("write", "Edit", path=str(self.file)), "can't see the text")

    def test_commit_messages_and_pull_requests_are_checked(self):
        run = lambda command: Action("run", "Bash", command=command, cwd=str(self.project))  # noqa: E731
        self.assertDenied(run(f'git commit -m "feat: add badge {ROCKET}"'), "U+1F680")
        self.assertDenied(run(f'gh pr create --title "feat: x" --body "a {ARROW} b"'), "U+2192")
        self.assertAllowed(run('git commit -m "feat: add badge, with -> arrows"'))

    def test_prose_files_ration_label_colons(self):
        self.activate(lambda c: c["scope"]["write"].append("docs/*"))
        doc, code = self.project / "docs" / "a.md", self.project / "docs" / "a.ts"
        write = lambda path, text: Action("write", "Write", path=str(path), text=text, lines=1)  # noqa: E731
        self.assertDenied(write(doc, "Speed: it caches.\nCost: it is free."), "label: explanation")
        self.assertAllowed(write(doc, "Speed: it caches results."))
        self.assertAllowed(write(doc, "It caches results; that is why it is fast."))
        self.assertAllowed(write(code, "const speed: number = 1"))

    def test_commit_and_pull_request_prose_ration_label_colons(self):
        run = lambda command: Action("run", "Bash", command=command, cwd=str(self.project))  # noqa: E731
        self.assertAllowed(run('git commit -m "feat(ui): add badge"'))
        self.assertAllowed(run("git commit -m 'feat: add badge' -m 'Why: users asked'"))
        self.assertDenied(run("git commit -m 'feat: add badge' -m 'Why: users asked' -m 'How: a flag'"),
                          "label: explanation")
        self.assertDenied(run('git commit -m "feat: add badge\n\nWhy: users asked\nHow: a flag"'), "label: explanation")
        self.assertDenied(run('gh pr create --title "feat: x" --body "Summary: adds x. Tests: pass"'),
                          "label: explanation")
        self.assertAllowed(run('gh pr create --title "feat: x" --body "Adds x; users asked for it."'))

    def test_a_banned_character_does_not_hide_a_scope_denial(self):
        self.assertDenied(Action("write", "Edit", path=str(self.project / "package.json"), text=ARROW, replaced=""),
                          "not in C-0001's writable paths")

    def test_the_brief_states_the_rule(self):
        self.assertIn("never add arrows", brief(load_contract(active_contract_path(), NOW), "", NOW))
        self.assertIn("never add arrows", brief(None, "there is no active contract", NOW))
        self.assertIn("label: explanation", brief(load_contract(active_contract_path(), NOW), "", NOW))


class AdapterTextTest(unittest.TestCase):
    """Every adapter hands the gate the text a write adds and the text it replaces."""

    def test_claude_code(self):
        def action(tool, tool_input):
            return to_action({"tool_name": tool, "tool_input": {"file_path": "a.ts", **tool_input}, "cwd": "/p"})
        edit = action("Edit", {"old_string": "a", "new_string": "b"})
        self.assertEqual((edit.text, edit.replaced), ("b", "a"))
        write = action("Write", {"content": "c"})
        self.assertEqual((write.text, write.replaced), ("c", None))
        multi = action("MultiEdit", {"edits": [{"old_string": "a", "new_string": "b"},
                                               {"old_string": "c", "new_string": "d"}]})
        self.assertEqual((multi.text, multi.replaced), ("b\nd", "a\nc"))
        self.assertIsNone(action("MultiEdit", {"edits": "nonsense"}).text)
        self.assertEqual(action("NotebookEdit", {"notebook_path": "n.ipynb", "new_source": "x"}).text, "x")

    def test_codex_patch(self):
        patch = ("*** Begin Patch\n*** Update File: a.ts\n@@\n context\n-old\n+new\n"
                 "*** Add File: b.ts\n+one\n+two\n*** Delete File: c.ts\n*** End Patch")
        actions = codex_actions({"tool_name": "apply_patch", "tool_input": {"command": patch}, "cwd": "/p"})
        self.assertEqual([(a.text, a.replaced) for a in actions], [("new", "old"), ("one\ntwo", ""), ("", "")])

    def test_opencode(self):
        def action(tool, args):
            return opencode_actions({"tool": tool, "args": {"filePath": "a.ts", **args}, "directory": "/p"})[0]
        edit = action("edit", {"oldString": "a", "newString": "b"})
        self.assertEqual((edit.text, edit.replaced), ("b", "a"))
        self.assertEqual(action("write", {"content": "c"}).text, "c")
        multi = action("multiedit", {"edits": [{"oldString": "a", "newString": "b"}]})
        self.assertEqual((multi.text, multi.replaced), ("b", "a"))


if __name__ == "__main__":
    unittest.main()
