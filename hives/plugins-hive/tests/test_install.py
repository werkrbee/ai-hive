"""Tests for installing a pack's knowledge and workflows (scripts/install.py): a pack that
names knowledge starts the product's knowledge/ from knowledge-hive's template, a pack that
names workflows places those plans, a second install overwrites nothing, and a bad
manifest is refused. Each test installs into a temporary product directory.

Standard library only. Run from the repo root:
  python3 -B -m unittest discover -s hives/plugins-hive/tests
"""
import contextlib
import importlib.util
import io
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HIVE = Path(__file__).resolve().parent.parent
HIVES = HIVE.parent

spec = importlib.util.spec_from_file_location("plugins_install", HIVE / "scripts" / "install.py")
pi = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pi)
import package_approval as pa  # noqa: E402  (install.py put its scripts on the path)

TEMPLATE = HIVES / "knowledge-hive" / "templates" / "knowledge"
WORKFLOWS = HIVES / "workflows-hive" / "workflows"
REAL_RUN = subprocess.run


def files(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


class PackInstall(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.product = self.tmp / "product"
        self.product.mkdir()

    def install(self, pack, *extra):
        """Install a pack with only the given fields, as packs/demo/pack.json. Knowledge and plans
        go into the project, so the install names an approval; the check itself is passed over
        here, and test_install_scope's Gate tests it."""
        (self.tmp / "packs" / "demo").mkdir(parents=True, exist_ok=True)
        base = {"name": "demo", "description": "A test pack.", "version": "1.0.0", "harnesses": ["claude-code"]}
        (self.tmp / "packs" / "demo" / "pack.json").write_text(json.dumps(dict(base, **pack)))
        said = []

        def run(cmd, check):
            """Each hive's installer, with its output kept for the test."""
            done = REAL_RUN(cmd, check=False, capture_output=True, text=True)
            said.append(done.stdout + done.stderr)
            if check and done.returncode:
                raise subprocess.CalledProcessError(done.returncode, cmd)

        with mock.patch.object(pi, "REPO_ROOT", self.tmp), mock.patch.object(pi.subprocess, "run", run), \
                mock.patch.object(pa, "install_holds", return_value=[]), \
                contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            try:
                pi.main(["demo", "--dir", str(self.product), "--hives-dir", str(HIVES), "--harness", "claude-code",
                         "--use", "Starting the product", "--audience", "proj_t", *extra])
                code = 0
            except SystemExit as e:
                code = e.code
        return code, out.getvalue() + err.getvalue() + "".join(said)

    def test_a_pack_naming_knowledge_starts_the_products_knowledge_from_the_template(self):
        code, out = self.install({"knowledge": True})
        self.assertEqual(code, 0, out)
        self.assertEqual(files(self.product / "knowledge"), files(TEMPLATE))
        self.assertIn("knowledge-hive/scripts/install.py", out)

    def test_a_pack_naming_workflows_places_those_plans(self):
        code, out = self.install({"workflows": ["word-count", "approved-word-count"]})
        self.assertEqual(code, 0, out)
        self.assertEqual(sorted(files(self.product / "workflows")),
                         ["approved-word-count/workflow.json", "word-count/workflow.json"])
        self.assertEqual((self.product / "workflows" / "word-count" / "workflow.json").read_bytes(),
                         (WORKFLOWS / "word-count" / "workflow.json").read_bytes())

    def test_a_second_install_overwrites_nothing(self):
        (self.product / "knowledge").mkdir()
        (self.product / "knowledge" / "STATE.md").write_text("the product's own state\n")
        (self.product / "workflows" / "word-count").mkdir(parents=True)
        (self.product / "workflows" / "word-count" / "workflow.json").write_text("{}\n")
        before = files(self.product)
        code, out = self.install({"knowledge": True, "workflows": ["word-count"]})
        self.assertEqual(code, 0, out)
        self.assertEqual(files(self.product), before)
        self.assertIn("knowledge/ is never overwritten", out)
        self.assertIn("plans are never overwritten", out)

    def test_a_dry_run_writes_nothing_and_lists_what_it_would(self):
        code, out = self.install({"knowledge": True, "workflows": ["word-count"]}, "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertEqual(files(self.product), {})
        self.assertIn("[dry-run] write", out)
        self.assertIn("knowledge/STATE.md", out)
        self.assertIn("workflows/word-count/workflow.json", out)

    def test_a_pack_without_them_installs_neither(self):
        code, out = self.install({})
        self.assertEqual(code, 0, out)
        self.assertEqual(files(self.product), {})

    def test_a_bad_manifest_is_refused(self):
        self.assertEqual(self.install({"knowledge": "yes"})[0], 1)
        self.assertEqual(self.install({"workflows": "word-count"})[0], 1)

    def test_an_unknown_plan_is_refused_before_anything_installs(self):
        code, out = self.install({"knowledge": True, "workflows": ["no-such-plan"]})
        self.assertEqual(code, 1)
        self.assertIn("workflows: no-such-plan isn't in workflows-hive", out)
        self.assertIn("Nothing was installed", out)
        self.assertEqual(files(self.product), {})

    def test_an_unknown_field_is_refused_before_anything_installs(self):
        code, out = self.install({"knowledge": True, "skils": ["barry"]})
        self.assertEqual(code, 1)
        self.assertIn("skils isn't a pack field", out)
        self.assertEqual(files(self.product), {})

    def test_an_existing_product_is_untouched_when_the_pack_is_refused(self):
        (self.product / "knowledge").mkdir()
        (self.product / "knowledge" / "STATE.md").write_text("the product's own state\n")
        before = files(self.product)
        code, _ = self.install({"knowledge": True, "harnesses": ["no-such-harness"], "rules": ["queen-charter"]})
        self.assertEqual(code, 1)
        self.assertEqual(files(self.product), before)

    def test_werkrbee_core_starts_knowledge(self):
        pack = json.loads((HIVE / "packs" / "werkrbee-core" / "pack.json").read_text())
        self.assertIs(pack.get("knowledge"), True)


if __name__ == "__main__":
    unittest.main()
