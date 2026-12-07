"""Pushing: agents publish their own branches; main only for a hotfix the harness checked."""

import subprocess
from datetime import datetime, timezone

from harness import __main__ as cli
from harness.brief import brief
from harness.checks import run_postconditions
from harness.contract import load_contract
from harness.draft import make_draft
from harness.gate import Action, active_contract_path
from harness.spec import load_spec
from tests.specs import write_spec
from tests.test_gate import NOW, GateTestCase
from tests.test_sprint import quietly

NIGHT = datetime(2030, 1, 7, 22, 30, tzinfo=timezone.utc)  # inside the night example's window
CHECKS = [{"id": "tests-pass", "command": "true", "expect": "exit 0"}]


class PushTestCase(GateTestCase):
    """A project with a real remote: a bare repo it was cloned against, main pushed."""

    def setUp(self):
        super().setUp()
        self.remote = self.project.parent / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.remote)], check=True)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "agent@example.com")
        self.git("config", "user.name", "Agent")
        self.commit("tests/test_a.py", "assert True\n")
        self.git("remote", "add", "origin", str(self.remote))
        self.git("push", "-q", "-u", "origin", "main")
        self.git("remote", "set-head", "origin", "main")
        self.git("tag", "v1")

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.project, check=True, capture_output=True, text=True).stdout

    def commit(self, relative, text):
        path = self.project / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        self.git("add", relative)
        self.git("commit", "-q", "-m", f"fix: {relative}")

    def grant(self, *effects, example="contract-day.json"):
        def change(data):
            data["authority"]["effects"] += ["git-remote", *effects]
            data["authority"]["commands"].append("git push")
            data["postconditions"] = CHECKS
        self.activate(change, example)

    def push(self, arguments):
        return Action("run", "Bash", command=f"git push {arguments}", cwd=str(self.project))


class BranchPushTest(PushTestCase):
    def setUp(self):
        super().setUp()
        self.grant()
        self.git("switch", "-q", "-c", "feat/badge")

    def test_an_agent_publishes_its_own_branch(self):
        self.assertAllowed(self.push("-u origin feat/badge"))
        self.assertAllowed(self.push("origin feat/badge"))

    def test_only_the_one_plain_form(self):
        for arguments, reason in (("--force origin feat/badge", "exactly this form"),
                                  ("-f origin feat/badge", "exactly this form"),
                                  ("--delete origin feat/badge", "exactly this form"),
                                  ("--tags origin", "exactly this form"),
                                  ("", "exactly this form"),
                                  ("origin feat/badge:main", "not a plain branch name"),
                                  ("origin +feat/badge", "not a plain branch name"),
                                  ("origin HEAD", "not a plain branch name"),
                                  ("origin v1", "not a local branch"),
                                  (f"{self.remote} feat/badge", "not one of this repo's remotes")):
            with self.subTest(arguments):
                self.assertDenied(self.push(arguments), reason)

    def test_never_the_main_line_without_a_hotfix_contract(self):
        self.assertDenied(self.push("-u origin main"), "does not grant 'push-main'")
        self.git("branch", "-q", "trunk")
        self.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
        self.assertDenied(self.push("origin trunk"), "main line")

    def test_a_branch_that_tracks_another_could_land_there(self):
        self.git("branch", "-q", "-u", "origin/main", "feat/badge")
        self.assertDenied(self.push("origin feat/badge"), "tracks 'refs/heads/main'")

    def test_the_brief_says_how_to_push(self):
        text = brief(load_contract(active_contract_path(), NOW), "", NOW)
        self.assertIn("git push -u origin <branch>", text)
        self.assertNotIn("You may not push", text)
        self.assertNotIn("hotfix contract", text)


class NightPushTest(PushTestCase):
    def test_at_night_only_agent_branches(self):
        self.grant(example="contract-night.json")
        self.git("branch", "-q", "agent/night-2030-01-07-t1")
        self.git("branch", "-q", "feat/badge")
        self.assertAllowed(self.push("-u origin agent/night-2030-01-07-t1"), NIGHT)
        self.assertDenied(self.push("origin feat/badge"), "only their own branches", NIGHT)
        self.assertDenied(self.push("origin main"), "only their own branches", NIGHT)


class HotfixTest(PushTestCase):
    def setUp(self):
        super().setUp()
        self.grant("push-main")
        self.commit("src/fix.py", "fixed = True\n")

    def contract(self):
        return load_contract(active_contract_path(), NOW)

    def test_main_only_after_the_harness_checked_that_commit(self):
        self.assertDenied(self.push("origin main"), "python3 -m harness check")
        run_postconditions(self.contract(), NOW)
        self.assertAllowed(self.push("origin main"))
        self.commit("src/more.py", "more = True\n")
        self.assertDenied(self.push("origin main"), "Not yet passed on it: tests-pass")

    def test_a_check_on_a_dirty_tree_proves_nothing(self):
        (self.project / "src" / "fix.py").write_text("broken\n", encoding="utf-8")
        run_postconditions(self.contract(), NOW)
        self.assertDenied(self.push("origin main"), "python3 -m harness check")

    def test_a_failing_check_proves_nothing(self):
        def failing(data):
            data["authority"]["effects"] += ["git-remote", "push-main"]
            data["authority"]["commands"].append("git push")
            data["postconditions"] = [{"id": "tests-pass", "command": "false", "expect": "exit 0"}]
        self.activate(failing)
        run_postconditions(self.contract(), NOW)
        self.assertDenied(self.push("origin main"), "tests-pass")

    def test_existing_tests_may_not_change_new_ones_may_be_added(self):
        self.commit("tests/test_b.py", "assert True\n")
        run_postconditions(self.contract(), NOW)
        self.assertAllowed(self.push("origin main"))
        self.commit("tests/test_a.py", "pass  # weakened\n")
        run_postconditions(self.contract(), NOW)
        self.assertDenied(self.push("origin main"), "tests/test_a.py")

    def test_never_a_force(self):
        self.git("reset", "-q", "--hard", "HEAD~1")
        self.git("commit", "-q", "--amend", "-m", "fix: rewritten")
        run_postconditions(self.contract(), NOW)
        self.assertDenied(self.push("origin main"), "would need a force")

    def test_the_brief_explains_the_hotfix(self):
        text = brief(self.contract(), "", NOW)
        self.assertIn("This is a hotfix contract", text)
        self.assertIn("python3 -m harness check", text)

    def test_the_agent_may_run_check(self):
        from harness.state import HARNESS_CODE
        self.assertAllowed(Action("run", "Bash", command="python3 -m harness check", cwd=str(HARNESS_CODE)))


class PullRequestTest(PushTestCase):
    def setUp(self):
        super().setUp()
        def change(data):
            data["authority"]["effects"].append("git-remote")
            data["authority"]["commands"] += ["git push", "gh pr create"]
        self.activate(change)
        (self.project / ".env").write_text("TOKEN=x", encoding="utf-8")

    def pr(self, arguments):
        return Action("run", "Bash", command=f"gh pr create {arguments}", cwd=str(self.project))

    def test_an_agent_opens_a_pull_request_from_its_branch(self):
        self.assertAllowed(self.pr('--title "feat: badge" --body "Adds the badge."'))
        self.assertAllowed(self.pr('--base main --title "fix: x" --body "Why."'))

    def test_only_on_this_repo_from_this_branch(self):
        for arguments in ("--repo other/repo --title t --body b", "-R other/repo --title t --body b",
                          "--repo=other/repo --title t", "--head someone:main --title t", "-H feat/x --title t"):
            with self.subTest(arguments):
                self.assertDenied(self.pr(arguments), "another repo or branch")

    def test_the_body_cannot_come_from_a_secret(self):
        self.assertDenied(self.pr("--title t --body-file .env"), "looks like a secret")

    def test_the_brief_says_how(self):
        text = brief(load_contract(active_contract_path(), NOW), "", NOW)
        self.assertIn("gh pr create --title", text)
        self.assertIn("Never merge it", text)


class DraftPushTest(PushTestCase):
    def test_drafts_let_agents_push_and_hotfix_drafts_push_main(self):
        write_spec(self.project, "specs/hotfix.md")
        spec = load_spec(self.project / "specs" / "hotfix.md")
        day = make_draft(spec, self.project, "specs/hotfix.md", "day", NOW, "C-0001")
        self.assertIn("git push", day["authority"]["commands"])
        self.assertIn("gh pr create", day["authority"]["commands"])
        self.assertEqual(day["scope"]["forbidden"][0], ".env")
        self.assertIn("git-remote", day["authority"]["effects"])
        self.assertNotIn("push-main", day["authority"]["effects"])
        hotfix = make_draft(spec, self.project, "specs/hotfix.md", "hotfix", NOW, "C-0002")
        self.assertEqual(hotfix["mode"], "day")
        self.assertIn("push-main", hotfix["authority"]["effects"])

    def test_the_cli_accepts_hotfix(self):
        write_spec(self.project, "specs/hotfix.md")
        code, out = quietly(cli.draft, str(self.project / "specs" / "hotfix.md"), "hotfix")
        self.assertEqual(code, 0, out)
        self.assertIn("whole test suite", out)
