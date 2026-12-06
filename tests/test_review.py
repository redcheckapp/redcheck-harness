"""The morning review: a person merges, deletes or skips each night branch."""

import contextlib
import io
import json

from harness import __main__ as cli
from tests.test_night import NightTestCase, git


class ReviewTest(NightTestCase):
    def run_night(self, task_ids):
        run = self.night(task_ids)
        run.run()
        return run

    def review(self, answers, night=None, interactive=True):
        answers = iter(answers)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = cli.review(night, interactive=interactive, ask=lambda _: next(answers))
        return code, out.getvalue()

    def branches(self):
        return git(self.root, "branch", "--format=%(refname:short)").splitlines()

    def decisions(self, run):
        return {t: r.get("review", {}).get("decision") for t, r in self.tasks(run).items()}

    def test_it_needs_a_person(self):
        self.run_night(["good"])
        code, out = self.review([], interactive=False)
        self.assertEqual(code, 1)
        self.assertIn("interactive terminal", out)

    def test_merge_delete_and_skip(self):
        run = self.run_night(["good", "bad", "second"])
        code, out = self.review(["m", "d", "s"])
        self.assertEqual(code, 0, out)
        self.assertIn("good.txt", out)  # the diff stat is shown
        self.assertEqual(self.decisions(run), {"good": "merged", "bad": "deleted", "second": None})
        self.assertTrue((self.root / "good.txt").exists())  # merged into main
        self.assertFalse((self.root / "broken.txt").exists())
        self.assertEqual([b for b in self.branches() if "night" in b], [self.tasks(run)["second"]["branch"]])
        self.assertEqual(git(self.root, "branch", "--show-current"), "main")
        self.assertIn("Nothing was pushed", out)

    def test_a_second_review_only_asks_about_what_is_left(self):
        run = self.run_night(["good", "second"])
        self.review(["s", "m"])
        code, out = self.review(["m"])
        self.assertEqual(code, 0, out)
        self.assertIn("[1/1] good", out)
        self.assertEqual(self.decisions(run), {"good": "merged", "second": "merged"})

    def test_unknown_answers_are_asked_again(self):
        run = self.run_night(["good"])
        self.review(["yes", "merge", "d"])
        self.assertEqual(self.decisions(run), {"good": "deleted"})

    def test_a_conflict_is_aborted_and_the_branch_kept(self):
        run = self.night(["good", "second"])
        run.run()
        # Make 'second' touch the same file as 'good', differently.
        branch = self.tasks(run)["second"]["branch"]
        git(self.root, "switch", "-q", branch)
        (self.root / "good.txt").write_text("other", encoding="utf-8")
        git(self.root, "add", "good.txt")
        git(self.root, "commit", "-q", "-m", "clash")
        git(self.root, "switch", "-q", "main")
        code, out = self.review(["m", "m"])
        self.assertIn("merge aborted", out)
        self.assertEqual(self.decisions(run), {"good": "merged", "second": None})
        self.assertIn(branch, self.branches())
        self.assertEqual(git(self.root, "status", "--porcelain"), "")

    def test_a_dirty_repo_is_refused(self):
        run = self.run_night(["good"])
        (self.root / "wip.txt").write_text("mine", encoding="utf-8")
        code, out = self.review(["m"])
        self.assertEqual(code, 1)
        self.assertIn("uncommitted changes", out)
        self.assertEqual(self.decisions(run), {"good": None})

    def test_an_unfinished_night_is_refused(self):
        run = self.run_night(["good"])
        state = json.loads(run.state_path.read_text(encoding="utf-8"))
        state["finished"] = None
        run.state_path.write_text(json.dumps(state), encoding="utf-8")
        code, out = self.review(["m"])
        self.assertEqual(code, 1)
        self.assertIn("hasn't finished", out)

    def test_a_branch_deleted_by_hand_is_not_asked_about(self):
        run = self.run_night(["good"])
        git(self.root, "branch", "-D", self.tasks(run)["good"]["branch"])
        code, out = self.review([])
        self.assertIn("Nothing left to review", out)
        self.assertEqual(self.decisions(run), {"good": "gone"})
