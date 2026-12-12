"""Tests for check_pack.py, the one checker for a pack's structure and the names it uses.
Each test writes a pack into a temporary packs/ directory and checks it against the real
hives and harness registry. Nothing is installed.

Standard library only. Run from the repo root:
  python3 -B -m unittest discover -s hives/plugins-hive/tests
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
HIVES = HIVE.parent

spec = importlib.util.spec_from_file_location("check_pack", HIVE / "scripts" / "check_pack.py")
cp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cp)

CORE = json.loads((HIVE / "packs" / "werkrbee-core" / "pack.json").read_text())


class CheckPack(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)

    def check(self, **changes):
        pack = dict(CORE, **changes)
        for k in [k for k, v in changes.items() if v is None]:
            del pack[k]
        path = self.tmp / "packs" / pack.get("name", "werkrbee-core") / "pack.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(pack))
        return cp.check(path, HIVES)

    def test_werkrbee_core_is_valid(self):
        self.assertEqual(cp.check(HIVE / "packs" / "werkrbee-core" / "pack.json"), [])
        self.assertEqual(self.check(), [])

    def test_the_schema_describes_every_field_a_pack_uses(self):
        props = set(cp.SCHEMA["properties"]) - {"$schema"}
        self.assertEqual(props, {"name", "description", "version", "harnesses", "skills", "rules",
                                 "mcp", "agents", "knowledge", "workflows"})
        self.assertIs(cp.SCHEMA["additionalProperties"], False)

    def test_an_unknown_field_is_refused(self):
        self.assertIn("skils isn't a pack field", self.check(skils=["barry"])[0])

    def test_wrong_types_and_missing_fields_are_refused(self):
        self.assertTrue(any("knowledge must be a boolean" in e for e in self.check(knowledge="yes")))
        self.assertTrue(any("workflows must be an array" in e for e in self.check(workflows="word-count")))
        self.assertIn("version is required", self.check(version=None))
        self.assertTrue(any("doesn't match" in e for e in self.check(version="1.0")))
        self.assertIn("skills names something twice", self.check(skills=["barry", "barry"]))

    def test_each_named_artifact_must_exist_in_its_hive(self):
        cases = {"skills": "no-such-skill", "rules": "no-such-rules", "agents": "no-such-agent",
                 "workflows": "no-such-plan", "mcp": "no-such-server"}
        for field, name in cases.items():
            errs = self.check(**{field: [name]})
            self.assertTrue(any(f"{field}: {name} isn't" in e for e in errs), (field, errs))

    def test_real_names_in_every_hive_pass(self):
        self.assertEqual(self.check(workflows=["word-count"], mcp=["git"]), [])

    def test_each_harness_must_be_in_the_registry(self):
        self.assertIn("harnesses: no-such-harness isn't in harnesses.json",
                      self.check(harnesses=["claude-code", "no-such-harness"]))

    def test_a_former_harness_id_is_refused_with_its_current_id(self):
        # Refused, not rewritten: what a pack names is a reviewed edit, and a rename renews no approval.
        self.assertIn("harnesses: cursor is now grok-build; name grok-build instead",
                      self.check(harnesses=["claude-code", "cursor"]))

    def test_artifacts_need_a_harness(self):
        errs = self.check(harnesses=[])
        self.assertTrue(any("harnesses is empty" in e for e in errs))
        self.assertEqual(self.check(harnesses=[], skills=None, rules=None, mcp=None, agents=None), [])

    def test_name_must_be_its_directory(self):
        path = self.tmp / "packs" / "other" / "pack.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(CORE))
        self.assertIn("name 'werkrbee-core' isn't its directory, 'other'", cp.check(path, HIVES))

    def test_a_missing_registry_is_reported(self):
        path = HIVE / "packs" / "werkrbee-core" / "pack.json"
        errs = cp.check(path, HIVES, registry=self.tmp / "harnesses.json")
        self.assertTrue(any("harness registry isn't" in e for e in errs))

    def test_a_pass_says_what_it_doesnt_establish(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cp.main([]), 0)
        for words in ("internal structure only", "Agent Plugins conformance", "client behavior",
                      "install scope", "approval"):
            self.assertIn(words, out.getvalue())


if __name__ == "__main__":
    unittest.main()
