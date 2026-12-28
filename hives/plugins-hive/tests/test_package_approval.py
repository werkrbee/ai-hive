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
import contextlib
import functools
import importlib.util
import io
import json
import os
import shlex
import shutil
import signal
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

    harness = None  # an install approval for this harness, instead of a package approval for codex

    def kw(self):
        return {"hives": self.hives, "packs": self.packs}

    def held(self, scope="project", audience="proj_web", use=USE, target="codex"):
        return pa.held("web-discovery", None if self.harness else target, use, scope, audience, self.e.items(None),
                       **self.kw(), audit=self.e.audit_path, harness=self.harness)

    def request(self, scope="project", audience="proj_web", target="codex", review="PR with its Patricia verdict"):
        return pa.request(self.e, "web-discovery", None if self.harness else target, USE, scope, audience, OWNER,
                          review, **self.kw(), harness=self.harness)

    def approve(self, item, decision="approved", reason=None):
        return self.e.answer_item(item["id"], decision, by=REVIEWER, reason=reason)

    def record(self, scope="project", audience="proj_web"):
        return pa.record("web-discovery", None if self.harness else "codex", USE, scope, audience, OWNER,
                         self.e.items(None), **self.kw(), audit=self.e.audit_path, harness=self.harness)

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
        with mock.patch.object(self.run.check_audit, "append_anchored", side_effect=full):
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

    # The latest request is the one the audit log wrote last.

    def same_second(self, *answers):
        """Request A three times in one second, then B, with other review text, a real second
        later, so B's createdAt sorts before A's last; then answer A's last item and B."""
        self.pack()
        at = self.run.datetime(2026, 12, 9, 15, 30, tzinfo=self.run.timezone.utc)
        self.e.clock = lambda: at
        a = [self.request() for _ in range(3)]
        at += self.run.timedelta(seconds=1)
        b = self.request(review="PR with a second Patricia verdict")
        self.assertEqual([i["createdAt"][-3:] for i in a + [b]], ["00Z", "01Z", "02Z", "01Z"])
        for item, (decision, reason) in zip((a[-1], b), answers):
            self.approve(item, decision, reason=reason)
        return a, b

    def install_holds(self):
        """install.py's question, which is always an install approval for one harness."""
        return pa.install_holds("web-discovery", self.harness, USE, "project", "proj_web", self.e.queue_dir,
                                self.e.audit_path, **self.kw())

    def test_the_latest_request_is_the_one_the_log_wrote_last_whatever_its_creation_time(self):
        self.harness = "codex"
        a, b = self.same_second(("approved", None), ("denied", "the second review found a problem"))
        items = self.e.items(None)
        mine = pa.asked(items, "web-discovery", a[0]["source"]["config"], USE, "project", "proj_web")
        self.assertEqual(mine[-1]["id"], a[-1]["id"])  # createdAt order alone takes A's approval
        held = self.held()
        self.assertTrue(any(f"its approval {b['id']} was denied" in h for h in held), held)
        with self.assertRaisesRegex(ValueError, "was denied"):
            self.record()
        self.assertEqual(self.install_holds(), held)
        rows = pa.states("web-discovery", None, USE, "project", "proj_web", items, **self.kw(),
                         audit=self.e.audit_path, harness=self.harness)
        self.assertIn(f"its approval {b['id']} was denied", rows[1][1])

    def test_the_record_cites_the_request_the_log_wrote_last(self):
        a, b = self.same_second(("approved", None), ("approved", None))
        with mock.patch.object(pa, "chained", wraps=pa.chained) as read:
            entry = self.record()
        self.assertEqual(read.call_count, 1)  # the item it cites is the one held() checked
        self.assertEqual(entry["package"]["item"], b["id"])
        self.assertIn({"kind": "note", "text": "review: PR with a second Patricia verdict"}, entry["evidence"])
        self.assertEqual(self.held(), [])

    def forge(self, item, created="2099-01-01T00:00:00Z", **answer):
        """Write a queue item that gives its own ID but that the engine never wrote: item's
        request, created at created, with item's answer changed by answer."""
        forged = {k: item[k] for k in ("kind", "source", "present", "agent")}
        forged.update(createdAt=created, expiresAt=None, status="answered", answer=dict(item["answer"], **answer))
        forged["id"] = ck.check_audit.digest({k: forged[k] for k in ("kind", "source", "present", "createdAt")})
        self.e.write(self.e.item_path(forged["id"]), forged)
        self.assertTrue(pa.intact(forged))
        return forged

    def test_an_approval_the_log_doesnt_name_is_never_the_latest(self):
        self.pack()
        denied = self.approve(self.request(), "denied", reason="not for this team")
        forged = self.forge(denied, decision="approved", reason=None)
        held = self.held()
        self.assertTrue(any(f"its approval {denied['id']} was denied" in h for h in held), held)
        self.assertEqual([h for h in held if forged["id"] in h], [self.unnamed(forged)])

    @staticmethod
    def unnamed(item):
        return f"request {item['id']} isn't in the audit log, so which request is the latest can't be told"

    def test_a_request_the_log_doesnt_name_holds_the_use_until_it_is_moved_out(self):
        self.harness = "codex"
        self.pack()
        approved = self.approve(self.request())
        for answer in ({"decision": "denied", "reason": "forged"}, {"decision": "approved"}):
            forged = self.forge(approved, **answer)
            with self.subTest(answer=answer):
                self.assertEqual(self.held(), [self.unnamed(forged)])
                self.assertEqual(self.install_holds(), [self.unnamed(forged)])
                with self.assertRaisesRegex(ValueError, "isn't in the audit log"):
                    self.record()
            self.e.item_path(forged["id"]).unlink()
        self.assertEqual(self.record()["package"]["item"], approved["id"])
        self.assertEqual((self.held(), self.install_holds()), ([], []))

    def test_a_persons_approval_of_a_request_nobody_made_releases_nothing(self):
        self.harness = "codex"
        self.pack()
        asked = self.request()
        self.e.item_path(asked["id"]).unlink()
        self.e.audit_path.unlink()
        ck.check_audit.anchor_path(self.e.audit_path).unlink()
        # The log begins with something else, and only then is the item put in the queue.
        self.e.drift({"passport": "barry", "version": 8, "sha256": "e" * 64}, "eval_1", {})
        forged = self.forge(dict(asked, answer={}))
        self.e.write(self.e.item_path(forged["id"]), dict(forged, status="open", answer=None))
        self.approve(forged)  # as a person misled by it would, through the queue: the log has the answer
        self.assertIsNone(pa.answer_logged(pa.chained(self.e.audit_path)[0], None, self.e.item(forged["id"])))
        self.assertEqual(self.held(), [self.unnamed(forged)])
        self.assertEqual(self.install_holds(), [self.unnamed(forged)])
        with self.assertRaisesRegex(ValueError, "isn't in the audit log"):
            self.record()
        self.assertFalse(pa.results_file("web-discovery", self.packs).exists())

    def test_a_request_from_before_the_log_was_archived_doesnt_count(self):
        self.pack()
        clock, self.e.clock = self.e.clock, lambda: self.run.datetime(2026, 1, 1, tzinfo=self.run.timezone.utc)
        old = self.approve(self.request(), "denied", reason="not yet")
        for path in (self.e.audit_path, ck.check_audit.anchor_path(self.e.audit_path)):
            path.rename(path.with_name(f"archived-{path.name}"))
        self.e.clock = clock
        new = self.request()
        self.assertFalse(any(old["id"] in h for h in self.held()), self.held())
        self.approve(new)
        self.assertEqual(self.record()["package"]["item"], new["id"])
        self.assertEqual(self.held(), [])

    def test_a_log_entry_for_another_configuration_doesnt_name_an_item(self):
        self.pack()
        approved = self.approve(self.request())
        forged = self.forge(approved, decision="denied", reason="forged")
        ck.check_audit.append_package(self.e.audit_path, {"kind": "package.requested", "package": "sha256:" + "0" * 64,
                                                          "item": forged["id"]})
        self.assertEqual(ck.check_audit.check(self.e.audit_path), [])
        self.assertEqual(self.held(), [self.unnamed(forged)])

    def test_nothing_the_status_command_prints_can_look_like_another_line(self):
        args = ["--state-dir", str(self.tmp / "runs"), "status", "web-discovery", "--harness", "claude-code", "--use", "u",
                "--scope", "project", "--audience", "proj_web"]
        for made, shown in (({"return_value": [("a", "b"), ("approved", "no\nyes\x1b[8m")]}, "approved      no\\nyes\\x1b[8m\n"),
                            ({"side_effect": ValueError("no\nyes\x1b[8m")}, "no\\nyes\\x1b[8m\n")):
            with self.subTest(shown), mock.patch.object(pa, "states", **made), \
                    contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(out):
                self.assertEqual(pa.main(args), 1)
                self.assertTrue(out.getvalue().endswith(shown), out.getvalue())
                self.assertNotIn("\x1b", out.getvalue())

    def test_a_corrupted_queue_item_stops_the_check(self):
        self.ship()
        denied = self.approve(self.request(), "denied", reason="no longer for this team")
        self.e.item_path(denied["id"]).write_text("{not json}")
        with self.assertRaisesRegex(ValueError, "can't be read"):
            pa.queue_items(self.e.queue_dir)
        for bad in ([], *({k: v for k, v in denied.items() if k != gone} for gone in ("id", "kind", "status", "createdAt")),
                    dict(denied, createdAt=5), dict(denied, createdAt=["x"])):
            self.e.item_path(denied["id"]).write_text(json.dumps(bad))
            with self.subTest(bad=str(bad)[:60]), self.assertRaisesRegex(ValueError, "isn't an item"):
                pa.queue_items(self.e.queue_dir)
        self.e.item_path(denied["id"]).unlink()
        (self.tmp / "elsewhere").write_text(json.dumps(denied))
        for link in (os.symlink, os.link):
            link(self.tmp / "elsewhere", self.e.item_path(denied["id"]))
            with self.assertRaisesRegex(ValueError, "is a link|by a hard link"):
                pa.queue_items(self.e.queue_dir)
            self.e.item_path(denied["id"]).unlink()
        if hasattr(os, "mkfifo"):  # reading one would wait forever
            def stop(*_):
                raise AssertionError("it waited on a named pipe")

            self.addCleanup(signal.signal, signal.SIGALRM, signal.signal(signal.SIGALRM, stop))
            self.addCleanup(signal.alarm, 0)
            signal.alarm(20)
            os.mkfifo(self.e.item_path(denied["id"]))
            with self.assertRaisesRegex(ValueError, "isn't a regular file"):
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

    def test_knowledge_hives_checks_want_a_target_or_a_harness_not_both(self):
        released = self.ship()
        path = pa.results_file("web-discovery", self.packs)
        both = dict(released["package"], harness="claude-code")
        neither = {k: v for k, v in released["package"].items() if k != "target"}
        harness = dict(neither, harness="claude-code")
        for pkg, ok in ((both, False), (neither, False), (harness, True)):
            with self.subTest(fields=sorted(set(pkg) & {"target", "harness"})):
                path.write_text(json.dumps(dict(released, package=pkg)) + "\n")
                errs = []
                ck.check_results(path, errs.append)
                self.assertEqual(not any("either its export target or its install harness" in e for e in errs),
                                 ok, errs)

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

    def test_an_item_whose_id_or_source_cant_be_read_holds_and_doesnt_crash(self):
        self.ship()
        path, = self.e.queue_dir.glob("*.json")
        good = json.loads(path.read_text())
        (path.parent / "copy.json").write_text(json.dumps(dict(good, answer={"decision": "denied", "reason": "a-secret"})))
        for read in (self.held, lambda: pa.queue_items(path.parent)):  # a file named for another item stops both
            with self.assertRaisesRegex(ValueError, "copy.json.*its ID isn't the one its file is named for") as stopped:
                read()
            self.assertNotIn("a-secret", str(stopped.exception))
        given = mock.patch.object(self.run.check_audit, "misnamed", lambda *a: None)
        given.start()  # what decides holds on one it is given, too
        self.addCleanup(given.stop)
        for change in ({"id": {"x": 1}}, {"id": 7}, {"id": None}, {"source": ["x"]}, {"answer": ["x"]}):
            (path.parent / "copy.json").write_text(json.dumps(dict(good, **change)))
            with self.subTest(change=change):
                self.assertTrue(self.held())
                self.assertTrue(self.held(use="another use"))
        self.reference().write_text(self.reference().read_text() + "\nA new rule.\n")
        for bad in ({"x": 1}, 7, None):
            path.write_text(json.dumps(dict(good, id=bad)))
            with self.subTest(changed_contents=bad):
                self.assertTrue(any("whatever the version says" in h for h in self.held()))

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

    def test_a_revoked_configuration_cant_be_approved_again(self):
        released = self.ship()
        pa.revoke(self.e, "web-discovery", released["id"], "revoked by mistake", REVIEWER, packs=self.packs)
        warnings, queued = [], []
        item = pa.request(self.e, "web-discovery", "codex", USE, "project", "proj_web", OWNER,
                          "PR with its Patricia verdict", **self.kw(),
                          warn=lambda m: (warnings.append(m), queued.append(len(self.e.items(None)))))
        self.assertEqual(len(warnings), 1)
        self.assertIn("was revoked", warnings[0])
        self.assertIn("bumping its version to one not used before is enough", warnings[0])
        self.assertEqual(queued, [1], "the warning comes before the request is queued")
        self.assertEqual(item["present"]["revoked"]["reason"], "revoked by mistake",
                         "the person who answers sees the revocation too")
        self.assertIn("can't be approved again", item["present"]["revoked"]["note"])
        self.approve(item)
        reasons = self.held()
        self.assertTrue(any("can't be approved again" in h for h in reasons), reasons)
        with self.assertRaisesRegex(ValueError, "can't be approved again"):
            self.record()

    def test_request_warns_on_stderr_when_the_caller_passes_no_warn(self):
        released = self.ship()
        pa.revoke(self.e, "web-discovery", released["id"], "revoked by mistake", REVIEWER, packs=self.packs)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.request()
        self.assertIn("can't be approved again", err.getvalue())

    def test_going_back_to_a_revoked_versions_contents_brings_the_revocation_back(self):
        released = self.ship()
        pa.revoke(self.e, "web-discovery", released["id"], "a wrong instruction", REVIEWER, packs=self.packs)
        self.pack("1.0.1")
        self.approve(self.request())
        self.record()
        self.assertEqual(self.held(), [])
        self.pack("1.0.0")
        self.assertTrue(any("can't be approved again" in h for h in self.held()))

    def test_a_version_bump_after_a_revocation_is_a_new_configuration_to_approve(self):
        released = self.ship()
        pa.revoke(self.e, "web-discovery", released["id"], "concern since resolved", REVIEWER, packs=self.packs)
        self.pack("1.0.1")
        warnings = []
        item = pa.request(self.e, "web-discovery", "codex", USE, "project", "proj_web", OWNER,
                          "PR with its Patricia verdict", **self.kw(), warn=warnings.append)
        self.assertEqual(warnings, [], "a new configuration carries no revocation")
        self.assertNotIn("revoked", item["present"])
        self.assertNotEqual(item["source"]["config"], released["package"]["config"])
        self.assertTrue(any("is waiting for a person" in h for h in self.held()))
        self.approve(item)
        self.record()
        self.assertEqual(self.held(), [])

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
        with mock.patch.object(ck.check_audit, "check_anchor", return_value=[]):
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
        self.assertTrue(any("the approval anchor was moved back" in h for h in held), held)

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
        self.assertTrue(any("the approval anchor was removed" in h for h in held), held)
        errs, _ = pa.check(self.packs, self.e.audit_path)
        self.assertTrue(any("the approval anchor was removed" in e for e in errs), errs)

    def test_nothing_about_packages_is_written_to_a_log_cut_short(self):
        self.ship()
        before = self.log_lines()
        denied = self.approve(self.request(), "denied", reason="no longer for this team")
        self.cut(before)
        self.e.item_path(denied["id"]).unlink()
        anchor = ck.check_audit.package_anchor(self.e.audit_path).read_text()
        with self.assertRaisesRegex(self.run.EngineError, "the log was cut short; nothing about packages, teams or quality"):
            self.request()  # a new entry would chain onto the cut and move the anchor past it
        self.assertEqual(self.log_lines(), before)
        self.assertEqual(ck.check_audit.package_anchor(self.e.audit_path).read_text(), anchor)
        self.assertCutShort(self.held())

    def test_a_logged_revocation_holds_a_shared_install(self):
        self.harness = "codex"
        released = self.ship()
        rev = pa.revoke(self.e, "web-discovery", released["id"], "retired", REVIEWER, packs=self.packs)
        path = pa.results_file("web-discovery", self.packs)
        path.write_text("".join(l for l in path.read_text().splitlines(keepends=True) if rev["id"] not in l))
        held = self.install_holds()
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


class InstallApproval(unittest.TestCase):
    """An install approval names one harness, and qualifies only where the files the native
    install writes carry every control as written (DESIGN.md, #528). Approval's fixture,
    without running its tests a second time."""
    harness = None
    setUp, pack, kw, held, request, approve, record, ship, install_holds = (
        Approval.setUp, Approval.pack, Approval.kw, Approval.held, Approval.request, Approval.approve,
        Approval.record, Approval.ship, Approval.install_holds)

    def review_pack(self, *harnesses):
        self.pack(harnesses=list(harnesses), skills=["discover-outcomes"], rules=["queen-charter"],
                  agents=["explore", "code-review"])

    def test_claude_code_carries_every_control_so_a_review_pack_can_be_approved(self):
        self.harness = "claude-code"
        self.review_pack("claude-code", "grok-build")
        self.assertEqual([h for h in self.held() if "qualified" in h], [])
        item = self.request()
        self.assertEqual(item["present"]["harness"], "claude-code")
        self.assertNotIn("target", item["present"])
        self.assertTrue(item["present"]["qualified"])
        self.assertEqual({(r["kind"], r["state"]) for r in item["present"]["native"]},
                         {("skills", "carried"), ("rules", "carried"), ("agents", "carried")})
        self.approve(item)
        entry = self.record()
        self.assertEqual(self.held(), [])
        self.assertEqual(self.install_holds(), [])
        pkg = entry["package"]
        self.assertEqual(pkg["harness"], "claude-code")
        self.assertNotIn("target", pkg)
        self.assertEqual({c["category"] for c in pkg["components"]}, {"carried"})
        self.assertEqual(entry["summary"], f"web-discovery 1.0.0 approved for {USE!r} for project proj_web on "
                                           "claude-code, on these exact contents, installed natively; it grants "
                                           "no access")
        self.assertIn("install.py web-discovery --scope project --dir PROJECT --harness claude-code --use "
                      f"{shlex.quote(USE)} --audience proj_web --dry-run", entry["evidence"][-1]["command"])
        errs = []
        ck.check_results(pa.results_file("web-discovery", self.packs), errs.append)
        self.assertEqual(errs, [])

    def test_a_narrowed_or_unconfirmed_tools_list_holds_the_install_whatever_a_person_says(self):
        self.review_pack("claude-code", "grok-build", "github-copilot")
        for harness, state in (("grok-build", "narrowed"), ("github-copilot", "unconfirmed")):
            with self.subTest(harness=harness):
                self.harness = harness
                self.approve(self.request())
                held = self.held()
                self.assertTrue(held[0].startswith(f"it isn't qualified for {harness}: every control must be "
                                                   "enforced there as written"), held)
                self.assertIn(f"agents explore and code-review are {state}", held[0])
                with self.assertRaisesRegex(ValueError, "isn't qualified"):
                    self.record()

    def test_a_harness_the_pack_doesnt_list_is_refused(self):
        self.harness = "codex"
        self.review_pack("claude-code")
        self.assertEqual(self.held(), ["harness codex: the pack doesn't list it (it lists claude-code)"])
        with self.assertRaisesRegex(ValueError, "the pack doesn't list it"):
            self.request()

    def test_a_package_approval_doesnt_open_an_install(self):
        """Approving the codex export says nothing about what the native install writes."""
        self.ship()
        self.assertEqual(self.held(), [])
        self.harness = "codex"
        self.assertTrue(any("no person has approved" in h for h in self.install_holds()))

    def test_a_changed_harness_entry_needs_a_fresh_approval(self):
        self.harness = "claude-code"
        self.review_pack("claude-code")
        self.approve(self.request())
        self.record()
        self.assertEqual(self.held(), [])
        registry = self.tmp / "house" / "harnesses.json"
        reg = json.loads(registry.read_text())
        next(h for h in reg["harnesses"] if h["id"] == "claude-code")["tier"] = "changed"
        registry.write_text(json.dumps(reg))
        self.assertTrue(any("no person has approved" in h for h in self.held()))


ENGINE_WRITES = {"append_audit": ("entry", 0), "append_anchored": ("entry", 0)}  # the engine's
MODULE_WRITES = {"append": ("fields", 1), "append_anchored": ("fields", 1),
                 "append_package": ("fields", 1)}  # check_audit's own, append_package its former name
AUDIT_WRITERS = {  # each script that writes the audit log, and kinds the scan must find there
    "workflows-hive/scripts/run.py": {"package.requested", "package.answered", "package.revoked",
                                      "run.completed", "run.failed", "team.answered", "drift.answered"},
    "agents-hive/scripts/rollback.py": {"rollback"},
    "agents-hive/scripts/trust_eval.py": {"eval.ran"},
    "agents-hive/servers/a2a/hive_a2a/orchestrate.py": {"run.failed"},
}


class Unreadable(Exception):
    """An audit write whose kind can't be worked out from the source."""


class KindScan:
    """The audit entry kinds a set of Python files write, read from their source.

    A write is a call to the engine's append_audit or append_anchored, or to a name bound to
    either, or to check_audit's append or append_anchored (append_package) under any name check_audit or they
    are bound to. Its entry is a dict, given by position or keyword, or a name bound to one.
    Its kind is a string, a conditional or f-string made of them, a name checked against
    tuples of strings, or a parameter. A parameter is read from every call of its function
    in any of the files, the way Engine.audit's kind and Engine.end's status are. Anything
    else raises Unreadable rather than drop out of the scan.

    Its limits: functions are matched by name alone, so a call to an unrelated function of
    the same name is read as well, and one that gives too few arguments to be a call of it
    is passed over. What a call does at run time isn't followed: a writer held under another
    name (finish = e.end), reached through getattr or functools.partial, or only passed as a
    callback isn't seen, and neither is a kind set through entry.update(...) or a new dict
    such as dict(entry, kind=...). Nor is a check_audit bound other than by an import or by
    an assignment from a call that names it or takes what such a call returned.
    """

    def __init__(self, paths):
        self.trees = {p: ast.parse(p.read_text(encoding="utf-8")) for p in paths}
        self.homes = {}  # each function -> its file
        self.scopes = {}  # each call -> the innermost function it's in, or None at module level
        self.calls = {}  # each called name -> [(path, call)]
        for path, tree in self.trees.items():
            self.index(path, tree, None)
        self.followed = {}  # (function, parameter) -> what its calls give

    def index(self, path, node, scope):
        """Note each call's function and name, and each function's file, under node."""
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.homes[child] = path
            if isinstance(child, ast.Call):
                self.scopes[child] = scope
                f = child.func
                name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)
                self.calls.setdefault(name, []).append((path, child))
            inner = child if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else scope
            self.index(path, child, inner)

    def kinds(self):
        """Each (kind, path) written, where path is the file whose source gives the kind."""
        found = set()
        for path, tree in self.trees.items():
            modules, imported = self.check_audit_names(tree)
            for call in (c for c in ast.walk(tree) if isinstance(c, ast.Call)):
                scope = self.scopes[call]
                if scope is not None and scope.name in ENGINE_WRITES:
                    continue  # the engine's own writers pass their caller's entry on
                where = self.write(call, scope or tree, modules, imported)
                if where:
                    found |= self.entry_kind(path, self.argument(path, call, *where), scope)
        return found

    @staticmethod
    def check_audit_names(tree):
        """The names check_audit is bound to in tree, and those its writers are imported as."""
        modules, imported = {"check_audit"}, set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                modules |= {a.asname or a.name for a in n.names if a.name.split(".")[-1] == "check_audit"}
            elif isinstance(n, ast.ImportFrom) and (n.module or "").split(".")[-1] == "check_audit":
                imported |= {a.asname or a.name for a in n.names if a.name in MODULE_WRITES}
        loads = [n for n in ast.walk(tree) if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call)]
        while True:  # a call naming check_audit, or taking what one returned, as importlib's two steps do
            more = {t.id for n in loads for t in n.targets if isinstance(t, ast.Name) and (
                any(isinstance(c, ast.Constant) and "check_audit" in str(c.value) for c in ast.walk(n.value))
                or any(isinstance(a, ast.Name) and a.id in modules
                       for a in n.value.args + [k.value for k in n.value.keywords]))}
            if more <= modules:
                return modules, imported
            modules |= more

    def write(self, call, scope, modules, imported):
        """Where call's entry is, as (keyword, position), if call writes the audit log."""
        f = call.func
        if isinstance(f, ast.Attribute):
            on = f.value
            if f.attr in MODULE_WRITES and (isinstance(on, ast.Name) and on.id in modules
                                            or isinstance(on, ast.Attribute) and on.attr == "check_audit"):
                return MODULE_WRITES[f.attr]
            return ENGINE_WRITES.get(f.attr)
        if isinstance(f, ast.Name) and f.id in imported:
            return MODULE_WRITES["append"]
        if isinstance(f, ast.Name) and f.id in self.aliases(scope):
            return ENGINE_WRITES["append_audit"]
        return None

    @functools.lru_cache(maxsize=None)
    def aliases(self, scope):
        """The names scope binds to one of the engine's writers."""
        return {t.id for a in ast.walk(scope) if isinstance(a, ast.Assign) for t in a.targets
                if isinstance(t, ast.Name)
                and any(isinstance(n, ast.Attribute) and n.attr in ENGINE_WRITES for n in ast.walk(a.value))}

    def argument(self, path, call, keyword, position):
        """The argument call gives at keyword or position."""
        given = [k.value for k in call.keywords if k.arg == keyword]
        if given:
            return given[0]
        starred = any(isinstance(a, ast.Starred) for a in call.args[:position + 1])
        if len(call.args) > position and not starred:
            return call.args[position]
        raise Unreadable(f"{path.name}:{call.lineno}: can't find the audit entry in {ast.unparse(call)}")

    def entry_kind(self, path, node, scope):
        """The (kind, path) pairs the entry node can have."""
        if isinstance(node, ast.Name):
            params = [a.arg for a in scope.args.args] if scope else []
            if node.id in params:  # an entry passed in: read it from every call
                return self.from_calls(scope, node.id, self.entry_kind)
            body = scope or self.trees[path]
            dicts = [a.value for a in ast.walk(body)
                     if isinstance(a, ast.Assign) and isinstance(a.value, ast.Dict)
                     and any(isinstance(t, ast.Name) and t.id == node.id for t in a.targets)]
            later = [a.value for a in ast.walk(body) if isinstance(a, ast.Assign) for t in a.targets
                     if isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name)
                     and t.value.id == node.id
                     and isinstance(t.slice, ast.Constant) and t.slice.value == "kind"]
            if dicts:
                return set().union(*(self.entry_kind(path, d, scope) for d in dicts),
                                   *(self.values(path, v, scope) for v in later))
        if isinstance(node, ast.Dict) and None not in node.keys:
            kinds = [v for k, v in zip(node.keys, node.values)
                     if isinstance(k, ast.Constant) and k.value == "kind"]
            if kinds:
                return self.values(path, kinds[0], scope)
        raise Unreadable(f"{path.name}:{node.lineno}: can't read the kind of the audit entry "
                         f"{ast.unparse(node)}")

    def values(self, path, node, scope):
        """The (string, path) pairs node can be inside scope."""
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return {(node.value, path)}
        if isinstance(node, ast.IfExp):
            return self.values(path, node.body, scope) | self.values(path, node.orelse, scope)
        if isinstance(node, ast.JoinedStr):  # the path is the one that gave the last placeholder
            out = {("", path)}
            for part in node.values:
                each = ({(part.value, None)} if isinstance(part, ast.Constant)
                        else self.values(path, part.value, scope))
                out = {(a + b, q or p) for a, p in out for b, q in each}
            return out
        if isinstance(node, ast.Name):
            params = [a.arg for a in scope.args.args] if scope else []
            if node.id in params:
                return self.from_calls(scope, node.id, self.values)
            tuples = [c.comparators[0] for c in ast.walk(scope or self.trees[path])
                      if isinstance(c, ast.Compare) and isinstance(c.left, ast.Name) and c.left.id == node.id
                      and isinstance(c.ops[0], (ast.In, ast.NotIn))
                      and isinstance(c.comparators[0], (ast.Tuple, ast.List, ast.Set))]
            if tuples:  # every tuple it's checked against, whichever way
                return set().union(*(self.values(path, e, scope) for t in tuples for e in t.elts))
        raise Unreadable(f"{path.name}:{node.lineno}: can't tell which audit kind this is: "
                         f"{ast.unparse(node)}")

    def from_calls(self, func, param, read):
        """What read gives for the argument to func's param at every call of func by name. A
        function never called passes nothing on."""
        key = (id(func), param)
        if key in self.followed:
            return self.followed[key]  # worked out already, or a recursive call, which adds nothing
        self.followed[key] = set()
        names = [a.arg for a in func.args.args]
        defaults = dict(zip(names[len(names) - len(func.args.defaults):], func.args.defaults))
        out = set()
        for path, call in self.calls.get(func.name, []):
            bound = isinstance(call.func, ast.Attribute) and names[:1] in (["self"], ["cls"])
            index = names.index(param) - bound
            given = [k.value for k in call.keywords if k.arg == param]
            if given or len(call.args) > index:
                out |= read(path, (given or call.args)[0 if given else index], self.scopes[call])
            elif (any(k.arg is None for k in call.keywords)
                  or any(isinstance(a, ast.Starred) for a in call.args)):
                raise Unreadable(f"{path.name}:{call.lineno}: can't tell the {param} given to {func.name} "
                                 f"in {ast.unparse(call)}")
            elif param in defaults and len(call.args) + bound >= len(names) - len(defaults):
                out |= read(self.homes[func], defaults[param], None)  # the call leaves it at its default
        self.followed[key] = out
        return out


def scripts(hives):
    """Every Python file under hives that isn't a test."""
    return sorted(p for p in hives.rglob("*.py")
                  if not {"tests", "__pycache__", "node_modules"} & set(p.relative_to(hives).parts))


class AuditKinds(unittest.TestCase):
    """Every kind an audit entry is written with is one check_audit knows. A kind it doesn't
    know fails the check, and a log that fails holds every shared install, so a writer that
    starts using a new kind before check_audit.KINDS has it would hold every install from a
    healthy log. The kinds are read from the source of every script in the hives, so a new
    one fails here before it is ever written, and so does a kind the scan can't work out. It
    doesn't ask that every kind in KINDS is still written: one that no longer is stays there,
    so logs written before still pass."""

    def scan(self, paths):
        try:
            return KindScan(paths).kinds()
        except Unreadable as e:
            self.fail(str(e))

    def test_every_kind_written_is_known_to_check_audit(self):
        by_file = {}
        for kind, path in self.scan(scripts(HIVES)):
            by_file.setdefault(path.relative_to(HIVES).as_posix(), set()).add(kind)
        self.assertEqual(set(), set(by_file) - set(AUDIT_WRITERS),
                         "these scripts write the audit log; add them to AUDIT_WRITERS")
        for rel, expected in AUDIT_WRITERS.items():
            with self.subTest(writer=rel):
                self.assertLessEqual(expected, by_file.get(rel, set()),
                                     "the scan missed writes it should find")
                self.assertEqual(set(), by_file[rel] - set(ck.check_audit.KINDS),
                                 f"{rel} writes kinds check_audit.KINDS doesn't know")

    def written(self, **files):
        """The kinds the scan finds in files given as name=source."""
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        for name, text in files.items():
            (d / f"{name}.py").write_text(text, encoding="utf-8")
        return {(k, p.stem) for k, p in KindScan(sorted(d.glob("*.py"))).kinds()}

    ENGINE = (
        "class Engine:\n"
        "    def end(self, run, status, **fields):\n"
        "        self.audit(run, f'run.{status}')\n"
        "    def audit(self, run, kind, **fields):\n"
        "        entry = {'kind': kind}\n"
        "        self.append_audit(entry)\n"
        "    def append_audit(self, entry):\n"
        "        return check_audit.append(self.path, entry)\n")

    def test_it_finds_writes_wherever_and_however_they_are_made(self):
        cases = {
            "a literal": ("e.append_audit({'kind': 'k.new'})", {("k.new", "w")}),
            "an entry by keyword": ("e.append_audit(entry={'kind': 'k.kw'})", {("k.kw", "w")}),
            "check_audit's fields by keyword": ("check_audit.append(p, fields={'kind': 'k.f'})",
                                                {("k.f", "w")}),
            "a write at module level": ("check_audit.append(p, {'kind': 'k.mod'})", {("k.mod", "w")}),
            "an async function": ("async def go(e):\n    e.append_anchored({'kind': 'k.async'})",
                                  {("k.async", "w")}),
            "an aliased import": ("import check_audit as ca\nca.append(p, {'kind': 'k.as'})",
                                  {("k.as", "w")}),
            "a from-import": ("from check_audit import append\nappend(p, {'kind': 'k.from'})",
                              {("k.from", "w")}),
            "a loaded module": ("audit_log = load('check_audit.py')\naudit_log.append(p, {'kind': 'k.load'})",
                                {("k.load", "w")}),
            "a kind set later": ("def go(e):\n    entry = {'kind': 'k.a'}\n    entry['kind'] = 'k.b'\n"
                                 "    e.append_audit(entry)", {("k.a", "w"), ("k.b", "w")}),
            "every tuple it's checked against": (
                "def go(e, item):\n    kind = item['kind']\n    if kind in ('x',):\n        pass\n"
                "    if kind not in ('y', 'z'):\n        raise ValueError\n"
                "    e.append_audit({'kind': f'{kind}.answered'})",
                {("x.answered", "w"), ("y.answered", "w"), ("z.answered", "w")}),
            "a kind passed to the engine from another file": ("e.end(run, 'paused')", {("run.paused", "w")}),
            "an engine call by keyword": ("e.audit(run, kind='k.audit')", {("k.audit", "w")}),
            "importlib's two steps": (
                "spec = importlib.util.spec_from_file_location('check_audit', PATH)\n"
                "audit = importlib.util.module_from_spec(spec)\naudit.append(p, {'kind': 'k.spec'})",
                {("k.spec", "w")}),
            "a kind left at its default": (
                "class Notes:\n    def note(self, run, kind='k.default'):\n        self.audit(run, kind)\n"
                "    def go(self, run):\n        self.note(run)", {("k.default", "w")}),
            "a class method": (
                "class Notes:\n    @classmethod\n    def note(cls, e, kind):\n"
                "        e.append_audit({'kind': kind})\nNotes.note(e, 'k.cls')", {("k.cls", "w")}),
        }
        for name, (source, expected) in cases.items():
            with self.subTest(name):
                self.assertLessEqual(expected, self.written(engine=self.ENGINE, w=source))

    def test_it_refuses_what_it_cant_read(self):
        cases = {
            "a name from elsewhere": "e.append_audit({'kind': KIND_FROM_SOMEWHERE})",
            "a kind through **": "e.end(run, **{'status': 'paused'})",
            "a dict spread into the entry": "e.append_audit({'kind': 'k', **more})",
            "an entry built by a call": "e.append_audit(dict(kind='k'))",
            "no entry at all": "check_audit.append(p)",
        }
        for name, source in cases.items():
            with self.subTest(name), self.assertRaises(Unreadable):
                self.written(engine=self.ENGINE, w=source)

    def test_a_kind_check_audit_doesnt_know_shows(self):
        self.assertNotIn("run.paused", ck.check_audit.KINDS)
        self.assertIn(("run.paused", "w"), self.written(engine=self.ENGINE, w="e.end(run, 'paused')"))


if __name__ == "__main__":
    unittest.main()
