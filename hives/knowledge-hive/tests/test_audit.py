"""Tests for the audit log: its hash rules, the verifier's reports, and the run records' anchors.

Standard library only. Run from the repo root:
  python3 -B -m unittest discover -s hives/knowledge-hive/tests
"""
import hashlib
import importlib.util
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HIVE = Path(__file__).resolve().parent.parent


def load(name):
    spec = importlib.util.spec_from_file_location(name, HIVE / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


audit = load("check_audit")
knowledge = load("check_knowledge")


class Log(unittest.TestCase):
    """Writes a five-entry log for one run, with the run's record anchored to its last entry."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.log = self.tmp / "audit.jsonl"
        self.runs = self.tmp / "runs"
        self.runs.mkdir()
        written = [audit.append(self.log, {"kind": "run.started", "runId": "run_1"})]
        for sid in ("read", "count"):
            written.append(audit.append(self.log, {"kind": "step.decided", "runId": "run_1", "step": sid,
                                                   "decision": "allowed", "rules": []}))
        written.append(audit.append(self.log, {"kind": "run.completed", "runId": "run_1"}))
        written.append(audit.append(self.log, {"kind": "approval.answered", "runId": "run_2", "step": "s1",
                                               "decision": "approved", "by": "usr_7f3a"}))
        self.anchor("run_1", written[3])
        self.anchor("run_2", written[4])

    def anchor(self, run_id, entry):
        (self.runs / f"{run_id}.json").write_text(json.dumps(
            {"runId": run_id, "audit": {"seq": entry["seq"], "hash": entry["hash"]}}))

    def lines(self):
        return self.log.read_text().splitlines()

    def rewrite(self, lines):
        self.log.write_text("".join(line + "\n" for line in lines))

    def errors(self):
        return audit.check(self.log, self.runs)

    def assertReported(self, text):
        errors = self.errors()
        self.assertTrue(errors and text in errors[0], f"expected {text!r} first in {errors}")


class HashRules(Log):
    def test_a_written_log_checks(self):
        self.assertEqual(self.errors(), [])
        self.assertEqual([json.loads(line)["seq"] for line in self.lines()], [1, 2, 3, 4, 5])

    def test_the_first_prev_is_the_genesis_value(self):
        self.assertEqual(json.loads(self.lines()[0])["prev"], "sha256:" + "0" * 64)

    def test_each_hash_is_the_canonical_digest_of_the_entry_without_it(self):
        for line in self.lines():
            entry = json.loads(line)
            body = {k: v for k, v in entry.items() if k != "hash"}
            canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            self.assertEqual(entry["hash"], "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest())

    def test_each_prev_is_the_hash_before_it(self):
        entries = [json.loads(line) for line in self.lines()]
        for before, after in zip(entries, entries[1:]):
            self.assertEqual(after["prev"], before["hash"])


class Tampering(Log):
    def test_an_edited_entry_is_reported_at_its_line(self):
        lines = self.lines()
        lines[1] = lines[1].replace('"allowed"', '"denied"')
        self.rewrite(lines)
        self.assertReported("audit.jsonl:2: entry 2 was edited")

    def test_an_edited_entry_with_its_hash_recomputed_is_reported_at_the_next(self):
        lines = self.lines()
        entry = json.loads(lines[1])
        entry["decision"] = "denied"
        entry["hash"] = audit.entry_hash(entry)
        lines[1] = json.dumps(entry)
        self.rewrite(lines)
        self.assertReported("audit.jsonl:3: entry 3's prev isn't entry 2's hash")

    def test_a_removed_entry_is_reported(self):
        self.rewrite(self.lines()[:2] + self.lines()[3:])
        self.assertReported("audit.jsonl:3: entry 3 is missing: seq jumps from 2 to 4")

    def test_an_inserted_entry_is_reported(self):
        lines = self.lines()
        self.rewrite(lines[:3] + [lines[1]] + lines[3:])
        self.assertReported("audit.jsonl:4: entry 2 comes after entry 3")

    def test_reordered_entries_are_reported(self):
        lines = self.lines()
        lines[1], lines[2] = lines[2], lines[1]
        self.rewrite(lines)
        self.assertReported("audit.jsonl:2: entry 2 is missing: seq jumps from 1 to 3")

    def test_a_removed_first_entry_is_reported(self):
        self.rewrite(self.lines()[1:])
        self.assertReported("audit.jsonl:1: entry 1 is missing")

    def test_a_log_cut_short_is_caught_by_a_run_record(self):
        self.rewrite(self.lines()[:4])
        self.assertEqual(audit.check(self.log), [])  # the chain alone can't show it
        self.assertReported("ends at entry 4, before run run_2's last entry 5; the log was cut short")

    def test_a_log_rewritten_whole_is_caught_by_a_run_record(self):
        self.log.unlink()
        audit.append(self.log, {"kind": "run.started", "runId": "run_1"})
        for _ in range(4):
            audit.append(self.log, {"kind": "run.started", "runId": "run_3"})
        self.assertReported("entry 4 isn't the one run run_1 recorded; the log was rewritten")

    def package(self):
        """Append a package request and answer, anchored as the engine anchors them, and
        return the log's lines before them."""
        before = self.lines()
        cfg, item = "sha256:" + "1" * 64, "sha256:" + "2" * 64
        audit.append_anchored(self.log, {"kind": "package.requested", "package": cfg, "item": item})
        audit.append_anchored(self.log, {"kind": "package.answered", "package": cfg, "item": item,
                                         "decision": "denied", "by": "usr_7f3a", "via": "cli"})
        return before

    def test_the_package_anchor_sits_beside_the_log(self):
        self.assertEqual(audit.package_anchor(self.log), self.tmp / "audit.packages.json")

    def test_a_log_with_its_package_anchor_passes(self):
        self.package()
        self.assertEqual(self.errors(), [])

    def test_a_log_cut_short_is_caught_by_the_package_anchor(self):
        self.rewrite(self.package())
        self.assertEqual(audit.check_text(self.log.read_text())[0], [])  # the chain alone can't show it
        self.assertEqual(audit.check(self.log),
                         ["audit.jsonl: ends at entry 5, before its last approval entry 7; the log was cut short"])

    def test_a_log_rewritten_whole_is_caught_by_the_package_anchor(self):
        self.package()
        self.log.unlink()
        for _ in range(7):
            audit.append(self.log, {"kind": "run.started", "runId": "run_3"})
        self.assertEqual(audit.check(self.log),
                         ["audit.jsonl: entry 7 isn't the one the approval anchor recorded; the log was rewritten"])

    def test_a_removed_package_anchor_is_caught(self):
        self.package()
        audit.package_anchor(self.log).unlink()
        self.assertEqual(audit.check(self.log), ["audit.packages.json: missing, though audit.jsonl holds package, "
                                                 "team or quality entries; the approval anchor was removed"])

    def test_a_log_without_package_entries_needs_no_package_anchor(self):
        self.assertEqual(audit.check(self.log), [])

    def test_an_unreadable_package_anchor_is_caught(self):
        self.package()
        audit.package_anchor(self.log).write_text("{not json")
        self.assertEqual(audit.check(self.log), ["audit.packages.json: not a readable approval anchor"])
        audit.package_anchor(self.log).write_text(json.dumps({"seq": "7"}))
        self.assertEqual(audit.check(self.log), ["audit.packages.json: audit must be {seq, hash}"])

    def test_a_package_anchor_moved_back_is_caught(self):
        before = self.package()
        first = json.loads(self.lines()[len(before)])
        audit.package_anchor(self.log).write_text(json.dumps({"seq": first["seq"], "hash": first["hash"]}))
        self.assertEqual(audit.check(self.log), ["audit.packages.json: records entry 6, but entry 7 is a later "
                                                 "package, team or quality entry; the approval anchor was moved back, "
                                                 "or a writer that doesn't keep it wrote that entry"])

    def test_team_and_quality_entries_are_anchored_like_package_entries(self):
        """#519: a log cut after a team or quality entry, one with such entries and no anchor,
        and an anchor behind one, all fail, as they do for package entries."""
        for kind in ("team", "quality"):
            with self.subTest(kind=kind):
                self.log.unlink()
                audit.anchor_path(self.log).unlink(missing_ok=True)
                cfg, item = "sha256:" + "1" * 64, "sha256:" + "2" * 64
                audit.append(self.log, {"kind": "run.started", "runId": "run_1"})
                audit.append_anchored(self.log, {"kind": f"{kind}.requested", kind: cfg, "item": item})
                audit.append_anchored(self.log, {"kind": f"{kind}.answered", kind: cfg, "item": item,
                                                 "decision": "denied", "by": "usr_7f3a", "via": "cli"})
                self.assertEqual(audit.check(self.log), [])
                whole = self.lines()
                self.rewrite(whole[:-1])
                self.assertEqual(audit.check(self.log),
                                 ["audit.jsonl: ends at entry 2, before its last approval entry 3; the log was cut short"])
                self.rewrite(whole)
                audit.anchor_path(self.log).unlink()  # as a log from before the anchor covered teams has none
                self.assertTrue(audit.check(self.log)[0].endswith("the approval anchor was removed"))
                first = json.loads(whole[1])
                audit.anchor_path(self.log).write_text(json.dumps({"seq": first["seq"], "hash": first["hash"]}))
                self.assertIn("the approval anchor was moved back, or a writer that doesn't keep it wrote that entry",
                              audit.check(self.log)[0])

    def test_append_anchored_writes_only_the_kinds_the_anchor_covers(self):
        with self.assertRaisesRegex(audit.AuditError, "isn't one the approval anchor covers"):
            audit.append_anchored(self.log, {"kind": "run.started", "runId": "run_1"})
        self.assertIs(audit.append_package, audit.append_anchored)  # its former name still works

    def test_append_refuses_the_kinds_the_anchor_covers(self):
        """#522: written with append, such an entry wouldn't move the anchor, and the log
        would fail its check from then on."""
        before = self.log.read_bytes()
        for kind in sorted(audit.ANCHORED_KINDS):
            with self.subTest(kind=kind):
                with self.assertRaisesRegex(audit.AuditError, "moves the approval anchor; write it with append_anchored"):
                    audit.append(self.log, {"kind": kind, "package": "sha256:" + "1" * 64, "item": "sha256:" + "2" * 64})
        self.assertEqual(self.log.read_bytes(), before)
        self.assertFalse(audit.anchor_path(self.log).exists())

    def test_append_package_moves_the_anchor_to_the_entry(self):
        cfg, item = "sha256:" + "1" * 64, "sha256:" + "2" * 64
        entry = audit.append_package(self.log, {"kind": "package.requested", "package": cfg, "item": item})
        self.assertEqual(json.loads(audit.package_anchor(self.log).read_text()),
                         {"seq": entry["seq"], "hash": entry["hash"]})
        self.assertEqual(self.errors(), [])

    @unittest.skipIf(audit.os.name == "nt", "Windows can't flush a folder")
    def test_append_package_flushes_the_anchors_folder_before_the_entry(self):
        order, real_open, real_write = [], audit.os.open, audit.write_entry
        def opened(path, flags, *a):
            if Path(path) == self.tmp:
                order.append("folder")
            return real_open(path, flags, *a)
        with mock.patch.object(audit.os, "open", side_effect=opened), \
                mock.patch.object(audit, "write_entry", side_effect=lambda f, e: (order.append("entry"),
                                                                                  real_write(f, e))):
            audit.append_package(self.log, {"kind": "package.requested", "package": "sha256:" + "1" * 64,
                                            "item": "sha256:" + "2" * 64})
        self.assertEqual(order, ["folder", "entry"])

    def test_append_package_refuses_a_log_that_fails_its_check(self):
        cfg, item = "sha256:" + "1" * 64, "sha256:" + "2" * 64
        before = self.package()
        whole = self.log.read_text()
        self.rewrite(before + self.lines()[len(before):-1])  # cut the package answer off the end
        cut = self.log.read_text()
        with self.assertRaisesRegex(audit.AuditError, "the log was cut short; nothing about packages, teams or quality is written"):
            audit.append_package(self.log, {"kind": "package.requested", "package": cfg, "item": item})
        self.assertEqual(self.log.read_text(), cut)
        self.log.write_text(whole)
        audit.package_anchor(self.log).unlink()
        with self.assertRaisesRegex(audit.AuditError, "the approval anchor was removed"):
            audit.append_package(self.log, {"kind": "package.requested", "package": cfg, "item": item})
        self.assertEqual(self.log.read_text(), whole)
        self.assertFalse(audit.package_anchor(self.log).exists())
        self.log.write_bytes(self.log.read_bytes() + b"\xff\n")
        with self.assertRaisesRegex(audit.AuditError, "isn't UTF-8"):
            audit.append_package(self.log, {"kind": "package.requested", "package": cfg, "item": item})

    def test_a_failure_between_the_anchor_and_the_entry_holds_rather_than_hides(self):
        cfg, item = "sha256:" + "1" * 64, "sha256:" + "2" * 64
        real = audit.write_entry
        audit.write_entry = lambda f, e: (_ for _ in ()).throw(OSError(28, "No space left on device"))
        try:
            with self.assertRaises(OSError):
                audit.append_package(self.log, {"kind": "package.revoked", "package": cfg, "record": item,
                                                "by": "usr_7f3a", "via": "cli"})
        finally:
            audit.write_entry = real
        self.assertEqual(audit.check(self.log),
                         ["audit.jsonl: ends at entry 5, before its last approval entry 6; the log was cut short"])

    def test_only_the_first_break_is_reported(self):
        lines = self.lines()
        lines[1] = lines[1].replace('"allowed"', '"denied"')
        lines[3] = lines[3].replace('"run.completed"', '"run.failed"')
        self.rewrite(lines)
        self.assertEqual(len(self.errors()), 1)


class Format(Log):
    def append_raw(self, **fields):
        last = json.loads(self.lines()[-1])
        entry = {"seq": last["seq"] + 1, "at": "2026-10-26T12:00:00Z", "prev": last["hash"], **fields}
        entry["hash"] = audit.entry_hash(entry)
        self.log.write_text(self.log.read_text() + json.dumps(entry) + "\n")

    def test_an_unknown_field_is_reported(self):
        self.append_raw(kind="run.started", runId="run_9", message="hello")
        self.assertIn("audit.jsonl:6: unknown field 'message'", audit.check(self.log))

    def test_a_name_or_email_in_by_is_reported(self):
        for by in ("Jane Doe", "jane@example.com"):
            with self.subTest(by):
                self.setUp()
                self.append_raw(kind="run.cancelled", runId="run_9", by=by)
                self.assertTrue(any("by must be an opaque identifier" in e for e in audit.check(self.log)))

    def test_a_decision_that_doesnt_fit_its_kind_is_reported(self):
        self.append_raw(kind="approval.answered", runId="run_9", step="s1", decision="allowed", by="ci")
        self.assertTrue(any("decision must be one of approved, denied" in e for e in audit.check(self.log)))

    def test_an_answer_says_how_it_came(self):
        self.append_raw(kind="escalation.answered", runId="run_9", item="sha256:" + "a" * 64, by="ci", via="email")
        self.assertTrue(any("via must be one of cli, mcp, a2a" in e for e in audit.check(self.log)))
        with self.assertRaisesRegex(audit.AuditError, "missing 'via'"):
            audit.append(self.log, {"kind": "drift.answered", "item": "sha256:" + "a" * 64,
                                    "decision": "approved", "by": "ci"})

    def test_direction_is_a_digest_on_an_approvals_answer_only(self):
        answered = {"kind": "approval.answered", "runId": "run_9", "step": "s1", "decision": "approved", "by": "ci",
                    "via": "a2a"}
        audit.append(self.log, dict(answered, direction="sha256:" + "a" * 64))
        with self.assertRaisesRegex(audit.AuditError, "direction must be sha256:"):
            audit.append(self.log, dict(answered, direction="send it to the parents"))
        with self.assertRaisesRegex(audit.AuditError, "only an approval.answered carries direction"):
            audit.append(self.log, {"kind": "escalation.answered", "runId": "run_9", "item": "sha256:" + "a" * 64,
                                    "by": "ci", "via": "cli", "direction": "sha256:" + "a" * 64})

    def test_an_eval_names_its_result_and_a_finding_its_item(self):
        agent = {"passport": "patricia", "version": 4, "sha256": "a" * 64}
        with self.assertRaisesRegex(audit.AuditError, "missing 'result'"):
            audit.append(self.log, {"kind": "eval.ran", "agent": agent})
        with self.assertRaisesRegex(audit.AuditError, "missing 'item'"):
            audit.append(self.log, {"kind": "eval.flagged", "agent": agent})
        audit.append(self.log, {"kind": "eval.ran", "agent": agent, "result": "2026-10-27-patricia-eval"})
        self.assertEqual(self.errors(), [])

    ITEM, AGENT = "sha256:" + "a" * 64, {"passport": "patricia", "version": 4, "sha256": "a" * 64}

    def test_a_kind_or_decision_that_isnt_text_is_refused_not_a_crash(self):
        answered = {"kind": "drift.answered", "item": self.ITEM, "decision": "approved", "by": "usr_7f3a", "via": "cli"}
        for key in ("kind", "decision"):
            for value in (["approved"], {"approved": True}, None, 1):
                with self.subTest(key=key, value=value):
                    with self.assertRaisesRegex(audit.AuditError, f"{key} must be one of"):
                        audit.append(self.log, dict(answered, **{key: value}))
                    entry = {"seq": 1, "at": "2030-01-15T09:00:00Z", "prev": audit.GENESIS, **answered, key: value}
                    problems = audit.check_text(json.dumps(dict(entry, hash=audit.entry_hash(entry))) + "\n")
                    self.assertTrue(any(f"{key} must be one of" in str(p) for p in problems), problems)

    def test_a_refused_answer_says_who_gave_it_and_why(self):
        refused = {"kind": "answer.refused", "item": self.ITEM, "decision": "approved", "by": "usr_7f3a",
                   "via": "mcp", "why": "not-named"}
        for key in ("item", "decision", "by", "via", "why"):
            with self.subTest(missing=key), self.assertRaisesRegex(audit.AuditError, f"missing '{key}'"):
                audit.append(self.log, {k: v for k, v in refused.items() if k != key})
        for key, value, why in (("decision", "answered", "decision must be one of approved, denied"),
                                ("by", "jane@example.com", "by must be an opaque identifier"),
                                ("why", "Jane isn't an approver", "why must be one of not-named, not-verified"),
                                ("why", ["not-named"], "why must be one of")):
            with self.subTest(bad=key, value=value), self.assertRaisesRegex(audit.AuditError, why):
                audit.append(self.log, dict(refused, **{key: value}))
        with self.assertRaisesRegex(audit.AuditError, "only an answer.refused carries why"):
            audit.append(self.log, dict(refused, kind="drift.answered"))
        audit.append(self.log, refused)
        audit.append(self.log, dict(refused, decision="denied", why="not-verified"))
        self.assertEqual(self.errors(), [])

    def test_refusal_says_why_an_approval_doesnt_take_an_answer(self):
        named = {"approvers": ["usr_7f3a"], "identity": "recorded"}
        for approval, by, why in ((named, "usr_7f3a", None), (named, "usr_other", "not-named"), (named, None, "not-named"),
                                  (dict(named, identity="verified"), "usr_7f3a", "not-verified"),
                                  (dict(named, identity="verified"), "usr_other", "not-named"),
                                  ({"approvers": ["usr_7f3a"]}, "usr_7f3a", "not-verified"), ({}, "usr_7f3a", "not-named"),
                                  ({"approvers": "usr_7f3a_and_more"}, "usr_7f3a", "not-named"), (None, "u", "not-named")):
            with self.subTest(approval=approval, by=by):
                self.assertEqual(audit.refusal(approval, by), why)

    def test_a_refused_answer_backs_no_answer(self):
        config = "sha256:" + "c" * 64
        entry = {"kind": "answer.refused", "team": config, "item": self.ITEM, "decision": "approved",
                 "by": "usr_7f3a", "via": "cli", "why": "not-named"}
        item = {"id": self.ITEM, "source": {"config": config},
                "answer": {"decision": "approved", "by": "usr_7f3a", "via": "cli"}}
        self.assertFalse(audit.answer_logged([entry], "team", item))
        self.assertTrue(audit.answer_logged([dict(entry, kind="team.answered")], "team", item))

    def test_an_answer_can_say_how_it_was_verified(self):
        # A fingerprint as ssh-keygen prints one: 43 base64 characters, unpadded.
        proof = {"method": "ssh-sk-touch", "key": "SHA256:" + "aB3+/" * 8 + "xyz", "signature": "sha256:" + "b" * 64}
        config = "sha256:" + "c" * 64
        answered = {"item": self.ITEM, "decision": "approved", "by": "usr_7f3a", "via": "cli"}
        drift = dict(answered, kind="drift.answered", agent=self.AGENT)
        for bad in ({k: v for k, v in proof.items() if k != "method"}, dict(proof, note="hello"),
                    dict(proof, method="password"), dict(proof, method=["ssh-key"]),
                    dict(proof, key="ssh-ed25519 AAAA jane@example.com"), dict(proof, key=proof["key"] + "="),
                    dict(proof, signature="-----BEGIN SSH SIGNATURE-----"), dict(proof, key=[proof["key"]]),
                    dict(proof, key=None), dict(proof, signature=[proof["signature"]]), dict(proof, signature=None),
                    "ssh-sk-touch", True, None):
            with self.subTest(bad=bad), self.assertRaisesRegex(audit.AuditError, "verified must be"):
                audit.append(self.log, dict(drift, verified=bad))
        for kind, extra in (("approval.answered", {"runId": "run_9", "step": "s1"}),
                            ("answer.refused", {"why": "not-verified"})):
            with self.subTest(kind=kind), self.assertRaisesRegex(audit.AuditError, "carry verified"):
                audit.append(self.log, {**answered, "kind": kind, **extra, "verified": proof})
        with self.assertRaisesRegex(audit.AuditError, "carry verified"):
            audit.append_anchored(self.log, dict(answered, kind="package.answered", package=config, verified=proof))
        for method in ("ssh-key", "ssh-sk-touch", "ssh-sk-pin"):  # spelled out, so dropping one fails here
            audit.append(self.log, dict(drift, verified=dict(proof, method=method)))
        for kind in ("team", "quality"):
            audit.append_anchored(self.log, {**answered, "kind": f"{kind}.answered", kind: config, "verified": proof})
        self.assertEqual(self.errors(), [])

    def test_a_finding_goes_with_its_result_on_the_entry_that_sends_it(self):
        found = {"agent": self.AGENT, "item": self.ITEM, "result": "2026-10-27-patricia-eval"}
        for kind, finding in (("drift", "cost"), ("eval.flagged", "drift"), ("eval.flagged", "slow"),
                              ("drift", ["drift"])):
            with self.subTest(kind=kind, finding=finding), self.assertRaisesRegex(audit.AuditError, "finding must be"):
                audit.append(self.log, dict(found, kind=kind, finding=finding))
        for kind, findings in audit.FINDINGS.items():
            entry = dict(found, kind=kind, finding=findings[0])
            for key in ("result", "finding"):
                with self.subTest(kind=kind, missing=key), self.assertRaisesRegex(audit.AuditError, "or neither"):
                    audit.append(self.log, {k: v for k, v in entry.items() if k != key})
        with self.assertRaisesRegex(audit.AuditError, "carry finding"):
            audit.append(self.log, {"kind": "eval.ran", "agent": self.AGENT, "result": found["result"],
                                    "finding": "drift"})
        for kind, findings in audit.FINDINGS.items():
            for finding in findings:
                audit.append(self.log, dict(found, kind=kind, finding=finding))
        self.assertEqual(self.errors(), [])

    def test_the_log_knows_every_finding_a_result_can_record(self):
        self.assertEqual(sorted(f for fs in audit.FINDINGS.values() for f in fs), sorted(knowledge.FINDINGS))

    def test_a_log_from_before_the_new_fields_still_checks(self):
        config = "sha256:" + "c" * 64
        answered = {"item": self.ITEM, "decision": "approved", "by": "ci", "via": "cli"}
        for kind in ("drift", "eval.flagged"):
            audit.append(self.log, {"kind": kind, "agent": self.AGENT, "item": self.ITEM})
        audit.append(self.log, dict(answered, kind="drift.answered", agent=self.AGENT))
        for kind in ("team", "quality"):
            audit.append_anchored(self.log, {**answered, "kind": f"{kind}.answered", kind: config})
        self.assertEqual(self.errors(), [])

    def test_a_rollback_names_who_did_it_its_record_and_what_it_rolled_back(self):
        record = "sha256:" + "b" * 64
        with self.assertRaisesRegex(audit.AuditError, "missing 'record'"):
            audit.append(self.log, {"kind": "rollback", "runId": "run_1", "step": "read", "by": "ci", "via": "cli"})
        with self.assertRaisesRegex(audit.AuditError, "names the run it rolled back"):
            audit.append(self.log, {"kind": "rollback", "by": "ci", "via": "cli", "record": record})
        with self.assertRaisesRegex(audit.AuditError, "record must be sha256"):
            audit.append(self.log, {"kind": "rollback", "runId": "run_1", "by": "ci", "via": "cli",
                                    "record": "the provider was down"})
        audit.append(self.log, {"kind": "rollback", "runId": "run_1", "step": "read", "by": "ci", "via": "cli",
                                "record": record})
        audit.append(self.log, {"kind": "rollback", "agent": {"passport": "patricia", "version": 7,
                                "sha256": "a" * 64}, "by": "ci", "via": "cli", "record": record})
        self.assertEqual(self.errors(), [])

    def test_a_delegation_names_both_passports_the_grant_and_the_context_passed(self):
        barry = {"passport": "barry", "version": 4, "sha256": "a" * 64}
        explore = {"passport": "explore", "version": 1, "sha256": "c" * 64}
        entry = {"kind": "delegation", "runId": "run_1", "step": "map", "agent": barry, "delegate": explore,
                 "grant": "sha256:" + "d" * 64, "context": ["sha256:" + "e" * 64]}
        for key in ("agent", "delegate", "grant", "context"):
            with self.subTest(missing=key), self.assertRaisesRegex(audit.AuditError, f"missing '{key}'"):
                audit.append(self.log, {k: v for k, v in entry.items() if k != key})
        for key, value, why in (("delegate", {"passport": "explore"}, "delegate must be"),
                                ("grant", "fs.read", "grant must be sha256"),
                                ("context", ["the whole conversation"], "context must be a list of digests")):
            with self.subTest(bad=key), self.assertRaisesRegex(audit.AuditError, why):
                audit.append(self.log, dict(entry, **{key: value}))
        audit.append(self.log, entry)
        audit.append(self.log, dict(entry, context=[]))
        self.assertEqual(self.errors(), [])

    def test_a_budget_refusal_names_its_step_or_its_turn(self):
        with self.assertRaisesRegex(audit.AuditError, "names the step or the turn"):
            audit.append(self.log, {"kind": "budget.refused", "runId": "run_1"})
        audit.append(self.log, {"kind": "budget.refused", "runId": "run_1", "step": "read"})
        audit.append(self.log, {"kind": "budget.refused", "runId": "run_1", "turn": "t1"})
        self.assertEqual(self.errors(), [])

    def test_the_writer_refuses_an_entry_that_doesnt_fit(self):
        with self.assertRaisesRegex(audit.AuditError, "missing 'by'"):
            audit.append(self.log, {"kind": "run.cancelled", "runId": "run_9"})
        self.assertEqual(len(self.lines()), 5)

    def test_the_writer_refuses_a_log_whose_last_line_is_cut_off(self):
        self.log.write_text(self.log.read_text() + '{"seq": 6, "at"')
        with self.assertRaisesRegex(audit.AuditError, "last line is incomplete"):
            audit.append(self.log, {"kind": "run.started", "runId": "run_9"})


class InKnowledge(Log):
    def test_a_knowledge_directory_checks_its_audit_log(self):
        k = self.tmp / "knowledge"
        k.mkdir()
        (k / "STATE.md").write_text((HIVE / "templates" / "knowledge" / "STATE.md").read_text())
        lines = self.lines()
        (k / "audit.jsonl").write_text("".join(line + "\n" for line in lines))
        self.assertEqual(knowledge.check(k), [])
        lines[1] = lines[1].replace('"allowed"', '"denied"')
        (k / "audit.jsonl").write_text("".join(line + "\n" for line in lines))
        self.assertEqual(knowledge.check(k), ["audit.jsonl:2: entry 2 was edited: its hash doesn't match its contents"])


class RequestOrder(Log):
    """Which request for one configuration is the latest: the one whose request entry the
    log wrote last, whatever its createdAt says, and when the log can't say."""

    CFG, OTHER = "sha256:" + "a" * 64, "sha256:" + "b" * 64

    def item(self, n, created, present="first"):
        return {"id": f"sha256:{n:064x}", "kind": "team", "source": {"team": "triage", "config": self.CFG},
                "present": {"review": present}, "createdAt": created}

    def ask(self, item, config=None):
        return audit.append_anchored(self.log, {"kind": "team.requested", "team": config or self.CFG,
                                                "item": item["id"]})

    def order(self, items):
        entries, _ = audit.chained_entries(self.log)
        return [i["id"] for i in audit.in_request_order(items, entries, "team", self.CFG)]

    def unordered(self, items):
        entries, problems = audit.chained_entries(self.log)
        return audit.unordered(items, entries, problems, "team", self.CFG, self.log)

    def current(self, items):
        return [i["id"] for i in audit.current(items, audit.chained_entries(self.log)[0], "team", self.CFG)]

    def since_start(self, seconds):
        """A createdAt the given seconds after the log's first entry (before it, if negative)."""
        start = audit.datetime.datetime.strptime(json.loads(self.lines()[0])["at"], audit.STAMP)
        return (start + audit.datetime.timedelta(seconds=seconds)).strftime(audit.STAMP)

    def test_every_request_kind_is_one_the_log_knows(self):
        for entry_kind, field in audit.REQUESTS.values():
            self.assertIn(field, audit.KINDS[entry_kind])

    def test_the_log_orders_requests_whatever_their_creation_time(self):
        a, b = self.item(1, "2099-01-01T00:00:02Z"), self.item(2, "2099-01-01T00:00:01Z")
        self.ask(a)
        self.ask(b)
        self.assertEqual(self.order([b, a]), [a["id"], b["id"]])
        self.assertEqual(self.unordered([b, a]), [])

    def test_an_item_the_log_doesnt_name_is_never_the_latest_and_holds(self):
        named, unnamed, other = self.item(1, "2099-01-01T00:00:00Z"), self.item(2, "2099-01-01T00:00:00Z"), \
            self.item(3, "2099-01-01T00:00:01Z")
        self.ask(named)
        self.ask(other, config=self.OTHER)  # an entry for another configuration doesn't name it
        self.assertEqual(self.order([named, unnamed, other]), [unnamed["id"], other["id"], named["id"]])
        self.assertEqual(self.unordered([named, unnamed, other]),
                         [f"request {i['id']} isn't in the audit log, so which request is the latest can't be told"
                          for i in (unnamed, other)])

    def test_a_break_between_two_requests_holds(self):
        a, b = self.item(1, "2099-01-01T00:00:00Z"), self.item(2, "2099-01-01T00:00:01Z")
        self.ask(a)
        self.ask(b)
        lines = self.lines()
        last = json.loads(lines[-1])
        last["team"] = self.OTHER  # B's entry edited: the chain breaks there
        self.rewrite(lines[:-1] + [json.dumps(last)])
        entries, problems = audit.chained_entries(self.log)
        self.assertNotIn(b["id"], [e.get("item") for e in entries])
        self.assertEqual(self.order([a, b]), [b["id"], a["id"]])  # B reads as never asked
        held = self.unordered([a, b])
        self.assertEqual(len(held), 1)
        self.assertIn("the audit log fails its check", held[0])

    def test_a_log_cut_before_the_last_request_holds(self):
        a, b = self.item(1, "2099-01-01T00:00:00Z"), self.item(2, "2099-01-01T00:00:01Z")
        self.ask(a)
        self.ask(b)
        self.rewrite(self.lines()[:-1])  # the chain is whole, but B's entry is gone
        self.assertEqual(audit.chained_entries(self.log)[1],
                         ["audit.jsonl: ends at entry 6, before its last approval entry 7; the log was cut short"])
        last = json.loads(self.lines()[-1])  # with the approval anchor moved back too, the request still holds
        audit.anchor_path(self.log).write_text(json.dumps({"seq": last["seq"], "hash": last["hash"]}))
        self.assertEqual(audit.chained_entries(self.log)[1], [])
        self.assertEqual(self.unordered([a, b]),
                         [f"request {b['id']} isn't in the audit log, so which request is the latest can't be told"])

    def test_a_request_from_before_the_log_began_no_longer_counts(self):
        """A log a person archived took its requests' entries with it: they no longer count,
        whatever their answers, and a request asked again in the new log decides."""
        old, planted, new = self.item(1, "2000-01-01T00:00:00Z"), self.item(2, "2020-01-01T00:00:00Z", "x"), \
            self.item(3, "2099-01-01T00:00:00Z")
        self.assertEqual(self.current([old, planted]), [])
        self.ask(new)
        self.assertEqual(self.current([new, old, planted]), [new["id"]])
        self.assertEqual(self.unordered([new]), [])

    def test_copies_moved_past_the_logs_start_follow_the_request_they_copy(self):
        """The same request made three times in the second before an archive takes that
        second and the next two, so two of its copies are no earlier than the new log's start."""
        copies = [self.item(n, self.since_start(n - 2)) for n in (1, 2, 3)]
        other = self.item(4, self.since_start(0), present="second")  # not a copy: its entry was lost
        self.assertEqual(self.current(copies + [other]), [other["id"]])
        held = self.unordered([other])
        self.assertEqual(len(held), 1)
        self.assertIn(f"request {other['id']} isn't in the audit log", held[0])
        gap = [self.item(5, self.since_start(-1)), self.item(6, self.since_start(1))]  # a second apart from no copy
        self.assertEqual(self.current(gap), [gap[1]["id"]])

    def test_a_named_request_always_counts(self):
        named = self.item(1, "2000-01-01T00:00:00Z")
        self.ask(named)
        self.assertEqual(self.current([named]), [named["id"]])

    def test_without_a_readable_log_requests_hold(self):
        self.log.unlink()
        self.assertEqual(audit.chained_entries(self.log), (None, []))
        a, b = self.item(1, "2099-01-01T00:00:00Z"), self.item(2, "2099-01-01T00:00:01Z")
        self.assertEqual(self.order([a, b]), [a["id"], b["id"]])
        self.assertEqual(self.unordered([a, b]),
                         [f"there's no readable audit log at {self.log}, so which request is the latest can't be told"])
        self.assertEqual(self.unordered([]), [])  # nothing to order is never held


class AnswerLogged(unittest.TestCase):
    """answer_logged: a person's answer counts only when the log backs it (#497)."""

    def item(self, kind="team", **answer):
        return {"id": "sha256:" + "1" * 64, "kind": kind, "source": {"config": "sha256:" + "2" * 64},
                "answer": dict({"decision": "approved", "by": "usr_a", "via": "cli"}, **answer)}

    def entry(self, of="team", **fields):
        return dict({"kind": f"{of}.answered", of: "sha256:" + "2" * 64, "item": "sha256:" + "1" * 64,
                     "decision": "approved", "by": "usr_a", "via": "cli"}, **fields)

    def test_a_matching_entry_backs_the_answer_for_each_kind(self):
        for kind in ("team", "quality", "package"):
            self.assertTrue(audit.answer_logged([self.entry(kind)], kind, self.item(kind)), kind)

    def test_any_difference_or_no_log_leaves_it_unbacked(self):
        item = self.item()
        self.assertFalse(audit.answer_logged(None, "team", item))
        self.assertFalse(audit.answer_logged([], "team", item))
        for change in ({"decision": "denied"}, {"by": "usr_b"}, {"via": "mcp"}, {"item": "sha256:" + "3" * 64},
                       {"team": "sha256:" + "3" * 64}, {"kind": "quality.answered"}):
            self.assertFalse(audit.answer_logged([self.entry(**change)], "team", item), change)


class Tampered(unittest.TestCase):
    """tampered: the queue is a copy of what the log wrote, so an edited or missing item holds (#497)."""

    def item(self, use="a use"):
        item = {"kind": "team", "source": {"team": "t", "config": "sha256:" + "2" * 64, "use": use},
                "present": {}, "createdAt": "2026-12-13T00:00:00Z"}
        return dict(item, id=audit.digest(item))

    def named(self, *items):
        return [{"kind": "team.requested", "team": "sha256:" + "2" * 64, "item": i["id"], "seq": n}
                for n, i in enumerate(items)]

    def check(self, items, entries):
        return audit.tampered(items, entries, "team", "sha256:" + "2" * 64, lambda i: i["source"].get("team") == "t")

    def test_an_intact_queue_the_log_names_is_clean(self):
        a = self.item()
        self.assertTrue(audit.intact(a))
        self.assertEqual(self.check([a], self.named(a)), [])
        self.assertEqual(self.check([a], None), [])

    def test_an_edited_item_or_a_missing_one_holds(self):
        a, b = self.item(), self.item("another use")
        moved = dict(a, source=dict(a["source"], use="another use"))
        self.assertFalse(audit.intact(moved))
        self.assertTrue(any("was edited after it was written" in h for h in self.check([moved], self.named(a))))
        self.assertTrue(any("was edited after it was written" in h for h in self.check([moved], None)))
        missing = self.check([a], self.named(a, b))
        self.assertEqual(len(missing), 1)
        self.assertIn(f"names queue item {b['id']}", missing[0])
        self.assertIn("When the queue no longer matches the log", missing[0])
        self.assertIn("have a person restore", missing[0])
        self.assertNotIn("moving this item", missing[0])
        self.assertIn("archive the log, moving this item with it, and ask again",
                      self.check([moved], self.named(a))[0])

    def test_an_id_that_isnt_text_holds_and_never_stops_the_check(self):
        a, config = self.item(), "sha256:" + "2" * 64
        log = [dict(e, at="2026-12-13T00:00:00Z") for e in self.named(a)]
        for bad in (["x"], {"x": 1}, None, 7):
            with self.subTest(id=bad):
                odd = dict(a, id=bad, createdAt="2026-12-12T00:00:00Z")
                held = self.check([a, odd], log)
                self.assertEqual(len(held), 1)
                self.assertIn(f"queue item {bad} was edited after it was written", held[0])
                theirs = dict(odd, source=dict(odd["source"], team="another"))
                self.assertEqual(self.check([a, theirs], log), [], "another team's item holds only that team")
                self.assertEqual(audit.in_request_order([a, odd], log, "team", config), [odd, a])
                self.assertEqual(audit.current([a, odd], log, "team", config), [a, odd], "never dropped as an old one")
                odd, later = dict(odd, createdAt="2026-12-12T23:59:59Z"), dict(odd, createdAt=log[0]["at"])
                self.assertEqual(audit.current([a, odd, later], log, "team", config), [a, odd, later],
                                 "nor one made again in the log's first second")
                self.assertEqual(len(audit.unordered([a, odd], log, [], "team", config, "log")), 1)

    def test_asking_again_holds_but_a_copy_or_an_archive_clears_it(self):
        """The recovery plugins-hive's README gives (#520)."""
        a, again = self.item(), self.item("asked again")
        edited = dict(a, source=dict(a["source"], use="another use"))
        log = self.named(a, again)  # the log goes on naming a after the use is asked for again
        self.assertNotEqual(self.check([edited, again], log), [])
        self.assertNotEqual(self.check([again], log), [])
        self.assertEqual(self.check([a, again], log), [])  # a restored from a copy
        self.assertNotEqual(self.check([edited], []), [])  # a new log alone: the edited item still holds
        self.assertEqual(self.check([], []), [])  # a new log, the edited item archived with the old one
        self.assertEqual(self.check([again], self.named(again)), [])  # then asked again on the new log


if __name__ == "__main__":
    unittest.main()
