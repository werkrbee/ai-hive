"""Tests for checking a product's own execution contracts (scripts/validate_contracts.py): the
same schema and vocabulary, fulfilledBy paths relative to the contract, and that with no
paths the validator checks this repo as before. The product is synthetic, in a temporary
directory.

Standard library only. Run from the repo root:
  python3 -B -m unittest discover -s hives/agents-hive/tests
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

spec = importlib.util.spec_from_file_location("validate_contracts", HIVE / "scripts" / "validate_contracts.py")
vc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vc)


class ProductContracts(unittest.TestCase):
    def setUp(self):
        self.product = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.product, ignore_errors=True)
        (self.product / "agents" / "lineup-review").mkdir(parents=True)
        (self.product / "agents" / "lineup-review" / "agent.md").write_text("---\nname: lineup-review\n---\n")
        self.dir = self.product / "contracts" / "lineup-review"
        self.dir.mkdir(parents=True)
        self.contract = self.dir / "contract.json"
        self.write()

    def write(self, **changes):
        c = json.loads((HIVE / "contracts" / "security-review" / "contract.json").read_text())
        c.update({"capability": "lineup-review",
                  "fulfilledBy": [{"kind": "agent", "path": "../../agents/lineup-review"}]}, **changes)
        self.contract.write_text(json.dumps(c, indent=2))

    def check(self, *paths):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = vc.main([str(p) for p in paths or [self.contract]])
        return code, out.getvalue()

    def test_a_product_contract_fulfilled_by_its_own_agent_passes(self):
        self.assertEqual(self.check(), (0, "OK  1 execution contracts valid\n"))

    def test_the_same_vocabulary_holds_for_a_product(self):
        self.write(permissions={"granted": ["vcs.push", "fs.teleport"], "approval": []})
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("'vcs.push' is gated by the Charter; it can only appear under approval", out)
        self.assertIn("unknown permission 'fs.teleport'", out)

    def test_a_product_names_its_fulfilledBy_relative_to_the_contract(self):
        self.write(fulfilledBy=[{"kind": "agent", "path": "hives/agents-hive/agents/security-review"}])
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("a product's fulfilledBy path is relative to its contract, starting ./ or ../", out)

    def test_a_fulfilledBy_that_isnt_there_fails(self):
        self.write(fulfilledBy=[{"kind": "skill", "path": "../../skills/lineup-review"}])
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("fulfilledBy skill not found: ../../skills/lineup-review/SKILL.md", out)

    def test_the_capability_still_matches_its_directory(self):
        self.write(capability="lineup-reviewer")
        self.assertIn("capability 'lineup-reviewer' doesn't match its directory 'lineup-review'", self.check()[1])

    def test_a_missing_path_is_a_usage_error(self):
        with contextlib.redirect_stderr(io.StringIO()) as said, self.assertRaises(SystemExit):
            vc.main([str(self.dir / "nope.json")])
        self.assertIn("no such contract file", said.getvalue())

    def test_with_no_paths_it_checks_this_repos_contracts(self):
        code, out = self.check(*sorted((HIVE / "contracts").glob("*/contract.json")))
        self.assertEqual(code, 0)
        with contextlib.redirect_stdout(io.StringIO()) as default:
            self.assertEqual(vc.main([]), 0)
        self.assertEqual(default.getvalue(), out)


if __name__ == "__main__":
    unittest.main()
