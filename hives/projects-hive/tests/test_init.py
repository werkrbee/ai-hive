"""Tests for scripts/init.py: a scaffold installs its pack at project scope, for the one harness
the approval names, and leaves the home folder untouched (#455). Without an approval the project
is created without its pack, and the dry run shows the pack's plan and what each harness would
enforce, writing nothing.

The pack is installed with plugins-hive's install.py and the real hive installers, into
temporary folders, with HOME (and, for Windows, USERPROFILE) pointed at a fixture. The approval
check is passed over in the install test; plugins-hive's own tests cover it. Standard library
only. Run from the repo root:
  python3 -B -m unittest discover -s hives/projects-hive/tests
"""
import contextlib
import importlib.util
import io
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HIVE = Path(__file__).resolve().parent.parent
HIVES = HIVE.parent
PLUGINS = HIVES / "plugins-hive"
sys.path.insert(0, str(PLUGINS / "scripts"))
import install_plan as ip  # noqa: E402
import package_approval as pa  # noqa: E402


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


init = load("projects_init", HIVE / "scripts" / "init.py")
pi = load("projects_plugins_install", PLUGINS / "scripts" / "install.py")
REAL_RUN = subprocess.run
PACK = PLUGINS / "packs" / "werkrbee-core" / "pack.json"
TEMPLATE = {".gitignore", "README.md", "docs/.gitkeep"}


def files(root):
    return sorted(p.relative_to(root).as_posix() for p in Path(root).rglob("*") if p.is_file())


class Init(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home, self.proj = self.tmp / "home", self.tmp / "proj"
        self.home.mkdir()
        self.calls = []

    def scaffold(self, *extra):
        """Run init.py. Its call to plugins-hive's install.py runs in this process, so the
        approval check can be passed over; the hive installers it calls run for real."""
        def run(cmd, check=False, **kw):
            if cmd[:2] == ["python3", str(PLUGINS / "scripts" / "install.py")]:
                self.calls.append(cmd)
                said, errs = io.StringIO(), io.StringIO()
                # init.py captures a dry run's output to name the target in it; capture it here too.
                quiet = kw.get("capture_output")
                with contextlib.redirect_stdout(said) if quiet else contextlib.nullcontext(), \
                        contextlib.redirect_stderr(errs) if quiet else contextlib.nullcontext():
                    try:
                        pi.main(cmd[2:])
                        code = 0
                    except SystemExit as e:
                        code = e.code or 0
                return subprocess.CompletedProcess(cmd, code, said.getvalue(), errs.getvalue())
            if kw:  # the approval check's own git and export calls
                return REAL_RUN(cmd, check=check, **kw)
            done = REAL_RUN(cmd, check=False, capture_output=True, text=True)
            if check and done.returncode:
                raise subprocess.CalledProcessError(done.returncode, cmd, done.stdout, done.stderr)
            return done

        env = {"HOME": str(self.home), "USERPROFILE": str(self.home)}
        with mock.patch.object(subprocess, "run", run), mock.patch.dict(os.environ, env), \
                mock.patch.object(pa, "install_holds", return_value=[]), \
                contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            try:
                init.main(["--name", "Fixture Project", "--dir", str(self.proj), "--hives-dir", str(HIVES), *extra])
                code = 0
            except SystemExit as e:
                code = e.code
        return code, out.getvalue() + err.getvalue()

    def home_files(self):
        # macOS's own python3 caches bytecode there when the hive installers run.
        return [f for f in files(self.home) if not f.startswith("Library/Caches/com.apple.python/")]

    def test_an_approved_scaffold_installs_into_the_project_for_the_named_harness_only(self):
        code, out = self.scaffold("--harness", "claude-code", "--use", "Fixture work", "--audience", "proj_fixture")
        self.assertEqual(code, 0, out)
        self.assertIn("ready at", out)
        self.assertEqual(self.home_files(), [], "the scaffold wrote into the home folder")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0][self.calls[0].index("--scope") + 1], "project")
        self.assertEqual(self.calls[0][self.calls[0].index("--harness") + 1], "claude-code")
        made = set(files(self.proj))
        self.assertLessEqual(TEMPLATE, made)
        # Skills, rules and agents all land, each in Claude Code's project place.
        mine = ip.plan(PACK, "project", self.proj, HIVES, self.home, harnesses=["claude-code"])
        kinds = {e["kind"] for e in mine["entries"]}
        self.assertLessEqual({"skills", "rules", "agents"}, kinds)
        for e in mine["entries"]:
            self.assertTrue(Path(e["dest"]).exists(), f"{e['kind']} {e['name']} not at {e['dest']}")
        self.assertIn(".claude/skills/barry/SKILL.md", made)
        self.assertIn(".claude/agents/code-review.md", made)
        # Nothing another of the pack's harnesses would take.
        every = ip.plan(PACK, "project", self.proj, HIVES, self.home)
        self.assertGreater(len(every["harnesses"]), 1)
        others = [e["dest"] for e in every["entries"] if e["harnesses"] and "claude-code" not in e["harnesses"]]
        self.assertTrue(others)
        for dest in others:
            self.assertFalse(Path(dest).exists(), f"installed for another harness: {dest}")

    def test_without_an_approval_nothing_is_installed(self):
        code, out = self.scaffold()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.calls, [])
        self.assertEqual(set(files(self.proj)), TEMPLATE)
        self.assertEqual(self.home_files(), [])
        self.assertIn("werkrbee-core wasn't installed", out)
        command = next(line for line in out.splitlines() if "install.py werkrbee-core" in line)
        for flag in ("--scope project", "--harness HARNESS", "--use USE", "--audience AUDIENCE"):
            self.assertIn(flag, command)

    def test_part_of_an_approval_is_refused(self):
        code, out = self.scaffold("--harness", "claude-code")
        self.assertEqual(code, 2)
        self.assertIn("pass all three", out)
        self.assertFalse(self.proj.exists())

    def test_the_dry_run_shows_the_plan_and_each_harness_and_writes_nothing(self):
        code, out = self.scaffold("--dry-run")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.calls, [])
        self.assertFalse(self.proj.exists())
        self.assertEqual(self.home_files(), [])
        self.assertIn("Pack werkrbee-core", out)
        self.assertIn(f"Where it goes: {self.proj}", out)
        self.assertNotIn("isn't a directory", out)
        self.assertNotIn("init-dry-run-", out)
        self.assertIn("add       .claude/skills/barry (claude-code)", out)
        for h in ip.plan(PACK, "project", self.tmp, HIVES, self.home)["harnesses"]:
            self.assertIn(f"What {h} would enforce", out)
        self.assertRegex(out, r"carried +agent code-review: .*\(in \.claude/agents/code-review\.md\)")

    def test_an_approved_dry_run_shows_what_the_named_harness_enforces_and_writes_nothing(self):
        code, out = self.scaffold("--dry-run", "--harness", "claude-code", "--use", "Fixture work",
                                  "--audience", "proj_fixture")
        self.assertEqual(code, 0, out)
        self.assertIn("--dry-run", self.calls[0])
        self.assertIn("What claude-code enforces", out)
        self.assertNotIn("What grok-build", out)
        self.assertNotIn("isn't a directory", out)
        self.assertIn(f"Where it goes: {self.proj}", out)
        self.assertNotIn("init-dry-run-", out)
        self.assertFalse(self.proj.exists())
        self.assertEqual(self.home_files(), [])

    def test_a_printed_command_runs_as_printed_with_a_space_in_the_path(self):
        self.proj = self.tmp / "my project"
        for extra in ((), ("--dry-run",), ("--dry-run", "--harness", "claude-code", "--use", "Fixture work",
                                          "--audience", "proj_fixture")):
            code, out = self.scaffold(*extra)
            self.assertEqual(code, 0, out)
            line = next(l for l in out.splitlines() if "install.py werkrbee-core" in l)
            argv = shlex.split(line.lstrip(" $"))
            self.assertEqual(argv[argv.index("--dir") + 1], str(self.proj), line)
            shutil.rmtree(self.proj, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
