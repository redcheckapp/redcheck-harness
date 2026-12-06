"""Specs: their format, the contract's binding to them, and drafts written from them."""

import contextlib
import io
import json
import subprocess
from datetime import datetime, timezone

from harness import __main__ as cli
from harness.contract import load_contract, validate
from harness.draft import make_draft, next_id, window
from harness.gate import active_contract_path, drafts_dir
from harness.night import NightError
from harness.spec import load_spec, parse_spec
from tests.specs import bind, spec_text
from tests.test_gate import NOW, REPO, GateTestCase
from tests.test_night import NightTestCase


def quietly(function, *args, **kwargs):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = function(*args, **kwargs)
    return code, out.getvalue()


class SpecFormatTest(GateTestCase):
    def test_a_real_spec_is_valid(self):
        title, criteria, errors = parse_spec(spec_text(criteria=(("tests-pass", "npm run test"),
                                                                 ("lint-clean", "npm run lint"))))
        self.assertEqual(errors, [])
        self.assertEqual(title, "Spec: a test task")
        self.assertEqual([(c.id, c.command) for c in criteria],
                         [("tests-pass", "npm run test"), ("lint-clean", "npm run lint")])

    def test_every_problem_is_listed(self):
        _, _, errors = parse_spec("no title\n\n## Context\n\n## Requirements\nDo it.\n")
        joined = "\n".join(errors)
        self.assertIn("'# ' heading", joined)
        self.assertIn("'## Context' is empty", joined)
        self.assertIn("missing section '## Acceptance criteria'", joined)
        self.assertIn("missing section '## Out of scope'", joined)

    def test_criteria_must_be_plain_commands_that_exit_0(self):
        text = spec_text().replace("| tests-pass | It works | `true` exits 0 |",
                                   "| tests-pass | It works | `npm test; rm -rf x` exits 0 |\n"
                                   "| Bad Id | It works | `true` exits 0 |\n"
                                   "| vague | It works | run the tests |\n"
                                   "| vague | It works | `true` exits 0 |")
        _, criteria, errors = parse_spec(text)
        joined = "\n".join(errors)
        self.assertIn("shell operators", joined)
        self.assertIn("'Bad Id' must be lowercase", joined)
        self.assertIn("How must be exactly", joined)
        self.assertIn("'vague' is repeated", joined)
        self.assertEqual(criteria, [])

    def test_the_header_must_be_id_check_how(self):
        _, _, errors = parse_spec(spec_text().replace("| Id | Check | How |", "| Name | What | Command |"))
        self.assertIn("header must be | Id | Check | How |", "\n".join(errors))


class ContractSpecRulesTest(GateTestCase):
    def example(self):
        data = json.loads((REPO / "examples" / "contract-day.json").read_text(encoding="utf-8"))
        data["scope"]["root"] = str(self.project)
        return data

    def test_the_spec_can_never_be_writable(self):
        data = self.example()
        data["scope"]["write"].append("specs/*")
        self.assertIn("could rewrite its own acceptance criteria", "\n".join(validate(data, NOW)))

    def test_the_hash_is_required_and_must_look_like_one(self):
        data = self.example()
        data["spec_sha256"] = "abc"
        self.assertIn("spec_sha256: must be the spec's SHA-256", "\n".join(validate(data, NOW)))
        del data["spec_sha256"]
        self.assertIn("missing 'spec_sha256'", "\n".join(validate(data, NOW)))


class BindingTest(GateTestCase):
    def contract_file(self, change=None):
        data = json.loads((REPO / "examples" / "contract-day.json").read_text(encoding="utf-8"))
        data["scope"]["root"] = str(self.project)
        data["limits"]["starts_at"] = "2020-01-01T00:00:00+00:00"
        data["postconditions"] = [{"id": "ok", "command": "true", "expect": "exit 0"}]
        bind(data, self.project)
        if change:
            change(data)
        path = self.home / "C-0001.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def spec_path(self):
        return self.project / "specs" / "routine-row-overflow.md"

    def test_a_changed_spec_is_not_activated(self):
        path = self.contract_file()
        self.spec_path().write_text(spec_text(title="Spec: something else"), encoding="utf-8")
        code, out = quietly(cli.activate, str(path), interactive=True, ask=lambda _: "C-0001")
        self.assertEqual(code, 1)
        self.assertIn("changed after C-0001 v1 was written", out)
        self.assertFalse(active_contract_path().exists())

    def test_a_criterion_missing_from_the_postconditions_is_not_activated(self):
        path = self.contract_file(lambda d: d["postconditions"].__setitem__(0, {
            "id": "ok", "command": "false", "expect": "exit 0"}))
        code, out = quietly(cli.activate, str(path), interactive=True, ask=lambda _: "C-0001")
        self.assertEqual(code, 1)
        self.assertIn("acceptance criterion 'ok' (`true`) is not a postcondition", out)

    def test_check_refuses_if_the_spec_changed_after_activation(self):
        path = self.contract_file()
        self.assertEqual(quietly(cli.activate, str(path), interactive=True, ask=lambda _: "C-0001")[0], 0)
        self.spec_path().write_text(spec_text(title="Spec: moved goalposts"), encoding="utf-8")
        code, out = quietly(cli.check)
        self.assertEqual(code, 1)
        self.assertIn("Not checking", out)
        self.assertNotIn("PASS", out)


class NightSpecTest(NightTestCase):
    def test_a_task_spec_that_is_invalid_stops_the_night(self):
        (self.root / "specs" / "second.md").write_text("# second\n", encoding="utf-8")
        subprocess.run(["git", "commit", "-qam", "break a spec"], cwd=self.root, check=True)
        with self.assertRaises(NightError) as caught:
            self.night(["good", "second"]).run()
        self.assertIn("task second, spec specs/second.md: missing section", str(caught.exception))
        self.assertEqual(self.agent.prompts, [])


class DraftTest(GateTestCase):
    def setUp(self):
        super().setUp()
        subprocess.run(["git", "init", "-q"], cwd=self.project, check=True)
        self.spec = self.project / "specs" / "feedback-tests.md"
        self.spec.parent.mkdir()
        self.spec.write_text(spec_text(title="Spec: tests for feedback.ts",
                                       criteria=(("tests-pass", "npm run test"), ("lint-clean", "npm run lint"))),
                             encoding="utf-8")

    def test_the_draft_comes_from_the_spec_and_waits_for_a_person(self):
        code, out = quietly(cli.draft, str(self.spec), "night")
        self.assertEqual(code, 0, out)
        path = drafts_dir() / "C-0001.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["purpose"], "tests for feedback.ts")
        self.assertEqual(data["spec"], "specs/feedback-tests.md")
        self.assertEqual(data["spec_sha256"], load_spec(self.spec).sha256)
        self.assertEqual(data["mode"], "night")
        self.assertEqual([p["id"] for p in data["postconditions"]], ["tests-pass", "lint-clean"])
        self.assertIn("npm run lint", data["authority"]["commands"])
        # Not valid until a person says where the agent may write.
        self.assertIn("scope.write is empty", "\n".join(validate(data)))
        data["scope"]["write"] = ["src/utils/*.test.ts"]
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(load_contract(path).postconditions[1].command, "npm run lint")

    def test_ids_never_repeat(self):
        drafts_dir().mkdir(parents=True)
        (drafts_dir() / "C-0007.json").write_text("{}", encoding="utf-8")
        (drafts_dir() / "C-0003-v2.json").write_text("{}", encoding="utf-8")
        self.assertEqual(next_id(), "C-0008")

    def test_an_invalid_spec_gets_no_draft(self):
        self.spec.write_text("# nothing else\n", encoding="utf-8")
        code, out = quietly(cli.draft, str(self.spec))
        self.assertEqual(code, 1)
        self.assertIn("missing section", out)
        self.assertFalse(drafts_dir().exists())

    def test_night_window(self):
        evening = datetime(2030, 1, 7, 18, 0, tzinfo=timezone.utc).astimezone()
        starts, expires = window("night", evening)
        self.assertEqual(starts.hour, 23)
        self.assertEqual((expires - starts).total_seconds(), 8 * 3600)

    def test_draft_needs_a_valid_spec_object(self):
        data = make_draft(load_spec(self.spec), self.project, "specs/feedback-tests.md", "day", NOW, "C-0042")
        self.assertEqual(data["id"], "C-0042")
        self.assertEqual(data["scope"]["write"], [])
