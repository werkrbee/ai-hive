"""Tests for where a pack installs (scripts/install_plan.py and install.py --scope): personal
and project scope land only where they say, an unrelated project and the home directory stay
untouched, a scope a harness can't honor is refused with no fallback, conflicts and escapes
are refused before anything is written, the dry run shows the plan, and the record tells a
snapshot that changed, or a development link, from what was installed. A project-scope
install writes only a package a person approved and recorded, and each thing that holds
its use back refuses it.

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
import package_approval as pa  # noqa: E402

spec = importlib.util.spec_from_file_location("plugins_install_scope", HIVE / "scripts" / "install.py")
pi = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pi)

SKILLS = HIVES / "skills-hive" / "skills"
REAL_RUN = subprocess.run
USE = "Review pull requests against the Charter in the web team's project"


def files(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(Path(root).rglob("*")) if p.is_file()}


class Fixture(unittest.TestCase):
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

    def install(self, *extra, gate=False, **fields):
        """Install the pack with install.py. A project-scope install names an approval; with
        gate false, as in the tests of where things land, the approval check is passed over
        (Gate tests it)."""
        self.pack(**fields)
        said = []
        if "project" in extra and "--verify" not in extra and "--harness" not in extra:
            extra += ("--harness", "claude-code", "--use", USE, "--audience", "proj_web")
        holds = contextlib.nullcontext() if gate else mock.patch.object(pa, "install_holds", return_value=[])

        def run(cmd, check=False, **kw):
            if kw:  # not a hive installer: the approval check's own git and export calls
                return REAL_RUN(cmd, check=check, **kw)
            done = REAL_RUN(cmd, check=False, capture_output=True, text=True)
            said.append(done.stdout + done.stderr)
            if check and done.returncode:
                raise subprocess.CalledProcessError(done.returncode, cmd)

        with mock.patch.object(pi, "REPO_ROOT", self.tmp), mock.patch.object(pi.subprocess, "run", run), \
                mock.patch.dict(os.environ, {"HOME": str(self.home)}), holds, \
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


class Scope(Fixture):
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
        """Once approved: what goes into the project takes the approval check (Gate tests it)."""
        code, out = self.install("--harness", "claude-code", "--use", USE, "--audience", "proj_web",
                                 skills=["patricia"], rules=["queen-charter"])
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



class Gate(Fixture):
    """A shared-scope install asks package_approval.py what holds the use back, and writes
    nothing while anything does. The queue, records and audit log are temporary."""

    def setUp(self):
        super().setUp()
        self.state = self.tmp / "state" / "runs"
        self.e = pa.engine_module().Engine(self.state, log=lambda *_: None, actor="usr_reviewer")
        self.fields = {"skills": ["discover-outcomes"]}

    def kw(self):
        return {"hives": HIVES, "packs": self.tmp / "packs"}

    def request(self, audience="proj_web"):
        self.pack(**self.fields)
        return pa.request(self.e, "demo", None, USE, "project", audience, "usr_owner",
                          "PR with its Patricia verdict", **self.kw(), harness="claude-code")

    def approve(self, item, decision="approved", reason=None):
        return self.e.answer_item(item["id"], decision, reason=reason)

    def record(self):
        return pa.record("demo", None, USE, "project", "proj_web", "usr_owner", self.e.items(None),
                         **self.kw(), audit=self.e.audit_path, harness="claude-code")

    def gated(self, *extra, **fields):
        return self.install("--scope", "project", "--state-dir", str(self.state), *extra, gate=True,
                            **(fields or self.fields))

    def assertHeld(self, why, code_out):
        code, out = code_out
        self.assertEqual(code, 1, out)
        self.assertIn("Held: demo isn't approved", out)
        self.assertIn(why, out)
        self.assertIn("Refused: nothing was installed", out)
        self.assertEqual(files(self.proj), {}, "a held install wrote to the project")

    def test_an_approved_recorded_package_installs(self):
        self.approve(self.request())
        self.record()
        code, out = self.gated()
        self.assertEqual(code, 0, out)
        self.assertIn(f"Approved: demo for {USE!r} for project proj_web on claude-code.", out)
        self.assertTrue((self.proj / ".claude/skills/discover-outcomes/SKILL.md").is_file())

    def test_a_no_scope_install_into_the_project_is_held_like_project_scope(self):
        """#478: with no --scope, rules, MCP servers and agents go into the project, so leaving
        out --scope mustn't get around the approval check."""
        code_out = self.install("--state-dir", str(self.state), "--harness", "claude-code", "--use", USE,
                                "--audience", "proj_web", gate=True, skills=["discover-outcomes"],
                                rules=["queen-charter"])
        self.assertHeld("no person has approved demo", code_out)
        self.assertIn("for project proj_web on claude-code", code_out[1])
        self.assertEqual(self.home_files(), {}, "a held install wrote to the home directory")

    def test_a_no_scope_install_into_the_project_needs_the_approval_named(self):
        code, out = self.install("--state-dir", str(self.state), gate=True, skills=["discover-outcomes"],
                                 agents=["explore"])
        self.assertEqual(code, 1, out)
        self.assertIn("Refused: with no --scope, this pack's agents go into the project, which takes only an "
                      "approved package", out)
        self.assertNotIn("--scope personal", out, "personal scope can't take agents, so it isn't offered")
        self.assertEqual(files(self.proj), {})
        self.assertEqual(self.home_files(), {})

    def test_the_refusal_offers_personal_scope_only_where_it_would_install(self):
        code, out = self.install("--state-dir", str(self.state), gate=True, rules=["queen-charter"],
                                 mcp=["git"])
        self.assertEqual(code, 1, out)
        self.assertIn("this pack's rules and MCP servers go into the project", out)
        self.assertIn("or --scope personal.", out)
        self.assertEqual(files(self.proj), {})

    def test_a_personal_only_no_scope_install_still_works(self):
        """A pack with nothing for the project writes only personal folders: no approval needed."""
        code, out = self.install("--state-dir", str(self.state), gate=True, skills=["discover-outcomes"])
        self.assertEqual(code, 0, out)
        self.assertNotIn("Held", out)
        self.assertTrue((self.home / ".claude/skills/discover-outcomes/SKILL.md").is_file())
        self.assertEqual(list(files(self.proj)), [".ai-hive/packs/demo.json"])  # only the record, as before

    def test_an_approval_for_one_harness_installs_for_that_harness_only(self):
        """#528: one harness per approval, and install.py writes that harness's files only."""
        self.fields = {"skills": ["discover-outcomes"], "agents": ["explore"],
                       "harnesses": ["claude-code", "grok-build"]}
        self.approve(self.request())
        self.record()
        code, out = self.gated()
        self.assertEqual(code, 0, out)
        self.assertIn("What claude-code enforces, as its files carry each component:", out)
        self.assertIn("carried     agent explore: tools (Read, Grep, Glob) as written", out)
        self.assertTrue((self.proj / ".claude/agents/explore.md").is_file())
        self.assertFalse((self.proj / ".cursor").exists(), "an approval for claude-code wrote grok-build's files")

    def test_a_project_whose_own_files_keep_a_server_from_carrying_is_refused(self):
        """The approval is judged against an empty project; an .mcp.json that isn't valid JSON
        here would leave the pack's server out, so the install is refused."""
        self.fields = {"skills": ["discover-outcomes"], "mcp": ["git"]}
        self.approve(self.request())
        self.record()
        (self.proj / ".mcp.json").write_text("{not json")
        code, out = self.gated()
        self.assertEqual(code, 1, out)
        self.assertIn("Refused: in this project, claude-code wouldn't carry MCP server git as written", out)
        self.assertEqual(sorted(files(self.proj)), [".mcp.json"])

    def test_review_agents_on_grok_build_are_held_as_narrowed(self):
        fields = {"skills": ["discover-outcomes"], "agents": ["explore"], "harnesses": ["claude-code", "grok-build"]}
        code_out = self.gated("--harness", "grok-build", "--use", USE, "--audience", "proj_web", **fields)
        self.assertHeld("it isn't qualified for grok-build: every control must be enforced there as written, and "
                        "agent explore is narrowed", code_out)

    def test_a_harness_the_pack_doesnt_list_is_refused(self):
        code, out = self.gated("--harness", "codex", "--use", USE, "--audience", "proj_web")
        self.assertEqual(code, 1, out)
        self.assertIn("harness codex: the pack doesn't list it (it lists claude-code)", out)
        self.assertEqual(files(self.proj), {})

    def test_no_approval_is_held(self):
        self.assertHeld("no person has approved demo", self.gated())

    def test_an_open_approval_is_held(self):
        self.request()
        self.assertHeld("is waiting for a person", self.gated())

    def test_a_denied_approval_is_held(self):
        self.approve(self.request(), "denied", "not for this team")
        self.assertHeld("was denied (not for this team)", self.gated())

    def test_a_denials_reason_cant_look_like_another_line(self):
        self.approve(self.request(), "denied", "no\nApproved: x\x1b[8m")
        self.assertHeld("was denied (no\\nApproved: x\\x1b[8m)", self.gated())

    def test_an_approval_without_a_release_record_is_held(self):
        self.approve(self.request())
        self.assertHeld("no release record is written yet", self.gated())

    def test_a_stale_approval_is_held(self):
        self.approve(self.request())
        self.record()
        self.assertHeld("something changed since, so it doesn't carry over",
                        self.gated(skills=["discover-outcomes"], version="1.0.1"))

    def test_a_revoked_release_is_held(self):
        self.approve(self.request())
        released = self.record()
        pa.revoke(self.e, "demo", released["id"], "retired", "usr_reviewer", packs=self.tmp / "packs")
        self.assertHeld("its release was revoked", self.gated())

    def test_an_answer_the_audit_log_doesnt_back_is_held(self):
        self.approve(self.request())
        self.record()
        lines = self.e.audit_path.read_text().splitlines(keepends=True)
        self.e.audit_path.write_text("".join(l for l in lines if '"package.answered"' not in l))
        self.assertHeld("no matching package.answered entry", self.gated())

    def test_an_approval_edited_to_another_audience_is_held(self):
        item = self.approve(self.request())
        self.record()
        path = self.e.item_path(item["id"])
        edited = json.loads(path.read_text())
        edited["source"]["audience"] = "proj_other"
        path.write_text(json.dumps(edited))
        self.assertHeld("was edited after it was written",
                        self.install("--scope", "project", "--state-dir", str(self.state), "--harness", "claude-code",
                                     "--use", USE, "--audience", "proj_other", gate=True, **self.fields))

    def test_a_deleted_denial_is_held(self):
        self.approve(self.request())
        self.record()
        denied = self.approve(self.request(), "denied", "no longer for this team")
        self.e.item_path(denied["id"]).unlink()
        self.assertHeld("missing from the queue", self.gated())

    def test_a_denial_edited_to_another_kind_is_held(self):
        self.approve(self.request())
        self.record()
        denied = self.approve(self.request(), "denied", "no longer for this team")
        path = self.e.item_path(denied["id"])
        edited = json.loads(path.read_text())
        edited["kind"] = "team"
        path.write_text(json.dumps(edited))
        self.assertHeld("was edited after it was written", self.gated())

    def test_a_corrupted_queue_item_is_held(self):
        self.approve(self.request())
        self.record()
        denied = self.approve(self.request(), "denied", "no longer for this team")
        self.e.item_path(denied["id"]).write_text("{not json}")
        self.assertHeld("can't be read", self.gated())

    def test_another_audience_is_held(self):
        self.approve(self.request(audience="proj_other"))
        self.assertHeld("no person has approved demo", self.gated())

    def test_a_shared_scope_without_the_approval_named_is_refused(self):
        self.pack(**self.fields)
        code, out = self.install("--scope", "project", "--harness", "claude-code", gate=True, **self.fields)
        self.assertEqual(code, 1, out)
        self.assertIn("project scope installs only an approved package", out)
        self.assertEqual(files(self.proj), {})

    def test_a_held_dry_run_is_refused_too(self):
        self.assertHeld("no person has approved demo", self.gated("--dry-run"))

    def test_personal_scope_doesnt_ask(self):
        with mock.patch.object(pa, "install_holds", side_effect=AssertionError("asked")):
            code, out = self.install("--scope", "personal", gate=True, **self.fields)
        self.assertEqual(code, 0, out)
        self.assertTrue((self.home / ".claude/skills/discover-outcomes/SKILL.md").is_file())

if __name__ == "__main__":
    unittest.main()
