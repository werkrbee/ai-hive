"""Tests for approving a specific package for specific people (scripts/package_approval.py):
a personal skill becoming a reviewed shared package, a denied audience, a stale approval, a
changed dependency and source link, a revoked package and the return to an approved
version, the seven states kept apart, and the records in knowledge-hive's formats.

Offline: a sandboxed workflows-hive engine with a temporary queue, records and audit log, a
temporary copy of the hives whose contents the tests change, and no network. Standard
library only. Run from the repo root:
  python3 -B -m unittest discover -s hives/plugins-hive/tests
"""
import ast
import importlib.util
import json
import re
import shutil
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HIVE = Path(__file__).resolve().parent.parent
HIVES = HIVE.parent
sys.path.insert(0, str(HIVE / "scripts"))
import package_approval as pa  # noqa: E402

ck = pa.ck
OWNER = "usr_owner"
REVIEWER = "usr_reviewer"
USE = "Discover the outcome behind product requests in the web team's project"


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Approval(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.hives = self.tmp / "house" / "hives"
        self.hives.mkdir(parents=True)
        for h in HIVES.iterdir():
            if h.is_dir() and h.name not in ("skills-hive", "mcp-hive"):
                (self.hives / h.name).symlink_to(h, target_is_directory=True)
        for h in ("skills-hive", "mcp-hive"):
            shutil.copytree(HIVES / h, self.hives / h, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(HIVES.parent / "harnesses.json", self.tmp / "house" / "harnesses.json")
        self.packs = self.tmp / "packs"
        self.run = pa.engine_module()
        self.e = self.run.Engine(self.tmp / "state" / "runs", log=lambda *_: None, actor=REVIEWER)
        socket_off = mock.patch.object(socket, "socket", side_effect=AssertionError("no network"))
        socket_off.start()
        self.addCleanup(socket_off.stop)

    def pack(self, version="1.0.0", **fields):
        d = self.packs / "web-discovery"
        d.mkdir(parents=True, exist_ok=True)
        base = {"name": "web-discovery", "description": "Outcome discovery for the web team.", "version": version,
                "harnesses": ["codex"], "skills": ["discover-outcomes"]}
        (d / "pack.json").write_text(json.dumps(dict(base, **fields)))

    def kw(self):
        return {"hives": self.hives, "packs": self.packs}

    def held(self, scope="project", audience="proj_web", use=USE, target="codex"):
        return pa.held("web-discovery", target, use, scope, audience, self.e.items(None), **self.kw(),
                       audit=self.e.audit_path)

    def request(self, scope="project", audience="proj_web", target="codex"):
        return pa.request(self.e, "web-discovery", target, USE, scope, audience, OWNER,
                          "PR with its Patricia verdict", **self.kw())

    def approve(self, item, decision="approved", reason=None):
        return self.e.answer_item(item["id"], decision, by=REVIEWER, reason=reason)

    def record(self, scope="project", audience="proj_web"):
        return pa.record("web-discovery", "codex", USE, scope, audience, OWNER, self.e.items(None), **self.kw(),
                         audit=self.e.audit_path)

    def ship(self):
        """A personal skill, requested, approved by a person and recorded."""
        self.pack()
        self.approve(self.request())
        return self.record()

    def reference(self):
        return self.hives / "skills-hive/skills/discover-outcomes/references/outcome-brief.md"

    # A personal skill becoming a reviewed shared package.

    def test_a_personal_skill_becomes_a_reviewed_shared_package(self):
        self.pack()
        self.assertTrue(any("no person has approved" in h for h in self.held()))
        item = self.request()
        self.assertEqual(item["kind"], "package")
        self.assertEqual(item["present"]["grants"], "nothing: no account, data, tool permission or authority to act")
        self.assertIn("is waiting for a person", self.held()[0])
        self.approve(item)
        self.assertEqual(self.held(), ["a person approved it, but no release record is written yet; "
                                       "run package_approval.py record"])
        entry = self.record()
        self.assertEqual(self.held(), [])
        pkg = entry["package"]
        self.assertEqual((pkg["scope"], pkg["audience"], pkg["owner"], pkg["item"]),
                         ("project", "proj_web", OWNER, item["id"]))
        self.assertEqual([c["name"] for c in pkg["components"]], ["discover-outcomes"])
        self.assertTrue(pkg["enforcement"].startswith("None from this install. Who receives these files is "
                                                      "decided by who can read or clone the project"))

    def test_the_records_pass_knowledge_hives_checks(self):
        released = self.ship()
        pa.revoke(self.e, "web-discovery", released["id"], "superseded by a reviewed rewrite", REVIEWER,
                  packs=self.packs)
        errs = []
        ck.check_results(pa.results_file("web-discovery", self.packs), errs.append)
        self.assertEqual(errs, [])
        audit = self.e.audit_path.read_text().splitlines()
        kinds = [json.loads(line)["kind"] for line in audit]
        self.assertEqual(kinds, ["package.requested", "package.answered", "package.revoked"])
        errs = []
        ck.check_audit_log(self.e.audit_path, errs.append)
        self.assertEqual(errs, [])

    def test_check_refuses_a_revocation_that_supersedes_nothing(self):
        released = self.ship()
        bad = dict(released, id="bad-revocation", outcome="failed",
                   package=dict(released["package"], revoked={"by": REVIEWER, "at": "2026-12-07T00:00:00Z",
                                                              "reason": "x", "limitations": "y"}))
        pa.append(pa.results_file("web-discovery", self.packs), bad)
        errs, files = pa.check(self.packs)
        self.assertEqual(files, 1)
        self.assertTrue(any("a revocation supersedes the release it revokes" in e for e in errs), errs)

    def test_a_revocation_and_its_audit_entry_match(self):
        released = self.ship()
        pa.revoke(self.e, "web-discovery", released["id"], "retired", REVIEWER, packs=self.packs)
        self.assertEqual(pa.check(self.packs, self.e.audit_path)[0], [])

    def test_a_failure_after_the_record_leaves_use_held_and_check_reports_it(self):
        released = self.ship()
        full = OSError(28, "No space left on device")
        with mock.patch.object(self.run.check_audit, "append_package", side_effect=full):
            with self.assertRaisesRegex(ValueError, "is recorded and new use is held, but its audit entry"):
                pa.revoke(self.e, "web-discovery", released["id"], "retired", REVIEWER, packs=self.packs)
        self.assertTrue(any("was revoked" in h for h in self.held()))
        kinds = [json.loads(line)["kind"] for line in self.e.audit_path.read_text().splitlines()]
        self.assertNotIn("package.revoked", kinds)
        self.assertEqual(pa.check(self.packs)[0], [])
        errs, _ = pa.check(self.packs, self.e.audit_path)
        self.assertEqual(len(errs), 1, errs)
        self.assertIn("has no package.revoked entry", errs[0])

    def test_a_failed_record_write_leaves_no_audit_entry(self):
        released = self.ship()
        with mock.patch.object(pa, "append", side_effect=OSError(13, "Permission denied")):
            with self.assertRaises(OSError):
                pa.revoke(self.e, "web-discovery", released["id"], "retired", REVIEWER, packs=self.packs)
        kinds = [json.loads(line)["kind"] for line in self.e.audit_path.read_text().splitlines()]
        self.assertNotIn("package.revoked", kinds)
        self.assertEqual(self.held(), [])
        self.assertEqual(pa.check(self.packs, self.e.audit_path)[0], [])

    def test_a_refused_revocation_writes_nothing(self):
        released = self.ship()
        before = pa.results_file("web-discovery", self.packs).read_text()
        with self.assertRaisesRegex(self.run.EngineError, "isn't an actor ID"):
            pa.revoke(self.e, "web-discovery", released["id"], "retired", "jane@example.com", packs=self.packs)
        with mock.patch.dict(self.run.os.environ, {self.run.RUN_ENV: "run-123"}):
            with self.assertRaisesRegex(self.run.EngineError, "from inside run"):
                pa.revoke(self.e, "web-discovery", released["id"], "retired", REVIEWER, packs=self.packs)
        self.assertEqual(pa.results_file("web-discovery", self.packs).read_text(), before)
        self.assertEqual(self.held(), [])

    def test_a_revocation_without_by_records_the_engines_actor(self):
        released = self.ship()
        rev = pa.revoke(self.e, "web-discovery", released["id"], "retired", None, packs=self.packs)
        self.assertEqual(rev["package"]["revoked"]["by"], REVIEWER)
        self.assertEqual(pa.check(self.packs, self.e.audit_path)[0], [])

    def test_check_reports_an_audit_entry_that_names_no_record(self):
        released = self.ship()
        self.e.package_revoke(released["package"]["config"], "sha256:" + "0" * 64, REVIEWER)
        errs, _ = pa.check(self.packs, self.e.audit_path)
        self.assertEqual(len(errs), 1, errs)
        self.assertIn("matches no revocation record", errs[0])

    def test_the_repositorys_packs_have_valid_release_records(self):
        self.assertEqual(pa.check()[0], [])

    def test_a_record_isnt_written_without_a_persons_approval(self):
        self.pack()
        self.request()
        with self.assertRaisesRegex(ValueError, "waiting for a person"):
            self.record()
        self.assertFalse(pa.results_file("web-discovery", self.packs).exists())

    # The audit log backs the answer.

    def test_an_answer_the_audit_log_doesnt_back_holds_the_use(self):
        self.pack()
        self.approve(self.request())
        lines = self.e.audit_path.read_text().splitlines(keepends=True)
        self.e.audit_path.write_text("".join(l for l in lines if '"package.answered"' not in l))
        held = self.held()
        self.assertTrue(any("no matching package.answered entry" in h for h in held), held)
        with self.assertRaisesRegex(ValueError, "no matching package.answered entry"):
            self.record()

    def test_an_answer_past_a_break_in_the_chain_holds_the_use(self):
        self.pack()
        self.approve(self.request())
        lines = self.e.audit_path.read_text().splitlines(keepends=True)
        first = json.loads(lines[0])
        first["at"] = "2020-01-01T00:00:00Z"  # edited: its hash no longer matches
        self.e.audit_path.write_text(json.dumps(first) + "\n" + "".join(lines[1:]))
        self.assertTrue(any("no matching package.answered entry" in h for h in self.held()))

    def test_a_queue_item_edited_to_approved_holds_the_use(self):
        self.pack()
        item = self.approve(self.request(), "denied", reason="not for this team")
        path = self.e.item_path(item["id"])
        forged = json.loads(path.read_text())
        forged["answer"]["decision"] = "approved"
        path.write_text(json.dumps(forged))
        self.assertTrue(any("no matching package.answered entry" in h for h in self.held()))

    def test_a_missing_audit_log_holds_the_use(self):
        self.pack()
        self.approve(self.request())
        self.e.audit_path.unlink()
        self.assertTrue(any("no readable audit log" in h for h in self.held()))

    def edit_item(self, item, **source):
        path = self.e.item_path(item["id"])
        edited = json.loads(path.read_text())
        edited["source"].update(source)
        path.write_text(json.dumps(edited))

    def test_an_approval_edited_to_another_audience_holds_the_use(self):
        self.pack()
        item = self.approve(self.request())
        self.record()
        self.edit_item(item, audience="proj_other")
        held = self.held(audience="proj_other")
        self.assertTrue(any("was edited after it was written" in h for h in held), held)
        with self.assertRaisesRegex(ValueError, "was edited after it was written"):
            self.record(audience="proj_other")

    def test_an_approval_edited_to_another_use_holds_the_use(self):
        self.pack()
        item = self.approve(self.request())
        self.edit_item(item, use="Anything at all")
        self.assertTrue(any("was edited after it was written" in h for h in self.held(use="Anything at all")))

    def test_an_approval_with_an_edited_creation_time_holds_the_use(self):
        self.pack()
        item = self.approve(self.request())
        self.record()
        path = self.e.item_path(item["id"])
        edited = json.loads(path.read_text())
        edited["createdAt"] = "2099-01-01T00:00:00Z"
        path.write_text(json.dumps(edited))
        self.assertTrue(any("was edited after it was written" in h for h in self.held()))

    def test_a_deleted_denial_doesnt_bring_back_an_earlier_approval(self):
        self.ship()
        denied = self.approve(self.request(), "denied", reason="no longer for this team")
        self.assertTrue(any("was denied" in h for h in self.held()))
        self.e.item_path(denied["id"]).unlink()
        held = self.held()
        self.assertTrue(any(f"names queue item {denied['id']}" in h and "missing from the queue" in h
                            for h in held), held)

    def test_a_denial_edited_to_another_kind_doesnt_bring_back_an_earlier_approval(self):
        self.ship()
        denied = self.approve(self.request(), "denied", reason="no longer for this team")
        path = self.e.item_path(denied["id"])
        edited = json.loads(path.read_text())
        edited["kind"] = "team"
        path.write_text(json.dumps(edited))
        held = self.held()
        self.assertTrue(any(f"queue item {denied['id']} was edited" in h for h in held), held)

    def test_a_corrupted_queue_item_stops_the_check(self):
        self.ship()
        denied = self.approve(self.request(), "denied", reason="no longer for this team")
        self.e.item_path(denied["id"]).write_text("{not json}")
        with self.assertRaisesRegex(ValueError, "can't be read"):
            pa.queue_items(self.e.queue_dir)
        self.e.item_path(denied["id"]).write_text("[]")
        with self.assertRaisesRegex(ValueError, "isn't an item"):
            pa.queue_items(self.e.queue_dir)

    # The commit a release record names.

    def test_a_working_tree_with_uncommitted_changes_names_no_commit(self):
        repo = self.tmp / "repo"
        repo.mkdir()
        git = lambda *a: pa.export_pack.subprocess.run(["git", "-C", str(repo), *a], check=True,  # noqa: E731
                                                       capture_output=True, text=True).stdout.strip()
        git("init", "-q")
        (repo / "a.txt").write_text("one\n")
        git("add", "a.txt")
        git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "one")
        self.assertEqual(pa.source_commit(repo), git("rev-parse", "HEAD"))
        (repo / "a.txt").write_text("two\n")
        self.assertIsNone(pa.source_commit(repo), "a tracked change")
        git("checkout", "-q", "a.txt")
        (repo / "new.txt").write_text("untracked\n")
        self.assertIsNone(pa.source_commit(repo), "an untracked file")
        self.assertIsNone(pa.source_commit(self.tmp / "not-a-repo"))

    def test_a_record_from_uncommitted_sources_names_no_commit(self):
        with mock.patch.object(pa, "source_commit", return_value=None):
            entry = self.ship()
        self.assertIsNone(entry["package"]["publisher"]["commit"])
        errs = []
        ck.check_results(pa.results_file("web-discovery", self.packs), errs.append)
        self.assertEqual(errs, [])

    # The audience is an opaque ID.

    def test_an_audience_that_isnt_an_opaque_id_is_refused_before_anything_is_written(self):
        self.pack()
        for audience in ("web-team@example.com", "Web Team"):
            with self.subTest(audience=audience):
                with self.assertRaisesRegex(ValueError, "the audience must be an opaque ID"):
                    self.request(audience=audience)
                with self.assertRaisesRegex(ValueError, "the audience must be an opaque ID"):
                    self.record(audience=audience)
        self.assertEqual(list(self.e.queue_dir.glob("*.json")), [])
        self.assertFalse(self.e.audit_path.exists())
        self.assertFalse(pa.results_file("web-discovery", self.packs).exists())

    def test_knowledge_hives_checks_refuse_an_audience_that_isnt_an_opaque_id(self):
        released = self.ship()
        path = pa.results_file("web-discovery", self.packs)
        for audience in ("web-team@example.com", "Web Team"):
            with self.subTest(audience=audience):
                bad = dict(released, package=dict(released["package"], audience=audience))
                path.write_text(json.dumps(bad) + "\n")
                errs = []
                ck.check_results(path, errs.append)
                self.assertTrue(any("package.audience must be an opaque ID" in e for e in errs), errs)

    # A denied audience.

    def test_a_person_can_deny_an_audience(self):
        self.pack()
        self.approve(self.request(audience="grp_everyone"), "denied", "too broad for an unreviewed adaptation")
        self.assertIn("was denied (too broad for an unreviewed adaptation)", self.held(audience="grp_everyone")[0])

    def test_an_organization_audience_is_held_whatever_a_person_says(self):
        self.pack()
        self.approve(self.request(scope="organization", audience="org_acme"))
        held = self.held(scope="organization", audience="org_acme")
        self.assertTrue(any("organization scope can't be honored" in h for h in held), held)

    def test_an_approval_for_one_audience_doesnt_cover_another(self):
        self.ship()
        self.assertTrue(any("no person has approved" in h for h in self.held(audience="proj_mobile")))
        self.assertTrue(any("no person has approved" in h for h in self.held(use="Something else")))

    # A stale approval, a changed dependency and a changed source link.

    def test_changed_contents_dont_inherit_an_approval_under_the_same_version(self):
        self.ship()
        self.reference().write_text(self.reference().read_text() + "\nA new rule.\n")
        held = self.held()
        self.assertTrue(any("no person has approved" in h for h in held))
        self.assertTrue(any("whatever the version says" in h for h in held), held)

    def test_a_changed_dependency_needs_a_fresh_review(self):
        self.pack(mcp=["fetch"])
        self.approve(self.request())
        self.record()
        self.assertEqual(self.held(), [])
        server = self.hives / "mcp-hive/servers/fetch/mcp.json"
        spec = json.loads(server.read_text())
        spec["config"]["args"] = spec["config"]["args"] + ["--ignore-robots-txt"]
        server.write_text(json.dumps(spec))
        self.assertTrue(any("no person has approved" in h for h in self.held()))

    def test_a_reference_replaced_by_a_link_outside_is_held(self):
        self.ship()
        outside = self.tmp / "elsewhere.md"
        outside.write_text(self.reference().read_text())
        self.reference().unlink()
        self.reference().symlink_to(outside)
        held = self.held()
        self.assertTrue(any("isn't qualified for codex" in h for h in held), held)

    # A revoked package and the return to an approved version.

    def test_revoking_holds_new_use_and_an_approved_version_comes_back(self):
        v1 = self.ship()
        original = self.reference().read_text()
        self.pack("1.1.0")
        self.reference().write_text(original + "\nVersion 1.1.\n")
        self.approve(self.request())
        v11 = self.record()
        self.assertEqual(self.held(), [])
        rev = pa.revoke(self.e, "web-discovery", v11["id"], "a reviewer found a wrong instruction", REVIEWER,
                        packs=self.packs)
        self.assertEqual((rev["outcome"], rev["supersedes"]), ("failed", v11["id"]))
        self.assertIn("copies already installed keep working", rev["package"]["revoked"]["limitations"])
        self.assertIn("work already under way isn't stopped", rev["package"]["revoked"]["limitations"])
        self.assertTrue(any("was revoked" in h for h in self.held()))
        self.pack("1.0.0")
        self.reference().write_text(original)
        self.assertEqual(self.held(), [], "the version approved before is approved again")
        self.assertNotEqual(v1["package"]["config"], v11["package"]["config"])

    def test_a_deleted_revocation_record_doesnt_bring_the_release_back(self):
        released = self.ship()
        rev = pa.revoke(self.e, "web-discovery", released["id"], "retired", REVIEWER, packs=self.packs)
        path = pa.results_file("web-discovery", self.packs)
        path.write_text("".join(l for l in path.read_text().splitlines(keepends=True) if rev["id"] not in l))
        self.assertEqual(pa.release_records("web-discovery", self.packs), [released])
        held = self.held()
        self.assertTrue(any("the audit log records that usr_reviewer revoked this configuration" in h
                            and "removed or edited" in h for h in held), held)

    def test_an_edited_revocation_record_doesnt_bring_the_release_back(self):
        released = self.ship()
        rev = pa.revoke(self.e, "web-discovery", released["id"], "retired", REVIEWER, packs=self.packs)
        path = pa.results_file("web-discovery", self.packs)
        edited = dict(rev, package=dict(rev["package"], audience="proj_other"))
        path.write_text(path.read_text().replace(json.dumps(rev, ensure_ascii=False, separators=(", ", ": ")),
                                                 json.dumps(edited, ensure_ascii=False, separators=(", ", ": "))))
        held = self.held()
        self.assertTrue(any("removed or edited" in h for h in held), held)

    def test_a_record_appended_after_a_logged_revocation_doesnt_undo_it(self):
        released = self.ship()
        pa.revoke(self.e, "web-discovery", released["id"], "retired", REVIEWER, packs=self.packs)
        pa.append(pa.results_file("web-discovery", self.packs), dict(released, id="by-hand"))
        held = self.held()
        self.assertTrue(any("the audit log still records it" in h for h in held), held)

    def revoked_mid_log(self):
        """Ship and revoke, then ask about another audience, so the revocation's audit entry
        sits in the middle of the log, and delete the revocation record."""
        released = self.ship()
        rev = pa.revoke(self.e, "web-discovery", released["id"], "retired", REVIEWER, packs=self.packs)
        self.request(audience="proj_other")
        path = pa.results_file("web-discovery", self.packs)
        path.write_text("".join(l for l in path.read_text().splitlines(keepends=True) if rev["id"] not in l))
        return self.e.audit_path.read_text().splitlines(keepends=True)

    def test_a_revocation_entry_removed_mid_log_holds_the_use(self):
        lines = self.revoked_mid_log()
        self.e.audit_path.write_text("".join(l for l in lines if '"package.revoked"' not in l))
        held = self.held()
        self.assertTrue(any(h.startswith("the audit log fails its check (") for h in held), held)

    def test_the_held_message_points_to_the_recovery_section(self):
        lines = self.revoked_mid_log()
        self.e.audit_path.write_text("".join(l for l in lines if '"package.revoked"' not in l))
        held = [h for h in self.held() if h.startswith("the audit log fails its check (")]
        self.assertEqual(len(held), 1, held)
        self.assertIn(f'plugins-hive\'s README says under "{pa.RECOVERY}"', held[0])
        self.assertIn(f"**{pa.RECOVERY}.**", (HIVE / "README.md").read_text())
        with self.assertRaisesRegex(self.run.EngineError, pa.RECOVERY):
            self.request()

    def test_a_revocation_entry_edited_mid_log_holds_the_use(self):
        lines = self.revoked_mid_log()
        n = next(i for i, l in enumerate(lines) if '"package.revoked"' in l)
        entry = json.loads(lines[n])
        entry["by"] = "usr_someone_else"
        lines[n] = json.dumps(entry) + "\n"
        self.e.audit_path.write_text("".join(lines))
        held = self.held()
        self.assertTrue(any("the audit log fails its check" in h and "was edited" in h for h in held), held)

    # A log cut short.

    def log_lines(self):
        return self.e.audit_path.read_text().splitlines(keepends=True)

    def cut(self, lines):
        """Cut the log back to lines, as someone with write access to it could."""
        self.e.audit_path.write_text("".join(lines))

    def assertCutShort(self, held):
        self.assertTrue(any(h.startswith("the audit log fails its check (") and "the log was cut short" in h
                            for h in held), held)

    def test_each_package_entry_moves_the_package_anchor(self):
        self.ship()
        last = json.loads(self.log_lines()[-1])
        anchor = json.loads(ck.check_audit.package_anchor(self.e.audit_path).read_text())
        self.assertEqual(anchor, {"seq": last["seq"], "hash": last["hash"]})
        self.assertEqual(last["kind"], "package.answered")

    def ticking(self):
        """Give the engine a clock a second further on at each reading, so two requests get
        two queue items, as they would minutes apart."""
        start, n = self.run.datetime(2026, 12, 1, tzinfo=self.run.timezone.utc), iter(range(10 ** 6))
        self.e.clock = lambda: start + self.run.timedelta(seconds=next(n))

    def test_a_log_cut_before_a_later_denial_doesnt_bring_back_an_earlier_approval(self):
        self.ticking()
        approved = self.ship()
        before = self.log_lines()
        denied = self.approve(self.request(), "denied", reason="no longer for this team")
        self.assertNotEqual(denied["id"], approved["package"]["item"])
        self.cut(before)
        self.e.item_path(denied["id"]).unlink()
        with mock.patch.object(ck.check_audit, "check_packages", return_value=[]):
            self.assertEqual(self.held(), [])  # without the anchor, the earlier approval lets the use through
        held = self.held()
        self.assertCutShort(held)
        errs, _ = pa.check(self.packs, self.e.audit_path)
        self.assertTrue(any("the log was cut short" in e for e in errs), errs)

    def test_a_log_cut_before_an_approval_holds_the_use(self):
        self.pack()
        item = self.request()
        before = self.log_lines()
        self.approve(item)
        self.cut(before)
        self.assertCutShort(self.held())

    def test_a_log_cut_before_a_revocation_holds_the_use(self):
        released = self.ship()
        before = self.log_lines()
        rev = pa.revoke(self.e, "web-discovery", released["id"], "retired", REVIEWER, packs=self.packs)
        self.cut(before)
        path = pa.results_file("web-discovery", self.packs)
        path.write_text("".join(l for l in path.read_text().splitlines(keepends=True) if rev["id"] not in l))
        self.assertCutShort(self.held())

    def test_a_package_anchor_moved_back_holds_the_use(self):
        self.pack()
        item = self.request()
        first = json.loads(self.log_lines()[-1])
        self.approve(item)
        ck.check_audit.package_anchor(self.e.audit_path).write_text(
            json.dumps({"seq": first["seq"], "hash": first["hash"]}))
        held = self.held()
        self.assertTrue(any("the package anchor was moved back" in h for h in held), held)

    def test_a_failure_between_the_anchor_and_a_revocation_holds_the_use(self):
        released = self.ship()
        full = OSError(28, "No space left on device")
        with mock.patch.object(self.run.check_audit, "write_entry", side_effect=full):  # the engine's copy
            with self.assertRaisesRegex(ValueError, "is recorded and new use is held, but its audit entry"):
                pa.revoke(self.e, "web-discovery", released["id"], "retired", REVIEWER, packs=self.packs)
        path = pa.results_file("web-discovery", self.packs)
        path.write_text("".join(l for l in path.read_text().splitlines(keepends=True) if "-release-2" not in l))
        self.assertCutShort(self.held())  # the revocation record is gone, and the anchor still shows it

    def test_a_log_that_cant_be_read_stops_a_revocation_with_its_record_kept(self):
        released = self.ship()
        self.e.audit_path.write_bytes(self.e.audit_path.read_bytes() + b"\xff\n")
        with self.assertRaisesRegex(ValueError, "is recorded and new use is held, but its audit entry"):
            pa.revoke(self.e, "web-discovery", released["id"], "retired", REVIEWER, packs=self.packs)

    def test_a_removed_package_anchor_holds_the_use(self):
        self.ship()
        ck.check_audit.package_anchor(self.e.audit_path).unlink()
        held = self.held()
        self.assertTrue(any("the package anchor was removed" in h for h in held), held)
        errs, _ = pa.check(self.packs, self.e.audit_path)
        self.assertTrue(any("the package anchor was removed" in e for e in errs), errs)

    def test_nothing_about_packages_is_written_to_a_log_cut_short(self):
        self.ship()
        before = self.log_lines()
        denied = self.approve(self.request(), "denied", reason="no longer for this team")
        self.cut(before)
        self.e.item_path(denied["id"]).unlink()
        anchor = ck.check_audit.package_anchor(self.e.audit_path).read_text()
        with self.assertRaisesRegex(self.run.EngineError, "the log was cut short; nothing about packages"):
            self.request()  # a new entry would chain onto the cut and move the anchor past it
        self.assertEqual(self.log_lines(), before)
        self.assertEqual(ck.check_audit.package_anchor(self.e.audit_path).read_text(), anchor)
        self.assertCutShort(self.held())

    def test_a_logged_revocation_holds_a_shared_install(self):
        released = self.ship()
        rev = pa.revoke(self.e, "web-discovery", released["id"], "retired", REVIEWER, packs=self.packs)
        path = pa.results_file("web-discovery", self.packs)
        path.write_text("".join(l for l in path.read_text().splitlines(keepends=True) if rev["id"] not in l))
        held = pa.install_holds("web-discovery", "codex", USE, "project", "proj_web", self.e.queue_dir,
                                self.e.audit_path, **self.kw())
        self.assertTrue(any("removed or edited" in h for h in held), held)

    def test_revoking_touches_nothing_installed_or_connected(self):
        released = self.ship()
        installed = self.tmp / "project" / ".agents" / "skills" / "discover-outcomes"
        shutil.copytree(self.hives / "skills-hive/skills/discover-outcomes", installed)
        mcp = self.tmp / "project" / ".codex-mcp.json"
        mcp.write_text('{"servers": {"git": {}}}\n')
        before = sorted(p.read_bytes() for p in (self.tmp / "project").rglob("*") if p.is_file())
        pa.revoke(self.e, "web-discovery", released["id"], "retired", REVIEWER, packs=self.packs)
        self.assertEqual(sorted(p.read_bytes() for p in (self.tmp / "project").rglob("*") if p.is_file()), before)

    def test_a_revocation_needs_a_reason_and_an_existing_release(self):
        released = self.ship()
        with self.assertRaises(ValueError):
            pa.revoke(self.e, "web-discovery", released["id"], " ", REVIEWER, packs=self.packs)
        with self.assertRaises(ValueError):
            pa.revoke(self.e, "web-discovery", "no-such-release", "x", REVIEWER, packs=self.packs)

    # Target qualification and the seven states.

    def test_a_pack_its_target_cant_carry_is_held(self):
        self.pack(rules=["queen-charter"])
        self.approve(self.request())
        held = self.held()
        self.assertTrue(any("isn't qualified for codex: required components don't carry (rules queen-charter)" in h
                            for h in held), held)

    def test_the_seven_states_stay_apart_and_approval_grants_nothing(self):
        self.ship()
        rows = dict(pa.states("web-discovery", "codex", USE, "project", "proj_web", self.e.items(None),
                              self.tmp / "project", **self.kw(), audit=self.e.audit_path))
        self.assertEqual(list(rows), list(pa.STATES))
        self.assertTrue(rows["discoverable"].startswith("yes"))
        self.assertEqual(rows["approved"], "yes, on these exact contents")
        self.assertIn("host's assignment", rows["assigned"])
        self.assertTrue(rows["installed"].startswith("no install record"))
        self.assertIn("never by this approval", rows["authorized"])
        self.assertIn("not decided here", rows["enabled"])
        self.assertIn("not decided here", rows["connected"])


WRITES = ("append_audit", "append_package")  # the engine's methods that append an entry
FORWARDS = WRITES + ("append",)  # check_audit's own append, which those wrap


class AuditKinds(unittest.TestCase):
    """Every kind an audit entry is written with is one check_audit knows. A kind it doesn't
    know fails the check, and a log that fails holds every shared install, so a writer that
    starts using a new kind before check_audit.KINDS has it would hold every install from a
    healthy log. The kinds are read from the writers' source, so a new one fails here before
    it is ever written; a kind the test can't work out from the source fails too."""

    def kinds(self, path):
        """The kinds the script at path writes, from each audit write in it: a call to the
        engine's append_audit or append_package (or a name bound to either), or to
        check_audit.append or check_audit.append_package. A kind that comes in as a parameter,
        as Engine.audit's does, is read from every call of its function."""
        tree = ast.parse(path.read_text(encoding="utf-8"))
        funcs = {f.name: f for f in ast.walk(tree) if isinstance(f, ast.FunctionDef)}
        found = set()

        def within(node):
            """The innermost function node is in."""
            return max((f for f in funcs.values() if f.lineno <= node.lineno <= f.end_lineno),
                       key=lambda f: f.lineno)

        def called(call):
            f = call.func
            if isinstance(f, ast.Attribute):
                if isinstance(f.value, ast.Name) and f.value.id == "check_audit":
                    return f.attr if f.attr in ("append", "append_package") else None
                return f.attr
            return f.id if isinstance(f, ast.Name) else None

        def args_at(name, index, keyword):
            """The arguments given for one parameter at every call of the function name, each
            with the function that makes the call."""
            out = []
            for call in (c for c in ast.walk(tree) if isinstance(c, ast.Call) and called(c) == name):
                method = isinstance(call.func, ast.Attribute)
                given = [k.value for k in call.keywords if k.arg == keyword]
                at = index - 1 if method else index
                out += [(a, within(call)) for a in given or call.args[at:at + 1]]
            self.assertTrue(out, f"{path.name}: {name} is never called with its {keyword}")
            return out

        def values(node, func):
            """The strings node can be, inside func, or a failure naming what can't be read."""
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                return {node.value}
            if isinstance(node, ast.IfExp):
                return values(node.body, func) | values(node.orelse, func)
            if isinstance(node, ast.JoinedStr):
                out = {""}
                for part in node.values:
                    each = {part.value} if isinstance(part, ast.Constant) else values(part.value, func)
                    out = {a + b for a in out for b in each}
                return out
            if isinstance(node, ast.Name):
                params = [a.arg for a in func.args.args]
                if node.id in params:
                    return set().union(*(values(a, caller) for a, caller in
                                         args_at(func.name, params.index(node.id), node.id)))
                for c in ast.walk(func):  # a name checked against a tuple: if x not in ("a", "b")
                    if (isinstance(c, ast.Compare) and isinstance(c.left, ast.Name) and c.left.id == node.id
                            and isinstance(c.ops[0], (ast.In, ast.NotIn)) and isinstance(c.comparators[0], ast.Tuple)):
                        return set().union(*(values(e, func) for e in c.comparators[0].elts))
            self.fail(f"{path.name}:{node.lineno}: can't tell which audit kind this is: {ast.unparse(node)}")

        def entry_kind(node, func):
            if isinstance(node, ast.Name):  # entry = {"kind": ...}, appended later
                bound = [a.value for a in ast.walk(func) if isinstance(a, ast.Assign) and isinstance(a.value, ast.Dict)
                         and any(isinstance(t, ast.Name) and t.id == node.id for t in a.targets)]
                if bound:
                    node = bound[0]
            if isinstance(node, ast.Dict):
                for k, v in zip(node.keys, node.values):
                    if isinstance(k, ast.Constant) and k.value == "kind":
                        return values(v, func)
            self.fail(f"{path.name}:{node.lineno}: can't read the audit entry {ast.unparse(node)}")

        for func in funcs.values():
            aliases = {t.id for a in ast.walk(func) if isinstance(a, ast.Assign)
                       for t in a.targets if isinstance(t, ast.Name)
                       and any(isinstance(n, ast.Attribute) and n.attr in WRITES for n in ast.walk(a.value))}
            for call in (c for c in ast.walk(func) if isinstance(c, ast.Call)):
                name = called(call)
                if (name in FORWARDS or name in aliases) and func.name not in WRITES and call.args:
                    if name == "append" and not (isinstance(call.func, ast.Attribute)
                                                 and isinstance(call.func.value, ast.Name)
                                                 and call.func.value.id == "check_audit"):
                        continue  # a list's append
                    found |= entry_kind(call.args[-1], func)
        return found

    def test_every_kind_written_is_known_to_check_audit(self):
        known = set(ck.check_audit.KINDS)
        writers = {
            "workflows-hive/scripts/run.py": {"package.requested", "package.answered", "package.revoked",
                                              "run.completed", "run.failed", "team.answered", "drift.answered"},
            "agents-hive/scripts/rollback.py": {"rollback"},
            "agents-hive/scripts/trust_eval.py": {"eval.ran"},
        }
        for rel, expected in writers.items():
            with self.subTest(writer=rel):
                kinds = self.kinds(HIVES / rel)
                self.assertLessEqual(expected, kinds, "the scan missed writes it should find")
                self.assertEqual(set(), kinds - known, f"{rel} writes kinds check_audit.KINDS doesn't know")

    def test_no_other_script_writes_the_audit_log(self):
        """The writers above are all there are: a new one has to join that list."""
        listed = {"workflows-hive/scripts/run.py", "agents-hive/scripts/rollback.py",
                  "agents-hive/scripts/trust_eval.py", "knowledge-hive/scripts/check_audit.py"}
        writes = re.compile(r"\b(append_audit|append_package|check_audit\.append)\(|\.audit\(")
        found = {str(p.relative_to(HIVES)) for p in HIVES.glob("*/scripts/**/*.py")
                 if writes.search(p.read_text(encoding="utf-8"))}
        self.assertEqual(set(), found - listed, "a script writes the audit log that this test doesn't scan")

    def test_an_unknown_kind_fails(self):
        script = self.tmp_script('''
class Engine:
    def go(self, entry):
        self.append_audit({"kind": "brand.new", "x": 1})
''')
        self.assertEqual({"brand.new"}, self.kinds(script))
        self.assertNotIn("brand.new", ck.check_audit.KINDS)

    def test_a_kind_it_cant_read_fails(self):
        script = self.tmp_script('''
def go(e, kind):
    e.append_audit({"kind": KIND_FROM_SOMEWHERE})
''')
        with self.assertRaisesRegex(AssertionError, "can't tell which audit kind"):
            self.kinds(script)

    def tmp_script(self, text):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        (d / "writer.py").write_text(text, encoding="utf-8")
        return d / "writer.py"


if __name__ == "__main__":
    unittest.main()
