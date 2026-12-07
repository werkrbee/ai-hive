"""Tests for where a pack installs (scripts/install_plan.py and install.py --scope): personal
and project scope land only where they say, an unrelated project and the home directory stay
untouched, a scope a harness can't honor is refused with no fallback, conflicts and escapes
are refused before anything is written, the dry run shows the plan, and the record tells a
snapshot that changed, or a development link, from what was installed.

Every test installs with the real hive installers into temporary fixture roots, with HOME
(and, for Windows, USERPROFILE) pointed at a fixture. Standard library only; the Windows
installer test needs pwsh and is skipped without it. Run from the repo root:
  python3 -B -m unittest discover -s hives/plugins-hive/tests
"""
import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HIVE = Path(__file__).resolve().parent.parent
HIVES = HIVE.parent
sys.path.insert(0, str(HIVE / "scripts"))
import install_plan as ip  # noqa: E402

spec = importlib.util.spec_from_file_location("plugins_install_scope", HIVE / "scripts" / "install.py")
pi = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pi)

SKILLS = HIVES / "skills-hive" / "skills"
REAL_RUN = subprocess.run


def files(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(Path(root).rglob("*")) if p.is_file()}


class Scope(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home, self.proj, self.other = self.tmp / "home", self.tmp / "proj", self.tmp / "other"
        for d in (self.home, self.proj, self.other):
            d.mkdir()
        (self.other / "AGENTS.md").write_text("another project's own rules\n")

    def pack(self, **fields):
        (self.tmp / "packs" / "demo").mkdir(parents=True, exist_ok=True)
        base = {"name": "demo", "description": "A test pack.", "version": "1.0.0", "harnesses": ["claude-code"]}
        path = self.tmp / "packs" / "demo" / "pack.json"
        path.write_text(json.dumps(dict(base, **fields)))
        return path

    def install(self, *extra, **fields):
        self.pack(**fields)
        said = []

        def run(cmd, check):
            done = REAL_RUN(cmd, check=False, capture_output=True, text=True)
            said.append(done.stdout + done.stderr)
            if check and done.returncode:
                raise subprocess.CalledProcessError(done.returncode, cmd)

        with mock.patch.object(pi, "REPO_ROOT", self.tmp), mock.patch.object(pi.subprocess, "run", run), \
                mock.patch.dict(os.environ, {"HOME": str(self.home)}), \
                contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            try:
                pi.main(["demo", "--dir", str(self.proj), "--hives-dir", str(HIVES), *extra])
                code = 0
            except SystemExit as e:
                code = e.code
        return code, out.getvalue() + err.getvalue() + "".join(said)

    def plan(self, scope, registry=None, **fields):
        return ip.plan(self.pack(**fields), scope, self.proj, HIVES, self.home, registry)

    def home_files(self):
        return {k: v for k, v in files(self.home).items() if not k.startswith("Library/")}

    # Personal versus project, and isolation.

    def test_project_scope_lands_in_the_project_only(self):
        code, out = self.install("--scope", "project", skills=["patricia"], rules=["queen-charter"],
                                 agents=["explore"])
        self.assertEqual(code, 0, out)
        self.assertTrue((self.proj / ".claude/skills/patricia/SKILL.md").is_file())
        self.assertTrue((self.proj / "CLAUDE.md").is_file())
        self.assertTrue((self.proj / ".claude/agents/explore.md").is_file())
        self.assertEqual(self.home_files(), {}, "project scope wrote to the home directory")
        self.assertEqual(files(self.other), {"AGENTS.md": b"another project's own rules\n"})
        self.assertFalse((HIVES / "skills-hive" / ".claude").exists(), "skills landed in skills-hive itself")

    def test_personal_scope_lands_in_the_home_directory_only(self):
        code, out = self.install("--scope", "personal", skills=["patricia"])
        self.assertEqual(code, 0, out)
        self.assertTrue((self.home / ".claude/skills/patricia/SKILL.md").is_file())
        self.assertEqual(files(self.proj), {})
        self.assertTrue((self.home / ".ai-hive/packs/demo.json").is_file())

    def test_no_scope_keeps_the_earlier_behavior_and_says_so(self):
        code, out = self.install(skills=["patricia"], rules=["queen-charter"])
        self.assertEqual(code, 0, out)
        self.assertTrue((self.home / ".claude/skills/patricia/SKILL.md").is_file())
        self.assertTrue((self.proj / "CLAUDE.md").is_file())
        self.assertIn("no scope given, so the compatibility default", out)
        self.assertIn("pass --scope project to keep them in the project", out)

    # Unsupported scopes: refused, nothing written, no fallback.

    def test_organization_scope_is_unsupported_and_writes_nothing(self):
        code, out = self.install("--scope", "organization", skills=["patricia"])
        self.assertEqual(code, 1)
        self.assertIn("no harness in harnesses.json records an organization-managed location", out)
        self.assertEqual(files(self.proj), {})
        self.assertEqual(self.home_files(), {})

    def test_an_unknown_scope_is_refused(self):
        with self.assertRaises(SystemExit) as e, contextlib.redirect_stderr(io.StringIO()):
            pi.main(["werkrbee-core", "--scope", "company", "--dir", str(self.proj)])
        self.assertEqual(e.exception.code, 2)
        self.assertEqual(files(self.proj), {})

    def test_a_scope_a_harness_cant_honor_is_refused_without_falling_back(self):
        code, out = self.install("--scope", "personal", skills=["patricia"], agents=["explore"])
        self.assertEqual(code, 1)
        self.assertIn("agent explore for claude-code: agents-hive installs agents into a project only", out)
        self.assertIn("nothing falls back to a broader place", out)
        self.assertEqual(self.home_files(), {}, "the skills were installed though the pack was refused")
        self.assertEqual(files(self.proj), {}, "agents fell back to the project")

    def test_a_missing_project_is_refused(self):
        self.proj.rmdir()
        p = self.plan("project", skills=["patricia"])
        self.assertTrue(any("isn't a directory" in u for u in p["unsupported"]))

    # Collisions and escapes.

    def test_a_skill_this_pack_didnt_install_is_a_conflict(self):
        mine = self.proj / ".claude/skills/patricia"
        mine.mkdir(parents=True)
        (mine / "SKILL.md").write_text("the project's own patricia\n")
        code, out = self.install("--scope", "project", skills=["patricia"])
        self.assertEqual(code, 1)
        self.assertIn("exists and wasn't installed by this pack", out)
        self.assertEqual((mine / "SKILL.md").read_text(), "the project's own patricia\n")
        code, out = self.install("--scope", "project", "--replace", skills=["patricia"])
        self.assertEqual(code, 0, out)
        self.assertEqual(ip.digest(mine), ip.digest(SKILLS / "patricia"))

    def test_a_products_own_instructions_are_a_conflict(self):
        (self.proj / "CLAUDE.md").write_text("the product's own instructions\n")
        code, out = self.install("--scope", "project", rules=["queen-charter"])
        self.assertEqual(code, 1)
        self.assertIn("CLAUDE.md (claude-code): exists and wasn't installed by this pack", out)
        self.assertEqual((self.proj / "CLAUDE.md").read_text(), "the product's own instructions\n")

    def test_instructions_that_add_to_the_ruleset_are_a_conflict(self):
        """rules-hive rewrites the whole file, so holding the ruleset's text isn't enough."""
        charter = (HIVES / "rules-hive/rules/queen-charter/AGENTS.md").read_text()
        mixed = "# Our product\n\nThe product's own notes.\n\n" + charter
        (self.proj / "CLAUDE.md").write_text(mixed)
        code, out = self.install("--scope", "project", rules=["queen-charter"])
        self.assertEqual(code, 1)
        self.assertIn("CLAUDE.md (claude-code): exists and wasn't installed by this pack", out)
        self.assertEqual((self.proj / "CLAUDE.md").read_text(), mixed)
        (self.proj / "CLAUDE.md").write_text(charter)
        p = self.plan("project", rules=["queen-charter"])
        self.assertEqual([e["action"] for e in p["entries"]], ["replace"])

    def test_a_name_that_differs_only_by_case_is_a_conflict(self):
        (self.proj / ".claude/skills/Patricia").mkdir(parents=True)
        p = self.plan("project", skills=["patricia"])
        self.assertEqual([e["why"] for e in ip.conflicts(p)], ["collides with Patricia where names ignore case"])

    def test_a_link_that_leads_out_of_the_project_is_refused(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        (self.proj / ".claude").symlink_to(outside, target_is_directory=True)
        code, out = self.install("--scope", "project", skills=["patricia"])
        self.assertEqual(code, 1)
        self.assertIn(".claude/skills/patricia leads outside the selected project", out)
        self.assertEqual(files(outside), {})

    def test_a_registry_path_that_climbs_out_of_the_project_is_refused(self):
        reg = json.loads((HIVES.parent / "harnesses.json").read_text())
        for h in reg["harnesses"]:
            if h["id"] == "claude-code":
                h["surfaces"]["skills"]["project"] = "../escape/skills"
        path = self.tmp / "harnesses.json"
        path.write_text(json.dumps(reg))
        p = self.plan("project", registry=path, skills=["patricia"])
        self.assertEqual(p["entries"], [])
        self.assertIn("skill patricia for claude-code: ../escape/skills/patricia leads outside the selected project",
                      p["unsupported"])

    # The dry run and the preview.

    def test_the_dry_run_shows_the_plan_and_writes_nothing(self):
        (self.proj / ".claude/skills/patricia").mkdir(parents=True)
        (self.proj / ".claude/skills/patricia/SKILL.md").write_text("x\n")
        code, out = self.install("--scope", "project", "--dry-run", skills=["barry", "patricia"])
        self.assertEqual(code, 1, "the dry run must say the real install would be refused")
        self.assertIn("Pack demo 1.0.0, project scope", out)
        self.assertIn("discover-outcomes  sha256:", out)
        self.assertIn("included because barry needs it", out)
        self.assertIn("add       .claude/skills/barry (claude-code)", out)
        self.assertIn("conflict  .claude/skills/patricia (claude-code)", out)
        self.assertIn("This preview changes nothing", out)
        self.assertEqual(sorted(files(self.proj)), [".claude/skills/patricia/SKILL.md"])

    def test_the_preview_names_audience_enforcement_and_setup(self):
        text = ip.preview(self.plan("project", harnesses=["codex"], mcp=["git"]))
        self.assertIn(f"Who it reaches: whoever works in {self.proj}", text)
        self.assertIn("Enforcement: None from this install", text)
        self.assertIn("Setup still needed:", text)
        self.assertIn("Add the printed codex MCP snippet to ~/.codex/config.toml.", text)

    def test_the_plan_names_the_same_dependencies_the_skill_installer_copies(self):
        p = self.plan("project", skills=["barry"])
        planned = [c["name"] for c in p["components"]]
        code, out = self.install("--scope", "project", skills=["barry"])
        self.assertEqual(code, 0, out)
        self.assertEqual(sorted(planned), sorted(x.name for x in (self.proj / ".claude/skills").iterdir()))

    # Snapshots, links and the record.

    def test_a_second_install_replaces_only_what_it_installed_unchanged(self):
        self.assertEqual(self.install("--scope", "project", skills=["patricia"], agents=["explore"])[0], 0)
        p = self.plan("project", skills=["patricia"], agents=["explore"])
        self.assertEqual({e["action"] for e in p["entries"]}, {"unchanged", "replace"})
        (self.proj / ".claude/agents/explore.md").write_text("edited by hand\n")
        p = self.plan("project", skills=["patricia"], agents=["explore"])
        self.assertEqual([e["why"] for e in ip.conflicts(p)], ["changed since this pack installed it"])

    def test_verify_tells_a_changed_snapshot_and_a_development_link_from_the_install(self):
        self.assertEqual(self.install("--scope", "project", skills=["patricia", "barry"])[0], 0)
        rec = self.proj / ".ai-hive/packs/demo.json"
        self.assertEqual({s for _, s in ip.verify(rec)}, {"unchanged"})
        (self.proj / ".claude/skills/patricia/SKILL.md").write_text("changed\n")
        dest = self.proj / ".claude/skills/barry"
        shutil.rmtree(dest)
        dest.symlink_to(SKILLS / "barry", target_is_directory=True)  # a junction, on Windows
        states = dict(ip.verify(rec))
        self.assertIn("changed since install", states[str(self.proj / ".claude/skills/patricia")])
        self.assertIn("development link", states[str(dest)])
        self.assertEqual(json.loads(rec.read_text())["version"], "1.0.0",
                         "the version label stayed the same, and it proves nothing")
        code, out = self.install("--scope", "project", "--verify", skills=["patricia", "barry"])
        self.assertEqual(code, 1)

    # Windows.

    @unittest.skipUnless(shutil.which("pwsh"), "pwsh isn't installed")
    def test_the_windows_installer_links_personal_folders_where_the_plan_says(self):
        """skills-hive's install.ps1 makes junctions in the user's profile: personal scope, as
        development links. Its dry run in a fixture profile names the same folder the plan does
        and writes nothing."""
        done = REAL_RUN(["pwsh", "-NoProfile", "-NonInteractive", "-File",
                         str(HIVES / "skills-hive/scripts/install.ps1"), "-Only", "claude-code", "-DryRun"],
                        capture_output=True, text=True, env=dict(os.environ, USERPROFILE=str(self.home)))
        self.assertEqual(done.returncode, 0, done.stderr)
        target = re.search(r"-> claude-code \((.+)\)", done.stdout).group(1)
        self.assertIn("+ patricia (would link)", done.stdout)
        p = self.plan("personal", skills=["patricia"])
        self.assertEqual(Path(p["entries"][0]["dest"]).parent, Path(target))
        self.assertEqual(self.home_files(), {})


if __name__ == "__main__":
    unittest.main()
