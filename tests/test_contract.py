import copy
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from harness.contract import ContractError, load_contract, parse_contract, validate

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
NOW = datetime(2030, 1, 7, 6, 0, tzinfo=timezone.utc)  # before both example windows


def day_contract():
    return json.loads((EXAMPLES / "contract-day.json").read_text(encoding="utf-8"))


def errors_for(change, base=day_contract):
    data = copy.deepcopy(base())
    change(data)
    return validate(data, now=NOW)


class ExampleContractsTest(unittest.TestCase):
    def test_examples_are_valid(self):
        for name in ("contract-day.json", "contract-night.json"):
            with self.subTest(name):
                contract = load_contract(EXAMPLES / name, now=NOW)
                self.assertTrue(contract.id.startswith("C-"))

    def test_parsed_contract_has_typed_fields(self):
        contract = parse_contract(day_contract(), now=NOW)
        self.assertIn("write", contract.authority.effects)
        self.assertEqual(contract.limits.max_effects, 200)
        self.assertEqual(contract.postconditions[0].id, "tests-pass")


class StructureTest(unittest.TestCase):
    def test_missing_field(self):
        errors = errors_for(lambda c: c.pop("purpose"))
        self.assertTrue(any("missing 'purpose'" in e for e in errors))

    def test_unknown_field_is_rejected_not_ignored(self):
        errors = errors_for(lambda c: c["authority"].update(efects=["publish"]))
        self.assertTrue(any("unknown field 'efects'" in e for e in errors))

    def test_unknown_effect(self):
        errors = errors_for(lambda c: c["authority"]["effects"].append("delete-production"))
        self.assertTrue(any("'delete-production' is not an effect" in e for e in errors))

    def test_all_errors_are_reported_at_once(self):
        def break_many(c):
            c["mode"] = "weekend"
            c["version"] = 0
            c["limits"]["max_effects"] = -5
        self.assertGreaterEqual(len(errors_for(break_many)), 3)

    def test_invalid_json_file(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            f.write('{"id": "C-0001",}')
        with self.assertRaises(ContractError) as ctx:
            load_contract(f.name, now=NOW)
        Path(f.name).unlink()
        self.assertIn("not valid JSON", ctx.exception.errors[0])


class ScopeTest(unittest.TestCase):
    def test_paths_must_stay_inside_the_root(self):
        errors = errors_for(lambda c: c["scope"]["write"].append("../redcheck-backend/*"))
        self.assertTrue(any("must not contain '..'" in e for e in errors))

    def test_same_path_writable_and_forbidden_is_ambiguous(self):
        errors = errors_for(lambda c: c["scope"]["forbidden"].append("src/utils/*"))
        self.assertTrue(any("both writable and forbidden" in e for e in errors))

    def test_spec_cannot_be_forbidden(self):
        errors = errors_for(lambda c: c["scope"]["forbidden"].append("specs/*"))
        self.assertTrue(any("could not even read its own spec" in e for e in errors))

    def test_write_paths_need_the_write_effect(self):
        errors = errors_for(lambda c: c["authority"]["effects"].remove("write"))
        self.assertTrue(any("'write' is not in authority.effects" in e for e in errors))


class AuthorityTest(unittest.TestCase):
    def test_compound_commands_are_rejected(self):
        errors = errors_for(lambda c: c["authority"]["commands"].append("npm run test; rm -rf src"))
        self.assertTrue(any("shell operators" in e for e in errors))

    def test_git_commands_need_git_local(self):
        def drop_git(c):
            c["authority"]["effects"].remove("git-local")
        errors = errors_for(drop_git)
        self.assertTrue(any("needs the 'git-local' effect" in e for e in errors))

    def test_git_push_needs_git_remote(self):
        errors = errors_for(lambda c: c["authority"]["commands"].append("git push"))
        self.assertTrue(any("needs the 'git-remote' effect" in e for e in errors))

    def test_gh_needs_git_remote(self):
        errors = errors_for(lambda c: c["authority"]["commands"].append("gh pr create"))
        self.assertTrue(any("'gh pr create' needs the 'git-remote' effect" in e for e in errors))


class LimitsTest(unittest.TestCase):
    def test_date_without_timezone_is_ambiguous(self):
        errors = errors_for(lambda c: c["limits"].update(expires_at="2030-01-07T20:00:00"))
        self.assertTrue(any("has no timezone" in e for e in errors))

    def test_expired_contract(self):
        late = datetime(2031, 1, 1, tzinfo=timezone.utc)
        errors = validate(day_contract(), now=late)
        self.assertTrue(any("the contract expired" in e for e in errors))

    def test_expiry_before_start(self):
        errors = errors_for(lambda c: c["limits"].update(expires_at="2030-01-07T08:00:00+01:00"))
        self.assertTrue(any("expires_at must be later than starts_at" in e for e in errors))


class NightModeTest(unittest.TestCase):
    def night(self):
        return json.loads((EXAMPLES / "contract-night.json").read_text(encoding="utf-8"))

    def test_night_contract_may_push_its_branches_but_never_main(self):
        def add_push(c, *extra):
            c["authority"]["effects"] += ["git-remote", *extra]
            c["authority"]["commands"].append("git push")
        self.assertEqual(errors_for(add_push, base=self.night), [])
        errors = errors_for(lambda c: add_push(c, "push-main"), base=self.night)
        self.assertTrue(any("'push-main' effect is not allowed while nobody is watching" in e for e in errors))

    def test_push_main_needs_the_push_command(self):
        errors = errors_for(lambda c: c["authority"]["effects"].extend(["git-remote", "push-main"]))
        self.assertTrue(any("'push-main' but 'git push' is not a command" in e for e in errors))

    def test_night_contract_cannot_last_all_day(self):
        errors = errors_for(lambda c: c["limits"].update(expires_at="2030-01-08T20:00:00+01:00"), base=self.night)
        self.assertTrue(any("more than 12:00:00" in e for e in errors))

    def test_night_contract_cannot_write_agent_instructions(self):
        for pattern in ("CLAUDE.md", "*", "*.md", ".claude/*"):
            with self.subTest(pattern):
                errors = errors_for(lambda c: c["scope"]["write"].append(pattern), base=self.night)
                self.assertTrue(any("covers agent instructions" in e for e in errors), errors)

    def test_day_contract_may_write_agent_instructions(self):
        self.assertEqual(errors_for(lambda c: c["scope"]["write"].append("CLAUDE.md")), [])

    def test_the_same_push_is_fine_in_a_day_contract(self):
        def add_push(c):
            c["authority"]["effects"].append("git-remote")
            c["authority"]["commands"].append("git push")
        self.assertEqual(errors_for(add_push), [])


class PostconditionsTest(unittest.TestCase):
    def test_at_least_one_postcondition(self):
        errors = errors_for(lambda c: c.update(postconditions=[]))
        self.assertTrue(any("non-empty list" in e for e in errors))

    def test_unsupported_expectation(self):
        errors = errors_for(lambda c: c["postconditions"][0].update(expect="looks good"))
        self.assertTrue(any("'looks good' is not supported" in e for e in errors))


if __name__ == "__main__":
    unittest.main()
