"""Tests for checking a product's own approval policies (scripts/check_policy.py): a product
policy that extends the Charter's policy in a pinned copy of ai-hive, its cases.json, the
way it names what it extends, and that with no paths the checker checks this repo as
before. The product is synthetic, in a temporary directory.

Standard library only. Run from the repo root:
  python3 -B -m unittest discover -s hives/rules-hive/tests
"""
import contextlib
import importlib.util
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

HIVE = Path(__file__).resolve().parent.parent
REPO_ROOT = HIVE.parent.parent

spec = importlib.util.spec_from_file_location("check_policy", HIVE / "scripts" / "check_policy.py")
cp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cp)

EXAMPLE = HIVE / "examples" / "lineup-etiquette"
CHARTER = "hives/rules-hive/rules/queen-charter/policy.json"


class ProductPolicies(unittest.TestCase):
    def setUp(self):
        self.product = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.product, ignore_errors=True)
        # The product pins ai-hive at ai-hive/, as a submodule would.
        (self.product / "ai-hive").symlink_to(REPO_ROOT, target_is_directory=True)
        self.dir = self.product / "policies" / "lineup-etiquette"
        self.dir.mkdir(parents=True)
        self.policy = self.dir / "policy.json"
        self.write(extends=f"../../ai-hive/{CHARTER}")
        shutil.copy(EXAMPLE / "cases.json", self.dir / "cases.json")

    def write(self, **changes):
        p = json.loads((EXAMPLE / "policy.json").read_text())
        p.update(changes)
        self.policy.write_text(json.dumps(p, indent=2))

    def check(self, *paths):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = cp.main([str(p) for p in paths or [self.policy]])
        return code, out.getvalue()

    def test_a_product_policy_extending_the_pinned_charter_passes_with_its_cases(self):
        cases = len(json.loads((self.dir / "cases.json").read_text()))
        self.assertEqual(self.check(), (0, f"OK  1 approval policies valid, {cases} cases pass\n"))

    def test_the_charters_rules_apply_to_the_product_policy(self):
        merged = cp.resolve(self.policy)
        charter = cp.resolve(REPO_ROOT / CHARTER)
        self.assertTrue({m["id"] for m in charter["mandates"]} <= {m["id"] for m in merged["mandates"]})

    def test_a_failing_case_in_the_product_fails_the_check(self):
        cases = json.loads((self.dir / "cases.json").read_text())
        cases[0]["decision"] = {"auto": "deny", "human": "deny", "deny": "auto"}[cases[0]["decision"]]
        (self.dir / "cases.json").write_text(json.dumps(cases))
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn(f"FAIL  {self.policy}: case '{cases[0]['name']}': expected {cases[0]['decision']}", out)

    def test_a_product_policy_needs_cases(self):
        (self.dir / "cases.json").unlink()
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("no cases.json beside the policy", out)

    def test_a_product_names_what_it_extends_relative_to_itself(self):
        self.write(extends=CHARTER)
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn(f"extends {CHARTER}: a product's policy names the policy it extends relative to itself", out)

    def test_extending_a_policy_that_isnt_there_fails(self):
        self.write(extends="../../vendor/ai-hive/policy.json")
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("extends ../../vendor/ai-hive/policy.json: no such policy", out)

    def test_a_product_policy_extending_another_product_policy_resolves_the_chain(self):
        base = self.product / "policies" / "lineup-base"
        base.mkdir()
        (base / "policy.json").write_text(json.dumps({
            "policy": "lineup-base", "version": 1, "description": "Lineup's base rules.", "extends": f"../../ai-hive/{CHARTER}",
            "mandates": [{"id": "lineup.base.read", "type": "mandate.action.open.1", "action": "fs.read"}]}))
        self.write(extends="../lineup-base/policy.json")
        self.assertIn("lineup.base.read", {m["id"] for m in cp.resolve(self.policy)["mandates"]})
        self.assertEqual(self.check()[0], 0)
        self.assertEqual(cp.chain(self.policy), [self.policy, base / "policy.json", REPO_ROOT / CHARTER])

    def test_a_chain_that_loops_is_refused(self):
        self.write(extends="./policy.json")
        for follow in (cp.chain, cp.resolve):
            with self.assertRaisesRegex(cp.PolicyError, "extends loops back to itself"):
                follow(self.policy)

    def test_a_missing_path_is_a_usage_error(self):
        with contextlib.redirect_stderr(io.StringIO()) as said, self.assertRaises(SystemExit):
            cp.main([str(self.dir / "nope.json")])
        self.assertIn("no such policy file", said.getvalue())

    def test_with_no_paths_it_checks_this_repos_policies(self):
        repo = sorted(HIVE.glob("rules/*/policy.json")) + sorted(HIVE.glob("examples/*/policy.json"))
        code, out = self.check(*repo)
        self.assertEqual(code, 0)
        with contextlib.redirect_stdout(io.StringIO()) as default:
            self.assertEqual(cp.main([]), 0)
        self.assertEqual(default.getvalue(), out)

    def test_a_policy_in_this_repo_still_names_what_it_extends_from_the_repo_root(self):
        policy = json.loads((EXAMPLE / "policy.json").read_text())
        policy["extends"] = "../../rules/queen-charter/policy.json"
        inside = Path(tempfile.mkdtemp(dir=HIVE / "examples")) / "lineup-etiquette"
        self.addCleanup(shutil.rmtree, inside.parent, ignore_errors=True)
        inside.mkdir()
        (inside / "policy.json").write_text(json.dumps(policy))
        with self.assertRaisesRegex(cp.PolicyError, "must be a path from the repo root, under hives/"):
            cp.resolve(inside / "policy.json")


if __name__ == "__main__":
    unittest.main()
