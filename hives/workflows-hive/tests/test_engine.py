"""Tests for the engine as a library: open runs that grow, model turns, crashes, cancel,
the audit log, passports and actor IDs.

Run from the repo root: python3 -m unittest discover -s hives/workflows-hive/tests
"""
import contextlib
import functools
import io
import json
import shutil
import threading
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from argparse import Namespace
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))
import run as engine  # noqa: E402

LINEUP = "hives/rules-hive/examples/lineup-etiquette/policy.json"


def calls(path):
    """The lines a stub model or worker appended to path, one per call."""
    return path.read_text().splitlines() if path.exists() else []


def starts_then_hangs(inp, _key, _cap):
    """A capped worker that leaves a receipt, as one that had reached a service would, then hangs."""
    Path(inp["receipt"]).write_text("started")
    time.sleep(60)


def echoes(path, inp, key, _cap):
    """logged's echo, as a worker that can be sent to a process of its own."""
    return logged(path, "echo")(inp, key, _cap)


def measured(message, usd=0.02, tokens=200):
    """An error from a call that knows what it spent before it failed."""
    err = RuntimeError(message)
    err.cost = {"usd": usd, "tokens": tokens}
    return err


def fails(err):
    """A worker that raises err."""
    def worker(_inp, _key, _cap):
        raise err
    return worker


def logged(path, name):
    """A worker that appends its idempotency key to path, then echoes its input."""
    def worker(inp, key, _cap):
        with open(path, "a") as f:
            f.write(f"{name} {key}\n")
        return inp, {"usd": 0.001, "tokens": 10}
    return worker


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.log = self.tmp / "calls.txt"
        self.workers = dict(engine.WORKERS, echo=logged(self.log, "echo"))
        self.engine = self.make()

    def make(self):
        return engine.Engine(self.tmp / "runs", workers=self.workers, log=lambda *a: None)

    def model(self, reply, usd=0.01, tokens=100):
        """A stub model turn: records the call, returns reply."""
        def call(key):
            with open(self.log, "a") as f:
                f.write(f"model {key}\n")
            return reply, {"usd": usd, "tokens": tokens}
        return call


class OpenRuns(Base):
    def test_a_run_grows_step_by_step_and_finishes(self):
        e = self.engine
        words = self.tmp / "words.txt"
        words.write_text("one two three\n")
        run = e.open("loop", {"path": str(words)})
        e.append(run, {"id": "read", "worker": "read-text", "input": {"path": "${inputs.path}"}})
        run = e.execute(run)
        self.assertEqual(run["status"], "working")
        self.assertEqual(run["steps"]["read"]["status"], "completed")
        e.append(run, {"id": "count", "worker": "count-words", "input": {"text": "${steps.read.output}"}})
        run = e.execute(run)
        run = e.finish(run, run["steps"]["count"]["output"])
        self.assertEqual(run["status"], "completed")
        self.assertEqual(run["result"]["words"], 3)
        self.assertEqual(e.load(run["runId"])["plan"]["steps"][1]["id"], "count")

    def test_an_appended_step_is_decided_by_the_policy(self):
        e = self.engine
        run = e.open("loop")
        e.append(run, {"id": "push", "worker": "echo", "input": {}, "actions": [{"action": "vcs.push"}]})
        run = e.execute(run)
        self.assertEqual(run["status"], "input_required")
        self.assertEqual(run["pending"]["rules"], ["approve.vcs.push"])
        self.assertEqual(calls(self.log), [])
        run = e.approve(run["runId"], by="ci")
        self.assertEqual(run["status"], "working")
        self.assertEqual(len(calls(self.log)), 1)
        self.assertEqual(e.finish(run, "pushed")["status"], "completed")

    def test_a_prohibited_appended_step_fails_the_run_without_running(self):
        e = self.engine
        run = e.open("loop", policy=LINEUP)
        e.append(run, {"id": "send", "worker": "echo", "input": {}, "actions": [
            {"action": "message.send", "scope": {"channel": "sms", "audience": "group"},
             "facts": {"recipient.notifyOptIn": False}}]})
        run = e.execute(run)
        self.assertEqual(run["status"], "failed")
        self.assertIn("prohibited by messages.opt-in-only", run["error"]["message"])
        self.assertEqual(calls(self.log), [])

    def test_append_refuses_what_it_couldnt_run(self):
        e = self.engine
        run = e.open("loop")
        e.append(run, {"id": "a", "worker": "echo", "input": {}})
        cases = [
            ({"id": "a", "worker": "echo", "input": {}}, "already has a step"),
            ({"id": "b", "worker": "nope", "input": {}}, "unknown worker"),
            ({"id": "b", "worker": "echo"}, "needs an id, a worker and an input"),
            ({"id": "b", "worker": "echo", "input": {}, "budget": {"usd": -1}}, "budget usd"),
            ({"id": "b", "worker": "echo", "input": {}, "actions": [{"action": "lineup.event.cancel"}]},
             "isn't in"),
        ]
        for step, message in cases:
            with self.subTest(message), self.assertRaisesRegex(engine.EngineError, message):
                e.append(run, step)
        self.assertEqual(list(e.load(run["runId"])["steps"]), ["a"])

    def test_only_a_working_open_run_grows(self):
        e = self.engine
        words = self.tmp / "words.txt"
        words.write_text("a b\n")
        planned = e.start("word-count", {"path": str(words)})
        with self.assertRaisesRegex(engine.EngineError, "only an open run"):
            e.append(planned, {"id": "x", "worker": "echo", "input": {}})
        run = e.open("loop")
        e.append(run, {"id": "gate", "worker": "echo", "input": {}, "approval": True})
        run = e.execute(run)
        with self.assertRaisesRegex(engine.EngineError, "input_required"):
            e.append(run, {"id": "next", "worker": "echo", "input": {}})

    def test_an_ended_run_never_executes_again(self):
        e = self.engine
        cancelled = e.open("loop")
        e.append(cancelled, {"id": "s1", "worker": "echo", "input": {}})
        e.cancel(cancelled["runId"], by="ci")
        cancelled = e.execute(cancelled)
        denied = e.execute(e.append(e.open("loop"), {"id": "gate", "worker": "echo", "input": {}, "approval": True}))
        denied = e.deny(denied["runId"], "no", by="ci")

        def broken(_inp, _key, _cap):
            raise RuntimeError("boom")
        e.workers["broken"] = broken
        failed = e.execute(e.append(e.open("loop"), {"id": "s1", "worker": "broken", "input": {}}))
        for run, status in ((cancelled, "cancelled"), (denied, "failed"), (failed, "failed")):
            with self.subTest(status):
                self.assertEqual(run["status"], status)
                with self.assertRaisesRegex(engine.EngineError, "only a working run"):
                    e.execute(run)
        self.assertEqual(calls(self.log), [])
        self.assertEqual(e.load(denied["runId"])["status"], "failed")

    def test_append_keeps_the_step_as_it_was_checked(self):
        e = self.engine
        run = e.open("loop")
        step = {"id": "push", "worker": "echo", "input": {}, "actions": [{"action": "vcs.push"}]}
        e.append(run, step)
        del step["actions"]
        self.assertEqual(e.execute(run)["status"], "input_required")
        self.assertEqual(calls(self.log), [])

    def test_finish_waits_for_every_step(self):
        e = self.engine
        run = e.open("loop")
        e.append(run, {"id": "a", "worker": "echo", "input": {}})
        with self.assertRaisesRegex(engine.EngineError, "haven't completed: a"):
            e.finish(run, None)

    def test_an_open_run_can_be_named_once(self):
        e = self.engine
        run = e.open("loop", run_id="9f1c2d3e-task")
        self.assertEqual(run["runId"], "9f1c2d3e-task")
        self.assertEqual(e.load("9f1c2d3e-task")["status"], "working")
        e.append(run, {"id": "a", "worker": "echo", "input": {}})
        self.assertEqual(e.load("9f1c2d3e-task")["steps"]["a"]["idempotencyKey"], "9f1c2d3e-task:a")
        with self.assertRaisesRegex(engine.EngineError, "already exists"):
            e.open("loop", run_id="9f1c2d3e-task")
        for bad in ("../escape", "", "a b", 7):
            with self.subTest(bad), self.assertRaisesRegex(engine.EngineError, "a run ID is"):
                e.open("loop", run_id=bad)

    def test_a_literal_step_takes_its_input_and_actions_as_they_are(self):
        e = self.engine
        run = e.open("loop", {"secret": "from the inputs"})
        # As references, these would read the run's inputs, or fail on a step that doesn't exist.
        text = "${inputs.secret} and ${steps.missing.output}"
        e.append(run, {"id": "a", "worker": "echo", "literal": True, "input": {"text": text},
                       "actions": [{"action": "fs.read", "scope": {"path": "${steps.missing.output}"}}]})
        run = e.execute(run)
        self.assertEqual(run["status"], "working")
        self.assertEqual(run["steps"]["a"]["output"], {"text": text})
        e.append(run, {"id": "b", "worker": "echo", "input": {"text": text}})
        self.assertEqual(e.execute(run)["status"], "failed", "without literal, the references resolve")
        with self.assertRaisesRegex(engine.EngineError, "literal must be true or false"):
            e.append(e.open("loop"), {"id": "b", "worker": "echo", "input": {}, "literal": "yes"})


class Turns(Base):
    def test_a_completed_turn_is_never_called_again(self):
        e = self.engine
        run = e.open("loop")
        first = e.turn(run, "t1", self.model("hello"))
        again = e.turn(e.load(run["runId"]), "t1", self.model("something else"))
        self.assertEqual((first, again), ("hello", "hello"))
        self.assertEqual(len(calls(self.log)), 1)
        self.assertEqual(e.load(run["runId"])["cost"], {"usd": 0.01, "tokens": 100})

    def test_a_turn_that_raises_fails_the_run(self):
        e = self.engine
        run = e.open("loop")

        def broken(_key):
            raise RuntimeError("model unavailable")
        with self.assertRaises(engine.Stopped) as stopped:
            e.turn(run, "t1", broken)
        self.assertEqual(stopped.exception.run["status"], "failed")
        self.assertEqual(e.load(run["runId"])["error"]["turn"], "t1")
        with self.assertRaises(engine.Stopped):
            e.turn(run, "t2", self.model("late"))

    def test_a_turn_that_raises_after_a_cancel_cancels_the_run(self):
        e = self.engine
        run = e.open("loop")

        def gave_up(_key):  # as a turn does that stops waiting when it sees the cancel
            e.cancel(run["runId"], by="ci")
            raise RuntimeError("stopped waiting: the run's cancel was requested")
        with self.assertRaises(engine.Stopped) as stopped:
            e.turn(run, "t1", gave_up)
        self.assertEqual(stopped.exception.run["status"], "cancelled")
        saved = e.load(run["runId"])
        self.assertEqual((saved["status"], saved["turns"]["t1"]["status"]), ("cancelled", "failed"))
        self.assertEqual(saved["error"]["message"], "cancelled by ci")
        self.assertEqual(kinds(self, run["runId"])[1:], [("turn.failed", "t1", None), ("run.cancelled", None, None)])

    def test_turns_and_steps_add_to_the_run_cost(self):
        e = self.engine
        run = e.open("loop")
        e.turn(run, "t1", self.model("go", usd=0.02, tokens=200))
        e.append(run, {"id": "s1", "worker": "echo", "input": {}})
        run = e.execute(run)
        self.assertEqual(run["cost"], {"usd": 0.021, "tokens": 210})


LOOP = textwrap.dedent("""
    import os, sys
    sys.path.insert(0, {scripts!r})
    import run as engine
    log, state, crash = {log!r}, {state!r}, {crash!r}

    def note(line):
        with open(log, "a") as f:
            f.write(line + "\\n")

    def model(reply):
        def call(key):
            note("model " + key)
            if crash == "turn" and reply == "second":
                os._exit(75)  # dies mid-turn, before its reply is recorded
            return reply, {{"usd": 0.01, "tokens": 100}}
        return call

    def echo(inp, key, _cap):
        note("echo " + key)
        if crash == "step":
            os._exit(75)  # dies mid-step, after its effect, before its checkpoint
        return inp, {{"usd": 0.0, "tokens": 0}}

    e = engine.Engine(state, workers=dict(engine.WORKERS, echo=echo), log=lambda *a: None)
    run = e.open("loop")
    print(run["runId"], flush=True)
    e.turn(run, "t1", model("first"))
    e.append(run, {{"id": "s1", "worker": "echo", "input": {{}}}})
    run = e.execute(run)
    e.turn(run, "t2", model("second"))
""")


def recorded(test, run_id, key):
    return json.loads((test.tmp / "runs" / f"{run_id}.json").read_text())[key]


class Crashes(Base):
    def crash(self, where):
        script = LOOP.format(scripts=str(SCRIPTS), log=str(self.log), state=str(self.tmp / "runs"), crash=where)
        out = subprocess.run([sys.executable, "-B", "-c", script], capture_output=True, text=True)
        self.assertEqual(out.returncode, 75, out.stderr)
        return out.stdout.split()[0]

    def replay(self, run_id):
        """The loop again after the crash: the same turns and steps, from the record."""
        e = self.make()
        run = e.resume(run_id)
        e.turn(run, "t1", self.model("first"))
        if "s1" not in run["steps"]:
            e.append(run, {"id": "s1", "worker": "echo", "input": {}})
        run = e.execute(run)
        e.turn(run, "t2", self.model("second"))
        return e.finish(run, "done")

    def test_resume_after_a_crash_mid_turn_repeats_only_that_turn(self):
        run_id = self.crash("turn")
        before = calls(self.log)
        self.assertEqual(recorded(self, run_id, "turns")["t2"]["status"], "working")
        run = self.replay(run_id)
        after = calls(self.log)[len(before):]
        self.assertEqual(run["status"], "completed")
        self.assertEqual([c.split()[0] for c in before], ["model", "echo", "model"])
        self.assertEqual(after, [f"model {run_id}:turn:t2"])  # t1 and s1 aren't repeated
        self.assertEqual(run["cost"], {"usd": 0.02, "tokens": 200})  # t1 once, t2 once

    def test_resume_after_a_crash_mid_step_runs_it_again_with_the_same_key(self):
        run_id = self.crash("step")
        self.assertEqual(recorded(self, run_id, "steps")["s1"]["status"], "working")
        run = self.replay(run_id)
        echoes = [c for c in calls(self.log) if c.startswith("echo")]
        models = [c for c in calls(self.log) if c.startswith("model")]
        self.assertEqual(run["status"], "completed")
        self.assertEqual(echoes, [f"echo {run_id}:s1"] * 2)
        self.assertEqual(models, [f"model {run_id}:turn:t1", f"model {run_id}:turn:t2"])
        self.assertEqual(run["cost"], {"usd": 0.021, "tokens": 210})  # t1, s1's second run, t2


class Cancel(Base):
    def test_a_paused_run_is_cancelled_at_once(self):
        e = self.engine
        words = self.tmp / "words.txt"
        words.write_text("a b\n")
        run = e.start("approved-word-count", {"path": str(words)})
        self.assertEqual(run["status"], "input_required")
        run = e.cancel(run["runId"], by="ci")
        self.assertEqual(run["status"], "cancelled")
        self.assertEqual(run["error"]["message"], "cancelled by ci")
        self.assertIsNone(run["pending"])
        with self.assertRaisesRegex(engine.EngineError, "isn't waiting for an answer"):
            e.approve(run["runId"])

    def test_a_working_run_stops_before_its_next_step_or_turn(self):
        e = self.engine
        run = e.open("loop")
        e.turn(run, "t1", self.model("go"))
        e.append(run, {"id": "s1", "worker": "echo", "input": {}})
        self.assertEqual(e.cancel(run["runId"], by="ci")["status"], "working")
        run = e.execute(run)
        self.assertEqual(run["status"], "cancelled")
        self.assertEqual({k: run["error"][k] for k in ("step", "message", "by")},
                         {"step": "s1", "message": "cancelled by ci", "by": "ci"})
        self.assertEqual(calls(self.log), [f"model {run['runId']}:turn:t1"])
        with self.assertRaises(engine.Stopped):
            e.turn(run, "t2", self.model("late"))

    def test_a_cancel_requested_while_no_process_runs_it_holds_on_resume(self):
        e = self.engine
        run = e.open("loop")
        e.cancel(run["runId"], by="ci")
        run = self.make().resume(run["runId"])
        self.assertEqual(run["status"], "cancelled")
        self.assertFalse(e.cancel_path(run["runId"]).exists())

    def test_a_cancel_during_the_last_step_ends_with_the_run(self):
        words = self.tmp / "words.txt"
        words.write_text("a b\n")
        def cancelling(inp, key, cap):
            self.make().cancel(key.split(":")[0], by="ci")
            return engine.count_words(inp, key, cap)
        self.workers["count-words"] = cancelling
        e = self.make()
        run = e.start("word-count", {"path": str(words)})
        self.assertEqual(run["status"], "completed")  # cooperative: the run had nothing left to stop
        self.assertFalse(e.cancel_path(run["runId"]).exists())
        run = e.open("loop")
        e.append(run, {"id": "s1", "worker": "count-words", "input": {"text": "a"}})
        run = e.finish(e.execute(run), "done")
        self.assertEqual(run["status"], "cancelled")
        self.assertFalse(e.cancel_path(run["runId"]).exists())

    def test_a_finished_run_cant_be_cancelled(self):
        e = self.engine
        run = e.finish(e.open("loop"), "done")
        with self.assertRaisesRegex(engine.EngineError, "already completed"):
            e.cancel(run["runId"])


def entries(test):
    """The audit log's entries, after checking its chain against the run records."""
    log = test.tmp / "audit.jsonl"
    test.assertEqual(engine.check_audit.check(log, test.tmp / "runs"), [])
    return [json.loads(line) for line in log.read_text().splitlines()]


def kinds(test, run_id):
    return [(e["kind"], e.get("step") or e.get("turn"), e.get("decision"))
            for e in entries(test) if e["runId"] == run_id]


class Audit(Base):
    def test_every_decision_of_a_planned_run_is_logged_and_the_record_anchors_the_last(self):
        words = self.tmp / "words.txt"
        words.write_text("a b\n")
        run = self.engine.start("word-count", {"path": str(words)})
        self.assertEqual(kinds(self, run["runId"]), [
            ("run.started", None, None),
            ("step.decided", "read", "allowed"), ("step.ran", "read", None),
            ("step.decided", "count", "allowed"), ("step.ran", "count", None),
            ("run.completed", None, None)])
        last = entries(self)[-1]
        self.assertEqual(run["audit"], {"seq": last["seq"], "hash": last["hash"]})
        self.assertEqual(entries(self)[0]["prev"], "sha256:" + "0" * 64)

    def test_a_gated_action_is_logged_paused_then_answered_and_not_decided_again(self):
        e = self.engine
        run = e.execute(e.append(e.open("loop"), {"id": "push", "worker": "echo", "input": {"branch": "x"},
                                                   "actions": [{"action": "vcs.push"}]}))
        run = e.approve(run["runId"], by="ci")
        self.assertEqual(kinds(self, run["runId"]), [
            ("run.started", None, None), ("step.decided", "push", "paused"),
            ("approval.answered", "push", "approved"), ("step.ran", "push", None)])
        decided = next(x for x in entries(self) if x["kind"] == "step.decided")
        self.assertEqual((decided["action"], decided["rules"]), ("vcs.push", ["approve.vcs.push"]))
        self.assertRegex(decided["call"], r"^sha256:[0-9a-f]{64}$")
        self.assertNotIn("branch", json.dumps(decided))  # the call's arguments stay in the record
        self.assertEqual(next(x for x in entries(self) if x["kind"] == "approval.answered")["by"], "ci")

    def test_a_denial_a_cancel_a_failed_turn_and_a_budget_refusal_are_logged(self):
        e = self.engine
        denied = e.execute(e.append(e.open("loop"), {"id": "gate", "worker": "echo", "input": {}, "approval": True}))
        e.deny(denied["runId"], "not now", by="ci")
        cancelled = e.open("loop")
        e.cancel(cancelled["runId"], by="ci")
        e.resume(cancelled["runId"])
        failed = e.open("loop")

        def broken(_key):
            raise RuntimeError("model unavailable")
        with self.assertRaises(engine.Stopped):
            e.turn(failed, "t1", broken)
        costly = e.execute(e.append(e.open("loop"), {"id": "big", "worker": "echo", "input": {},
                                                      "budget": {"tokens": 5}}))
        self.assertEqual(kinds(self, denied["runId"])[1:], [
            ("step.decided", "gate", "paused"), ("approval.answered", "gate", "denied"), ("run.failed", None, None)])
        self.assertEqual(kinds(self, cancelled["runId"])[1:], [("run.cancelled", None, None)])
        self.assertEqual(kinds(self, failed["runId"])[1:], [("turn.failed", "t1", None), ("run.failed", None, None)])
        self.assertEqual(kinds(self, costly["runId"])[2:], [("budget.refused", "big", None), ("run.failed", None, None)])
        self.assertNotIn("not now", (self.tmp / "audit.jsonl").read_text())  # a denial's reason stays in the record

    def test_a_turn_and_a_finish_are_logged(self):
        e = self.engine
        run = e.open("loop")
        e.turn(run, "t1", self.model("hi"))
        e.turn(e.load(run["runId"]), "t1", self.model("hi"))  # replayed from the record, not logged again
        e.finish(run, "done")
        self.assertEqual(kinds(self, run["runId"]), [
            ("run.started", None, None), ("turn.completed", "t1", None), ("run.completed", None, None)])

    def test_a_log_that_cant_be_written_stops_the_run(self):
        log = self.tmp / "audit.jsonl"
        log.write_text('{"seq": 1, "cut off')
        with self.assertRaisesRegex(engine.EngineError, "last line is incomplete"):
            self.engine.open("loop")
        self.assertEqual(list((self.tmp / "runs").glob("*.json")), [])


class Passports(Base):
    def test_a_never_action_is_prohibited_before_any_mandate(self):
        e = self.engine
        run = e.open("review", passport="patricia")
        e.append(run, {"id": "edit", "worker": "echo", "input": {}, "actions": [{"action": "fs.write"}]})
        run = e.execute(run)  # the Charter lets fs.write run on its own; Patricia's passport doesn't
        self.assertEqual(run["status"], "failed")
        self.assertIn("fs.write is prohibited by passport.patricia.never.fs.write", run["error"]["message"])
        self.assertEqual(calls(self.log), [])
        decided = next(x for x in entries(self) if x["kind"] == "step.decided")
        self.assertEqual(decided["rules"], ["passport.patricia.never.fs.write"])

    def test_each_entry_names_the_passport_its_run_is_under(self):
        e = self.engine
        passport, sha = engine.load_passport("barry")
        run = e.execute(e.append(e.open("loop", passport="barry"), {"id": "s1", "worker": "echo", "input": {}}))
        self.assertEqual(run["agent"], {"passport": "barry", "version": passport["version"], "sha256": sha})
        self.assertTrue(all(x["agent"] == run["agent"] for x in entries(self)))

    def test_a_run_without_a_passport_names_no_agent(self):
        run = self.engine.open("loop")
        self.assertIsNone(run["agent"])
        self.assertNotIn("agent", entries(self)[0])

    def test_an_unknown_or_malformed_passport_is_refused(self):
        for name, message in (("nobody", "no passport for 'nobody'"), ("../barry", "kebab-case")):
            with self.subTest(name), self.assertRaisesRegex(engine.EngineError, message):
                self.engine.open("loop", passport=name)

    def test_a_run_keeps_the_passport_it_started_under(self):
        passports = self.tmp / "passports"
        shutil.copytree(engine.PASSPORTS_DIR, passports)
        e = engine.Engine(self.tmp / "runs", workers=self.workers, log=lambda *a: None, passports_dir=passports)
        run = e.append(e.open("loop", passport="barry"), {"id": "s1", "worker": "echo", "input": {}})
        path = passports / "barry" / "passport.json"
        changed = json.loads(path.read_text())
        changed["version"] += 1
        changed["budget"]["usd"] = 0.01
        path.write_text(json.dumps(changed))
        with self.assertRaisesRegex(engine.EngineError, "has changed since"):
            e.execute(run)
        self.assertEqual(calls(self.log), [])


class Delegation(Base):
    def passports(self, **barry):
        """An engine whose passports are copies, with Barry's fields changed by barry."""
        passports = self.tmp / "passports"
        shutil.copytree(engine.PASSPORTS_DIR, passports)
        path = passports / "barry" / "passport.json"
        path.write_text(json.dumps(dict(json.loads(path.read_text()), **barry)))
        return engine.Engine(self.tmp / "runs", workers=self.workers, log=lambda *a: None, passports_dir=passports)

    def test_a_delegate_runs_under_the_stricter_of_both_passports(self):
        e = self.engine
        run = e.open("loop", passport="barry")
        child = e.delegate(run, "map", "explore", ["Find where approvals are answered."])
        self.assertEqual((child["status"], child["agent"]["passport"]), ("working", "explore"))
        self.assertEqual(child["parent"], {"runId": run["runId"], "step": "map"})
        self.assertEqual(child["inputs"], {"context": ["Find where approvals are answered."]})
        self.assertEqual(child["grant"]["granted"], ["fs.read"])
        self.assertIn("fs.write", child["grant"]["never"])  # Barry may write; explore may not
        e.append(child, {"id": "read", "worker": "echo", "input": {}, "actions": [{"action": "fs.read"}]})
        e.append(child, {"id": "edit", "worker": "echo", "input": {}, "actions": [{"action": "fs.write"}]})
        child = e.execute(child)
        self.assertEqual(child["steps"]["read"]["status"], "completed")
        self.assertEqual(child["status"], "failed")
        self.assertIn("fs.write is prohibited by grant.explore.never.fs.write", child["error"]["message"])

    def test_each_action_takes_the_stricter_treatment_and_one_either_leaves_out_is_denied(self):
        outer = {"granted": ["fs.read", "fs.write", "shell.exec"], "approval": ["vcs.push", "message.send"],
                 "never": ["infra.change"]}
        inner = {"granted": ["fs.read", "fs.write", "vcs.push", "net.fetch"], "approval": ["shell.exec"],
                 "never": ["message.send"]}
        grant = engine.narrow(outer, inner)
        self.assertEqual(grant, {"granted": ["fs.read", "fs.write"], "approval": ["shell.exec", "vcs.push"],
                                 "never": ["infra.change", "message.send"]})
        policy = engine.under_grant(engine.load_policy(engine.CHARTER_POLICY), grant, "helper")
        run = {"inputs": {}, "steps": {}}
        for action, decision, rule in (("fs.write", "auto", "auto.fs.write"),
                                       ("shell.exec", "human", "grant.helper.approval"),  # the Charter auto-allows it
                                       ("net.fetch", "deny", "grant.helper.omits.net.fetch"),
                                       ("message.send", "deny", "grant.helper.never.message.send")):
            with self.subTest(action):
                [(_, got, by, _)] = engine.verdict(policy, {"id": "s", "actions": [{"action": action}]}, run)
                self.assertEqual((got, by), (decision, rule))

    def test_a_delegation_the_grant_gates_waits_for_a_person_then_starts_its_delegate(self):
        e = self.engine
        run = e.open("loop", passport="barry")
        run["grant"] = {"granted": ["fs.read"], "approval": ["agent.delegate"], "never": []}  # as a delegate's would be
        e.save(run)
        self.assertIsNone(e.delegate(run, "map", "explore", ["Find it."]))
        run = e.load(run["runId"])
        self.assertEqual((run["status"], run["pending"]["rules"]), ("input_required", ["grant.barry.approval"]))
        self.assertFalse(any(x["kind"] == "delegation" for x in entries(self)))
        run = e.approve(run["runId"], by="ci")
        child = e.delegate(run, "map", "explore", ["Find it."])
        self.assertEqual(child["agent"]["passport"], "explore")
        self.assertEqual(child["grant"], {"granted": ["fs.read"], "approval": [], "never": sorted(
            engine.load_passport("explore")[0]["permissions"]["never"])})

    def test_a_delegate_the_passport_doesnt_list_is_refused(self):
        e = self.passports(delegates=["patricia"])
        run = e.open("loop", passport="barry")
        with self.assertRaisesRegex(engine.Stopped, "prohibited by delegate.unlisted"):
            e.delegate(run, "map", "explore", [])
        decided = [x for x in entries(self) if x["kind"] == "step.decided"]
        self.assertEqual((decided[-1]["decision"], decided[-1]["rules"]), ("denied", ["delegate.unlisted"]))
        self.assertFalse(any(x["kind"] == "delegation" for x in entries(self)))
        self.assertEqual(len(list((self.tmp / "runs").glob("*.json"))), 1)  # no delegate's run

    def test_a_step_cant_claim_its_delegate_is_listed_or_start_one(self):
        e = self.passports(delegates=["patricia"])
        run = e.open("loop", passport="barry")
        with self.assertRaisesRegex(engine.EngineError, "only Engine.delegate"):
            e.append(run, {"id": "d", "worker": "delegate", "input": {"passport": "explore", "context": []}})
        e.append(run, {"id": "d", "worker": "echo", "input": {}, "actions": [{
            "action": "agent.delegate", "scope": {"passport": "explore"},
            "facts": {"delegate.listed": True, "context.whole": False}}]})
        run = e.execute(run)
        self.assertEqual(run["status"], "failed")
        self.assertIn("prohibited by delegate.unlisted", run["error"]["message"])

    def test_the_whole_context_is_never_passed_and_a_clone_stays_in_its_run(self):
        e = self.engine
        run = e.open("loop", passport="barry")
        with self.assertRaisesRegex(engine.EngineError, "a clone runs as its parent, inside this run"):
            e.delegate(run, "fork", "barry", [], whole_context=True)
        with self.assertRaisesRegex(engine.Stopped, "prohibited by delegate.whole-context"):
            e.delegate(run, "map", "explore", [], whole_context=True)

    def test_only_a_run_under_a_passport_its_own_may_delegate(self):
        with self.assertRaisesRegex(engine.EngineError, "runs under no passport"):
            self.engine.delegate(self.engine.open("loop"), "map", "explore", [])
        run = self.engine.open("review", passport="patricia")  # her passport puts agent.delegate under never
        with self.assertRaisesRegex(engine.Stopped, "prohibited by passport.patricia.never.agent.delegate"):
            self.engine.delegate(run, "map", "explore", [])

    def test_a_delegation_is_logged_with_both_passports_the_grant_and_each_item_passed(self):
        e = self.engine
        run = e.open("loop", passport="barry")
        context = ["Find where approvals are answered.", {"path": "hives/workflows-hive"}]
        child = e.delegate(run, "map", "explore", context)
        [entry] = [x for x in entries(self) if x["kind"] == "delegation"]
        self.assertEqual((entry["runId"], entry["step"], entry["agent"]), (run["runId"], "map", run["agent"]))
        self.assertEqual(entry["delegate"], child["agent"])
        self.assertEqual(entry["grant"], engine.check_audit.digest(child["grant"]))
        self.assertEqual(entry["context"], [engine.check_audit.digest(c) for c in context])
        self.assertNotIn("approvals are answered", (self.tmp / "audit.jsonl").read_text())
        self.assertEqual(engine.check_audit.check(self.tmp / "audit.jsonl"), [])
        again = e.delegate(e.load(run["runId"]), "map", "explore", context)  # asked again: the same delegate
        self.assertEqual(again["runId"], child["runId"])
        self.assertEqual(len([x for x in entries(self) if x["kind"] == "delegation"]), 1)

    def test_a_delegates_budget_is_carved_out_of_what_its_delegator_has_left(self):
        e = self.passports(budget={"usd": 0.6, "tokens": 300000, "seconds": 3600})
        run = e.open("loop", passport="barry")
        e.turn(run, "plan", self.model("plan", usd=0.2))
        first = e.delegate(run, "map", "explore", [])
        self.assertEqual(first["budget"], {"usd": 0.4, "tokens": 200000, "seconds": 600})
        with self.assertRaisesRegex(engine.Stopped, "nothing is left of run .*'s usd to delegate"):
            e.delegate(run, "review", "code-review", [])  # the first holds the rest in reserve
        self.assertEqual(e.load(run["runId"])["steps"]["review"]["status"], "failed")

    def test_an_ended_delegate_counts_what_it_spent_and_frees_the_rest(self):
        e = self.passports(budget={"usd": 0.6, "tokens": 300000, "seconds": 3600})
        run = e.open("loop", passport="barry")
        e.turn(run, "plan", self.model("plan", usd=0.2))
        first = e.delegate(run, "map", "explore", [])
        e.turn(first, "look", self.model("found it", usd=0.1))
        e.finish(first, "found it")
        second = e.delegate(e.load(run["runId"]), "review", "code-review", [])
        self.assertEqual(second["budget"]["usd"], 0.3)

    def test_a_delegate_stops_at_the_budget_it_was_delegated(self):
        e = self.engine
        child = e.delegate(e.open("loop", passport="barry"), "map", "explore", [])
        with self.assertRaisesRegex(engine.Stopped, r"over its budget of 0.5 \(the budget it was delegated\)"):
            e.turn(child, "look", self.model("found it", usd=0.6))
        refused = [x for x in entries(self) if x["kind"] == "budget.refused"]
        self.assertEqual((refused[-1]["runId"], refused[-1]["turn"]), (child["runId"], "look"))
        self.assertEqual(e.load(child["runId"])["status"], "failed")

    def slow(self, seconds, reply="done"):
        """A stub model turn that takes seconds, on the clock the engine times turns by."""
        def call(key):
            self.clock += seconds
            return reply, {"usd": 0.0, "tokens": 0}
        return call

    def timed(self):
        """Time turns on self.clock, which only a slow turn moves."""
        self.clock = 1000.0
        patch = mock.patch.object(engine, "monotonic", lambda: self.clock)
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_delegate_stops_at_the_seconds_it_was_delegated(self):
        self.timed()
        e = self.engine
        child = e.delegate(e.open("loop", passport="barry"), "map", "explore", [])
        self.assertEqual(child["budget"]["seconds"], 600)
        e.turn(child, "look", self.slow(400))
        with self.assertRaisesRegex(engine.Stopped, r"worked 650 seconds, over its budget of 600 "
                                                    r"\(the budget it was delegated\)"):
            e.turn(child, "again", self.slow(250))
        refused = [x for x in entries(self) if x["kind"] == "budget.refused"]
        self.assertEqual((refused[-1]["runId"], refused[-1]["turn"]), (child["runId"], "again"))
        child = e.load(child["runId"])
        self.assertEqual((child["status"], child["error"]["turn"]), ("failed", "again"))

    def test_a_run_started_under_a_passport_stops_at_that_passports_budget(self):
        self.timed()
        for name, turn, why in (("usd", self.model("hi", usd=999), "spent 999.0 usd, over its budget of 5"),
                                ("tokens", self.model("hi", tokens=2000001), "spent 2000001 tokens, over its budget of"),
                                ("seconds", self.slow(3601), "worked 3601 seconds, over its budget of 3600")):
            with self.subTest(name):
                run = self.engine.open("loop", passport="barry")
                self.assertEqual(run["budget"], {"usd": 5, "tokens": 2000000, "seconds": 3600}, "kept from its start")
                with self.assertRaisesRegex(engine.Stopped, why + r".* \(its passport's budget\)"):
                    self.engine.turn(run, "t1", turn)
                run = self.engine.load(run["runId"])
                self.assertEqual((run["status"], run["error"]["turn"]), ("failed", "t1"))
                self.assertEqual([x["kind"] for x in entries(self) if x["runId"] == run["runId"]],
                                 ["run.started", "turn.completed", "budget.refused", "run.failed"])
                self.assertEqual(run["cost"], run["turns"]["t1"]["cost"], "what it spent is still counted")

    def test_a_run_already_over_its_budget_takes_no_more_calls(self):
        e = self.engine
        for name, go in (("turn", lambda run: e.turn(run, "t1", self.model("hi"))),
                         ("step", lambda run: e.execute(e.append(run, {"id": "s1", "worker": "echo", "input": {}})))):
            run = e.open("loop", passport="barry")
            run["cost"]["usd"] = 5.01  # as one that went over before it was held to its budget may say
            e.save(run)
            with self.subTest(name):
                try:
                    go(run)
                except engine.Stopped:
                    pass
                run = e.load(run["runId"])
                self.assertEqual((run["status"], run["error"][name]), ("failed", "t1" if name == "turn" else "s1"))
                self.assertIn("spent 5.01 usd, over its budget of 5 (its passport's budget)", run["error"]["message"])
                self.assertEqual([x["kind"] for x in entries(self)][-2:], ["budget.refused", "run.failed"])
        self.assertEqual(calls(self.log), [])

    def test_a_planned_run_under_a_passport_stops_at_that_passports_budget(self):
        self.engine.workers["costly"] = lambda inp, key, cap: (inp, {"usd": 3, "tokens": 10})
        folder = self.tmp / "workflows" / "two"
        folder.mkdir(parents=True)
        (folder / "workflow.json").write_text(json.dumps({
            "name": "two", "description": "x", "version": 1, "inputs": {"type": "object"}, "output": {},
            "steps": [{"id": s, "worker": "costly", "input": {}} for s in ("a", "b", "c")]}))
        self.engine.workflows_dir = self.tmp / "workflows"
        run = self.engine.start("two", passport="barry")
        self.assertEqual((run["status"], run["error"]["step"], run["steps"]["c"]["status"]), ("failed", "b", "not_started"))
        self.assertIn("spent 6.0 usd, over its budget of 5 (its passport's budget)", run["error"]["message"])
        self.assertEqual(self.engine.start("two")["status"], "completed", "a run under no passport has no budget")

    def test_a_timed_step_of_a_run_under_a_passport_stops_where_its_seconds_run_out(self):
        e = self.passports(budget={"usd": 5, "tokens": 2000000, "seconds": 1})
        run = e.append(e.open("loop", passport="barry"), {"id": "slow", "worker": "wait", "input": {"seconds": 30},
                                                          "budget": {"seconds": 30}})
        run = e.execute(run)
        self.assertEqual((run["status"], run["error"]["step"]), ("failed", "slow"))
        self.assertIn("(its passport's budget)", run["error"]["message"])
        run = e.open("loop", passport="barry")
        e.append(run, {"id": "late", "worker": "wait", "input": {"seconds": 1}, "budget": {"seconds": 30}})
        run["turns"]["t1"] = {"status": "completed", "output": "hi", "cost": {"usd": 0, "tokens": 0}, "seconds": 1}
        run = e.execute(run)  # exactly none left, so it never starts
        self.assertEqual(run["error"]["message"], "had no time left to start in (its passport's budget)")

    def test_a_run_recorded_before_it_kept_its_passports_budget_is_held_to_it(self):
        e = self.passports()
        e.workers["costly"] = lambda inp, key, cap: (inp, {"usd": 6, "tokens": 10})
        for name, go in (("turn", lambda run: e.turn(run, "t1", self.model("hi", usd=6))),
                         ("step", lambda run: e.execute(e.append(run, {"id": "s1", "worker": "costly", "input": {}})))):
            run = e.open("loop", passport="barry")
            run.pop("budget")
            e.save(run)
            with self.subTest(name):
                try:
                    go(run)
                except engine.Stopped:
                    pass
                self.assertIn("(its passport's budget)", e.load(run["runId"])["error"]["message"])
        run = e.open("loop", passport="barry")
        run.pop("budget")
        path = e.passports_dir / "barry" / "passport.json"
        path.write_text(json.dumps(dict(json.loads(path.read_text()), version=99)))
        with self.assertRaisesRegex(engine.EngineError, "has changed since"):  # its budget can't be known
            e.turn(run, "t1", lambda key: self.fail("the model was called"))

    def test_a_delegates_slow_step_is_stopped_where_its_seconds_run_out(self):
        e = self.passports(budget={"usd": 5, "tokens": 2000000, "seconds": 1})
        child = e.delegate(e.open("loop", passport="barry"), "map", "explore", [])
        self.assertEqual(child["budget"]["seconds"], 1)
        e.append(child, {"id": "slow", "worker": "wait", "input": {"seconds": 30}, "budget": {"seconds": 30},
                         "actions": [{"action": "fs.read"}]})
        started = time.monotonic()
        child = e.execute(child)
        self.assertLess(time.monotonic() - started, 20, "the step was stopped, not waited out")
        self.assertEqual((child["status"], child["error"]["step"]), ("failed", "slow"))
        self.assertIn("(the budget it was delegated)", child["error"]["message"])
        refused = [x for x in entries(self) if x["kind"] == "budget.refused"]
        self.assertEqual((refused[-1]["runId"], refused[-1]["step"]), (child["runId"], "slow"))

    def test_a_delegate_that_finishes_inside_its_seconds_completes_and_its_time_is_its_delegators(self):
        self.timed()
        e = self.passports(budget={"usd": 5, "tokens": 2000000, "seconds": 900})
        run = e.open("loop", passport="barry")
        e.turn(run, "plan", self.slow(100))
        first = e.delegate(run, "map", "explore", [])
        self.assertEqual(first["budget"]["seconds"], 600, "the lower of its passport's and what is left")
        e.turn(first, "look", self.slow(500))
        self.assertEqual(e.finish(first, "found it")["status"], "completed")
        run = e.load(run["runId"])
        self.assertEqual(e.worked(run), 600)
        second = e.delegate(run, "review", "code-review", [])
        self.assertEqual(second["budget"]["seconds"], 300, "what Barry has left after the first delegate's time")
        e.turn(second, "read", self.slow(300))
        with self.assertRaisesRegex(engine.Stopped, "nothing is left of run .*'s seconds to delegate"):
            e.delegate(e.load(run["runId"]), "audit", "security-review", [])

    def test_a_record_written_before_steps_were_timed_counts_from_its_timestamps(self):
        e = self.engine
        child = e.delegate(e.open("loop", passport="barry"), "map", "explore", [])
        child["turns"]["old"] = {"status": "completed", "output": "x", "cost": {"usd": 0.0, "tokens": 0},
                                 "startedAt": "2030-01-15T10:00:00Z", "endedAt": "2030-01-15T10:07:30Z"}
        child["turns"]["died"] = {"status": "working", "output": None, "cost": {"usd": 0.0, "tokens": 0},
                                  "startedAt": "2030-01-15T10:08:00Z", "endedAt": None}
        self.assertEqual(e.worked(child), 450, "a turn that died part way counts nothing")
        self.assertEqual(e.seconds_left(child), 150)

    def test_seconds_read_whole_or_to_the_millisecond(self):
        self.assertEqual([engine.seconds(x) for x in (600, 650.0, 1234567, 0.25, 12.3456, 0.0004)],
                         ["600", "650", "1234567", "0.25", "12.346", "0"])

    def test_a_delegates_delegate_is_held_to_the_lowest_limit_down_the_chain(self):
        self.timed()
        e = self.passports(budget={"usd": 5, "tokens": 2000000, "seconds": 300})
        path = e.passports_dir / "explore" / "passport.json"  # here explore may delegate to code-review
        explore = json.loads(path.read_text())
        explore["delegates"] = ["code-review"]
        explore["permissions"]["never"].remove("agent.delegate")
        explore["permissions"]["granted"].append("agent.delegate")
        path.write_text(json.dumps(explore))
        check = engine.validate_passports.check  # which its contract doesn't allow, so skip only its check
        patch = mock.patch.object(engine.validate_passports, "check", lambda p: [] if Path(p) == path else check(p))
        patch.start()
        self.addCleanup(patch.stop)
        run = e.open("loop", passport="barry")
        child = e.delegate(run, "map", "explore", [])
        self.assertEqual(child["budget"]["seconds"], 300, "Barry's limit, below explore's 600")
        e.turn(child, "look", self.slow(100))
        grandchild = e.delegate(child, "review", "code-review", [])
        self.assertEqual(grandchild["budget"]["seconds"], 200, "what explore has left of Barry's 300")
        with self.assertRaisesRegex(engine.Stopped, "over its budget of 200"):
            e.turn(grandchild, "read", self.slow(250))
        self.assertEqual(e.worked(e.load(run["runId"])), 350, "Barry's time counts both delegates' work")


class DamagedRecords(Base):
    """Records as an edit, or an engine that kept less, may leave them."""

    def test_a_record_with_no_policy_grows_and_delegates_under_the_charters(self):
        e = self.engine
        run = e.open("loop", passport="barry")
        del run["policy"]
        e.append(run, {"id": "s1", "worker": "echo", "input": {}})
        e.amend(run, "s1", {"to": "x"}, [{"action": "fs.read"}])
        child = e.delegate(run, "map", "explore", [])
        self.assertEqual(child["policy"], engine.CHARTER_POLICY)
        self.assertEqual(run["steps"]["s1"]["output"], {"to": "x"})

    def test_a_turn_is_refused_when_the_runs_policy_cant_be_read(self):
        e = self.engine
        for bad in (None, "", [], 5, "hives/rules-hive/rules/gone/policy.json"):
            for passport in (None, "barry"):
                run = e.open("loop", passport=passport)
                run["policy"] = bad
                with self.subTest(policy=bad, passport=passport), self.assertRaisesRegex(engine.EngineError, "policy"):
                    e.turn(run, "t1", lambda key: self.fail("the model was called"))
                self.assertEqual((run["status"], run["turns"]), ("working", {}))

    def test_a_call_that_returns_a_cost_no_budget_can_count_fails_with_an_unknown_charge(self):
        nan, inf = float("nan"), float("inf")
        bad = [None, 5, [], {"usd": None, "tokens": 1}, {"usd": True, "tokens": 1}, {"usd": "1", "tokens": 1},
               {"usd": nan, "tokens": 1}, {"usd": inf, "tokens": 1}, {"usd": -1, "tokens": 1},
               {"usd": 1, "tokens": -1}, {"usd": 1, "tokens": nan}, {"usd": 1, "tokens": 1.5}]
        e = self.engine
        for cost in bad:
            for passport in (None, "barry"):
                with self.subTest("turn", cost=cost, passport=passport):
                    run = e.open("loop", passport=passport)
                    with self.assertRaisesRegex(engine.Stopped, "UnusableCost: it returned the cost"):
                        e.turn(run, "t1", lambda key: ("hi", cost))
                    run = e.load(run["runId"])
                    self.assertEqual((run["status"], run["turns"]["t1"]["cost"], run["cost"], e.unknown_charges(run)),
                                     ("failed", None, {"usd": 0.0, "tokens": 0}, ["turn t1"]))
                with self.subTest("step", cost=cost, passport=passport):
                    e.workers["odd"] = lambda inp, key, cap: (inp, cost)
                    run = e.execute(e.append(e.open("loop", passport=passport), {"id": "s1", "worker": "odd", "input": {}}))
                    self.assertIn("UnusableCost: it returned the cost", run["error"]["message"])
                    self.assertEqual((run["status"], run["steps"]["s1"]["cost"], run["steps"]["s1"]["effect"],
                                      run["cost"], e.unknown_charges(run)),
                                     ("failed", None, "unknown", {"usd": 0.0, "tokens": 0}, ["step s1"]))
        self.assertEqual(engine.check_audit.check(self.tmp / "audit.jsonl"), [])
        run = e.open("loop", passport="barry")
        for n, cost in enumerate(({"usd": 0, "tokens": 0, "model": "m"}, {"usd": 1}, {"tokens": 2}, {})):
            self.assertEqual(e.turn(run, f"t{n}", lambda key: ("hi", cost)), "hi")
        self.assertEqual(run["cost"], {"usd": 1.0, "tokens": 2}, "a figure left out is 0")

    def test_a_whole_token_count_written_as_a_decimal_counts(self):
        e = self.engine

        def raises(key):
            error = RuntimeError("cut off")
            error.cost = {"usd": 0.5, "tokens": 1200.0}
            raise error

        run = e.open("loop", passport="barry")
        self.assertEqual(e.turn(run, "t1", lambda key: ("hi", {"usd": 0.5, "tokens": 1200.0})), "hi")
        self.assertEqual(repr(run["turns"]["t1"]["cost"]["tokens"]), "1200")
        with self.assertRaises(engine.Stopped):
            e.turn(run, "t2", raises)
        run = e.load(run["runId"])
        self.assertEqual((repr(run["cost"]["tokens"]), e.unknown_charges(run)), ("2400", []))
        # A record an earlier version wrote, which kept the figure as the call returned it.
        run = e.execute(e.append(e.open("loop", passport="barry"), {"id": "a", "worker": "echo", "input": {}}))
        e.turn(run, "t1", lambda key: ("hi", {"usd": 0.5, "tokens": 1200}))
        run["turns"]["t1"]["cost"]["tokens"] = run["cost"]["tokens"] = 1200.0
        e.save(run)
        run = e.load(run["runId"])
        e.tree(run["runId"])
        e.turn(run, "t2", self.model("there"))
        e.rollback(e.finish(run, {})["runId"], "a", by="ci", reason="undo it")

    def test_a_turn_is_refused_once_the_runs_passport_has_changed(self):
        e = self.engine
        e.passports_dir = self.tmp / "passports"
        shutil.copytree(engine.PASSPORTS_DIR, e.passports_dir)
        run = e.open("loop", passport="barry")
        e.turn(run, "t1", self.model("hi"))
        path = e.passports_dir / "barry" / "passport.json"
        before = path.read_text()
        path.write_text(json.dumps(dict(json.loads(before), version=99)))
        with self.assertRaisesRegex(engine.PassportChanged, "has changed since"):
            e.turn(run, "t2", lambda key: self.fail("the model was called"))
        self.assertEqual(e.turn(run, "t1", None), "hi", "a completed turn still replays")
        run = e.load(run["runId"])
        self.assertEqual((run["status"], list(run["turns"])), ("working", ["t1"]))
        path.write_text(before)
        e.turn(run, "t2", self.model("there"))  # put back, the run goes on

    def test_no_step_runs_once_an_earlier_one_outlasted_the_runs_passport(self):
        e = self.engine
        e.passports_dir = self.tmp / "passports"
        shutil.copytree(engine.PASSPORTS_DIR, e.passports_dir)
        path = e.passports_dir / "barry" / "passport.json"
        before = path.read_text()
        ran = []

        def changes(inp, key, cap):
            ran.append("change")
            path.write_text(json.dumps(dict(json.loads(before), version=99)))
            return {}, {"usd": 0.1, "tokens": 1}

        def notes(inp, key, cap):
            ran.append(inp["as"])
            return {}, {"usd": 0.1, "tokens": 1}
        e.workers.update(changes=changes, notes=notes)
        # Going on, then undoing: the undo of the later step changes it, before that of the first.
        run = e.open("loop", passport="barry")
        write = {"actions": [{"action": "fs.write"}]}
        e.append(run, {"id": "first", "worker": "echo", "input": {}})
        e.append(run, dict(write, id="a", worker="changes", input={},
                           compensate=dict(write, worker="notes", input={"as": "undo a"})))
        e.append(run, dict(write, id="b", worker="notes", input={"as": "b"},
                           compensate=dict(write, worker="changes", input={})))
        with self.assertRaises(engine.PassportChanged):
            e.execute(run)
        run = e.load(run["runId"])
        self.assertEqual((ran, run["status"], run["steps"]["a"]["status"], run["steps"]["b"]["status"]),
                         (["change"], "working", "completed", "not_started"))
        path.write_text(before)
        run = e.execute(run)  # put back, the run goes on
        self.assertEqual((ran, run["steps"]["b"]["status"]), (["change", "b"], "completed"))
        e.finish(run, {})
        with self.assertRaises(engine.PassportChanged):
            e.rollback(run["runId"], "first", by="ci", reason="undo it")
        self.assertEqual(ran, ["change", "b", "change"])
        path.write_text(before)
        e.resume(run["runId"])
        self.assertEqual(ran[3], "undo a", "put back, the rollback finishes")

    def test_a_record_that_cant_be_counted_is_refused_by_name_and_can_be_cancelled(self):
        e = self.engine

        def damage(run, change):
            change(run)
            e.save(run)
            return e.load(run["runId"])

        def timed(start, end):
            def change(r):
                r["turns"]["t1"].pop("seconds")
                r["turns"]["t1"].update(startedAt=start, endedAt=end)
            return change

        for name, change in (("start not a time", timed("yesterday", "2026-01-01T00:00:00Z")),
                             ("end not text", timed("2026-01-01T00:00:00Z", 5)),
                             ("ends before it starts", timed("2026-01-01T00:00:09Z", "2026-01-01T00:00:00Z")),
                             ("budget nan", lambda r: r.update(budget={"usd": float("nan"), "tokens": 5})),
                             ("budget text", lambda r: r.update(budget="5")),
                             ("history null", lambda r: r["steps"]["a"].update(history=None)),
                             ("history of numbers", lambda r: r["steps"]["a"].update(history=[5])),
                             ("turn", lambda r: r["turns"]["t1"].update(history="x")),
                             ("not a state", lambda r: r["steps"].update(a=5)),
                             ("seconds text", lambda r: r["steps"]["a"].update(seconds="5")),
                             ("seconds nan", lambda r: r["turns"]["t1"].update(seconds=float("nan"))),
                             ("earlier cost", lambda r: r["steps"]["a"].update(history=[{"cost": {"usd": -1}}])),
                             ("run cost", lambda r: r["cost"].update(usd=float("nan")))):
            for passport in (None, "barry"):
                with self.subTest(name, passport=passport):
                    run = e.open("loop", passport=passport)
                    run = e.execute(e.append(run, {"id": "a", "worker": "echo", "input": {}}))
                    e.turn(run, "t1", self.model("hi"))
                    run = damage(run, change)
                    named = f"run {run['runId']}'s record is damaged"
                    if passport:  # only a run with a budget needs its record counted
                        with self.assertRaisesRegex(engine.EngineError, named):
                            e.turn(run, "t2", lambda key: self.fail("the model was called"))
                        if name != "not a state":
                            e.append(run, {"id": "b", "worker": "echo", "input": {}})
                            open(self.log, "w").close()
                            with self.assertRaisesRegex(engine.EngineError, named):
                                e.execute(run)
                            self.assertEqual(calls(self.log), [])
                    with self.assertRaisesRegex(engine.EngineError, named):
                        e.tree(run["runId"])
                    e.cancel(run["runId"], "usr_7f3a")
                    self.assertEqual(e.resume(run["runId"])["status"], "cancelled")
        with self.assertRaisesRegex(engine.EngineError, "cancel the run its job started with"):
            engine.check_counts({"runId": "run_1", "parent": {"runId": "run_0"}, "cost": None})
        run = e.execute(e.append(e.open("loop"), {"id": "a", "worker": "echo", "input": {}}))
        run = damage(e.finish(run, {}), lambda r: r["steps"]["a"].update(history=None))
        with self.assertRaisesRegex(engine.EngineError, "record is damaged"):
            e.rollback(run["runId"], "a", by="ci", reason="undo it")
        self.assertEqual(e.load(run["runId"]), run, "nothing was changed")

    def test_an_interrupted_attempts_measured_time_still_counts(self):
        """No stop leaves such a record open today: it also cancels the run."""
        e = self.engine
        for name, seconds, passes in (("run again", 40, True), ("refused", 3601, False)):
            with self.subTest(name):
                run = e.append(e.open("loop", passport="barry"), {"id": "a", "worker": "echo", "input": {}})
                run["steps"]["a"].update(status="interrupted", startedAt=engine.now(), endedAt=engine.now(),
                                         seconds=seconds, cost=None, effect="unknown")
                run = e.execute(run)
                self.assertEqual(run["status"], "working" if passes else "failed")
                self.assertAlmostEqual(e.worked(run), seconds, delta=1)
                if passes:
                    self.assertEqual(run["steps"]["a"]["history"][0]["seconds"], 40)
        state = dict(engine.new_step_state("run_1", "a"), status="interrupted", seconds=40)
        engine.keep_cut_off(state)  # while it runs again, its time is counted once
        self.assertEqual(engine.own_seconds({"steps": {"a": state}}), 40)


class Actors(Base):
    def paused(self):
        e = self.engine
        return e.execute(e.append(e.open("loop"), {"id": "gate", "worker": "echo", "input": {}, "approval": True}))

    def test_an_answer_or_cancel_without_an_actor_id_is_refused(self):
        run = self.paused()
        for act in (lambda: self.engine.approve(run["runId"]), lambda: self.engine.cancel(run["runId"])):
            with self.assertRaisesRegex(engine.EngineError, "needs an actor ID"):
                act()
        self.assertEqual(self.engine.load(run["runId"])["status"], "input_required")

    def test_a_name_or_email_is_not_an_actor_id(self):
        run = self.paused()
        for by in ("Jane Doe", "jane@example.com"):
            with self.subTest(by), self.assertRaisesRegex(engine.EngineError, "isn't an actor ID"):
                self.engine.approve(run["runId"], by=by)

    def test_the_configured_actor_answers_when_no_one_else_is_named(self):
        run = self.paused()
        e = engine.Engine(self.tmp / "runs", workers=self.workers, log=lambda *a: None, actor="usr_7f3a")
        run = e.approve(run["runId"])
        self.assertEqual(run["steps"]["gate"]["approval"]["by"], "usr_7f3a")

    def test_a_run_on_another_thread_doesnt_stop_an_answer_here(self):
        import os
        import threading
        run = self.paused()
        inside, done, refused = threading.Event(), threading.Event(), []

        def other_run():
            with engine.marked("run_other"):
                inside.set()
                try:
                    engine.outside_runs()
                except engine.EngineError as e:
                    refused.append(str(e))
                done.wait(5)

        t = threading.Thread(target=other_run)
        t.start()
        inside.wait(5)
        try:
            self.assertEqual(os.environ.get(engine.RUN_ENV), "run_other", "a process it starts is still marked")
            self.assertEqual(self.engine.approve(run["runId"], by="ci")["status"], "working")
        finally:
            done.set()
            t.join()
        self.assertIn("inside run run_other", refused[0], "the thread inside the run is refused")
        self.assertNotIn(engine.RUN_ENV, os.environ)

    def test_an_amended_step_voids_its_approval_and_waits_again(self):
        e = self.engine
        run = e.execute(e.append(e.open("loop"), {"id": "push", "worker": "echo", "literal": True,
                                                  "input": {"ref": "main"}, "actions": [{"action": "vcs.push"}]}))
        first = run["pending"]["id"]
        e.amend(run, "push", {"ref": "release"}, [{"action": "vcs.push"}])
        run = e.approve(run["runId"], by="ci", item_id=first)
        self.assertEqual(run["status"], "input_required", "the approval was of what the step did before")
        self.assertNotEqual(run["pending"]["id"], first)
        self.assertEqual(calls(self.log), [])
        run = e.approve(run["runId"], by="ci", item_id=run["pending"]["id"])
        self.assertEqual(run["steps"]["push"]["output"], {"ref": "release"})
        with self.assertRaisesRegex(engine.EngineError, "no step 'push' waiting to run"):
            e.amend(run, "push", {}, [{"action": "vcs.push"}])
        with self.assertRaisesRegex(engine.EngineError, "isn't in"):
            e.amend(e.append(run, {"id": "next", "worker": "echo", "input": {}}), "next", {},
                    [{"action": "lineup.event.cancel"}])


class Rollback(Base):
    """A plan whose read takes no effect, whose write and publish do, each with a compensate
    step, and whose send pauses for a person under the Charter, as does its compensation."""

    STEPS = [
        {"id": "read", "worker": "echo", "input": {"path": "${inputs.path}"}, "actions": [{"action": "fs.read"}]},
        {"id": "count", "worker": "echo", "input": {"of": "${steps.read.output.path}"}},
        {"id": "write", "worker": "echo", "input": {"file": "out.txt"}, "actions": [{"action": "fs.write"}],
         "compensate": {"worker": "echo", "input": {"remove": "${steps.write.output.file}"},
                        "actions": [{"action": "fs.write"}]}},
        {"id": "publish", "worker": "echo", "input": {"page": "p1"}, "actions": [{"action": "fs.write"}],
         "compensate": {"worker": "echo", "input": {"unpublish": "${steps.publish.output.page}"},
                        "actions": [{"action": "fs.write"}]}},
    ]
    SEND = {"id": "send", "worker": "echo", "input": {"to": 14}, "actions": [{"action": "message.send"}],
            "compensate": {"worker": "echo", "input": {"correct": "${steps.send.output.to}"},
                           "actions": [{"action": "message.send"}]}}

    def make(self):
        return engine.Engine(self.tmp / "runs", workflows_dir=self.tmp / "workflows", workers=self.workers,
                             log=lambda *a: None, actor="usr_7f3a")

    def plan(self, steps, name="effects"):
        path = self.tmp / "workflows" / name / "workflow.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"name": name, "version": 1, "inputs": {"required": ["path"]},
                                    "steps": steps, "output": "${steps.%s.output}" % steps[-1]["id"]}))
        return name

    def completed(self, steps=None):
        run = self.engine.start(self.plan(steps or self.STEPS), {"path": "README.md"})
        self.assertEqual(run["status"], "completed")
        open(self.log, "w").close()
        return run

    def test_effects_are_compensated_newest_first_then_later_steps_are_marked_and_the_run_waits(self):
        run = self.completed()
        rid = run["runId"]
        run = self.engine.rollback(rid, "read", reason="wrote to the wrong page")
        self.assertEqual(calls(self.log), [f"echo {rid}:compensate-publish-1", f"echo {rid}:compensate-write-1"])
        self.assertEqual((run["status"], run["next"], run["rollback"]), ("working", "count", None))
        for sid in ("count", "write", "publish"):
            self.assertEqual(run["steps"][sid]["status"], "rolledBack")
            self.assertEqual(run["steps"][sid]["undone"]["status"], "completed")
        self.assertEqual(run["steps"]["read"]["status"], "completed")
        record = run["rollbacks"][0]
        self.assertEqual((record["to"], record["by"], record["reason"], record["status"]),
                         ("read", "usr_7f3a", "wrote to the wrong page", "completed"))
        self.assertEqual(record["result"], {"page": "p1"})
        self.assertEqual(record["compensate"], [["publish", "compensate-publish-1"], ["write", "compensate-write-1"]])
        self.assertEqual(run["steps"]["compensate-write-1"]["output"], {"remove": "out.txt"})
        entry = [e for e in entries(self) if e["kind"] == "rollback"][0]
        self.assertEqual((entry["runId"], entry["step"], entry["by"], entry["via"], entry["record"]),
                         (rid, "read", "usr_7f3a", "cli", record["id"]))
        self.assertNotIn("wrong page", (self.tmp / "audit.jsonl").read_text())
        self.assertEqual(engine.check_audit.digest({k: v for k, v in record.items() if k not in ("id", "endedAt")}),
                         record["id"])

        cost = run["cost"]["tokens"]
        run = self.engine.resume(rid)  # each later step runs again, as a new attempt
        self.assertEqual(run["status"], "completed")
        self.assertEqual(calls(self.log)[2:], [f"echo {rid}:count:2", f"echo {rid}:write:2", f"echo {rid}:publish:2"])
        self.assertEqual(run["steps"]["write"]["attempt"], 2)
        self.assertEqual(run["steps"]["write"]["history"][0]["status"], "rolledBack")
        self.assertEqual(run["cost"]["tokens"], cost + 30)  # what was spent stays spent

    def test_a_run_over_its_budget_is_still_undone_but_runs_nothing_more(self):
        passports = self.tmp / "passports"
        shutil.copytree(engine.PASSPORTS_DIR, passports)
        path = passports / "barry" / "passport.json"
        path.write_text(json.dumps(dict(json.loads(path.read_text()), budget={"usd": 0.0035, "tokens": 9999, "seconds": 60})))
        self.engine.passports_dir = passports
        steps = [dict(s, compensate=dict(s["compensate"], budget={"seconds": 20})) if s["id"] == "write" else s
                 for s in self.STEPS]
        self.engine.workers["echo"] = functools.partial(echoes, str(self.log))  # one a timed step can send
        run = self.engine.start(self.plan(steps), {"path": "x"}, passport="barry")
        rid = run["runId"]
        self.assertEqual((run["status"], run["error"]["step"]), ("failed", "publish"))
        self.assertIn("over its budget of 0.0035 (its passport's budget)", run["error"]["message"])
        run["steps"]["read"]["seconds"] = 61  # out of time as well, which would leave a timed step none
        self.engine.save(run)
        open(self.log, "w").close()
        run = self.engine.rollback(rid, "read", reason="it cost too much")
        undone = [f"echo {rid}:compensate-publish-1", f"echo {rid}:compensate-write-1"]
        self.assertEqual(calls(self.log), undone)
        self.assertEqual((run["status"], run["next"], run["rollback"]), ("working", "count", None))
        self.assertEqual(run["cost"]["usd"], 0.006, "what undoing it cost is counted")
        run = self.engine.resume(rid)  # what was spent stays spent, so nothing more may run
        self.assertEqual((run["status"], run["error"]["step"], run["steps"]["count"]["status"]), ("failed", "count", "failed"))
        self.assertIn("its passport's budget", run["error"]["message"])
        self.assertEqual(calls(self.log), undone)
        self.assertEqual([x["kind"] for x in entries(self)][-2:], ["budget.refused", "run.failed"])
        self.assertEqual(engine.check_audit.check(self.tmp / "audit.jsonl"), [])

    def test_a_run_over_its_seconds_runs_nothing_more_once_rolled_back(self):
        """The time of an attempt that a rollback or a retry replaced still counts."""
        clock = [1000.0]
        patch = mock.patch.object(engine, "monotonic", lambda: clock[0])
        patch.start()
        self.addCleanup(patch.stop)
        ran = []

        def slow(inp, key, cap):
            ran.append(key)
            clock[0] += 3601
            return inp, {"usd": 0.0, "tokens": 0}

        e = self.engine
        e.workers["slow"] = slow
        planned = [{"id": "a", "worker": "echo", "input": {}}, {"id": "b", "worker": "slow", "input": {}}]
        for name in ("planned", "open", "delegate"):
            ran.clear()
            with self.subTest(name):
                if name == "planned":
                    run = e.start(self.plan(planned), {"path": "x"}, passport="barry")
                else:
                    lead = run = e.open("loop", passport="barry")
                    if name == "delegate":
                        run = e.delegate(run, "map", "explore", [])
                    for step in planned:
                        e.append(run, step)
                    run = e.execute(run)
                self.assertIn("worked 3601 seconds", run["error"]["message"])
                for again in (1, 2):
                    run = e.resume(e.rollback(run["runId"], "a", reason="try again")["runId"])
                    self.assertEqual((run["status"], run["error"]["step"], len(ran)), ("failed", "b", 1))
                    self.assertIn("worked 3601 seconds, over its budget", run["error"]["message"])
                    self.assertEqual(e.worked(run), 3601, "counted once")
                if name == "delegate":
                    self.assertEqual(e.worked(e.load(lead["runId"])), 3601, "its delegator's time too")

    def test_a_retried_turns_earlier_time_counts(self):
        clock = [1000.0]
        patch = mock.patch.object(engine, "monotonic", lambda: clock[0])
        patch.start()
        self.addCleanup(patch.stop)
        run = self.engine.open("loop", passport="barry")
        run = self.engine.execute(self.engine.append(run, {"id": "a", "worker": "echo", "input": {}}))

        def fail(key):
            clock[0] += 40
            raise RuntimeError("no answer")

        with self.assertRaises(engine.Stopped):
            self.engine.turn(run, "t1", fail)
        run = self.engine.rollback(run["runId"], "a", reason="ask again")
        self.engine.turn(run, "t1", self.model("hi"))
        self.assertEqual((self.engine.worked(run), run["turns"]["t1"]["history"][0]["seconds"]), (40, 40))

    def test_a_failed_undo_of_an_overspent_run_says_only_why_it_failed(self):
        e = self.engine
        e.workers["costly"] = lambda inp, key, cap: (inp, {"usd": 6, "tokens": 1})
        e.workers["broken"] = fails(RuntimeError("no access"))
        run = e.open("loop", passport="barry")
        e.append(run, {"id": "a", "worker": "echo", "input": {}})
        e.append(run, {"id": "b", "worker": "costly", "input": {}, "actions": [{"action": "fs.write"}],
                       "compensate": {"worker": "broken", "input": {}, "actions": [{"action": "fs.write"}]}})
        run = e.rollback(e.execute(run)["runId"], "a", reason="it cost too much")
        self.assertEqual(run["error"], {"step": "compensate-b-1", "message": "RuntimeError: no access"})
        self.assertEqual([x["kind"] for x in entries(self)][-2:], ["step.failed", "run.failed"])

    def test_a_turn_is_held_to_the_budget_while_a_rollback_is_unfinished(self):
        e = self.engine
        e.workers["dies"] = fails(KeyboardInterrupt())
        for name in ("direct", "delegate"):
            run = e.open("loop", passport="barry")
            effect = {"actions": [{"action": "fs.write"}],
                      "compensate": {"worker": "dies", "input": {}, "actions": [{"action": "fs.write"}]}}
            if name == "delegate":
                run, effect = e.delegate(run, "map", "explore", []), {}
            for step in ({"id": "a"}, dict(effect, id="b")):
                e.append(run, dict(step, worker="echo", input={}))
            run = e.execute(run)
            with self.subTest(name):
                with self.assertRaises(engine.Stopped):
                    e.turn(run, "t1", self.model("hi", usd=6))
                open(self.log, "w").close()
                dies = mock.patch.object(e, "execute", side_effect=KeyboardInterrupt()) if name == "delegate" \
                    else contextlib.nullcontext()  # its process dies as the rollback starts, or as it compensates b
                with dies, self.assertRaises(KeyboardInterrupt):
                    e.rollback(run["runId"], "a", reason="it cost too much")
                run = e.load(run["runId"])
                self.assertEqual((run["status"], bool(run["rollback"])), ("working", True))
                with self.assertRaisesRegex(engine.Stopped, "over its budget"):
                    e.turn(run, "t2", self.model("hi"))
                self.assertEqual(calls(self.log), [], "the model wasn't called")
                e.workers["dies"] = self.workers["echo"]
                run = e.rollback(run["runId"], "a", reason="finish undoing it")
                self.assertEqual((run["status"], run["rollback"], run["steps"]["b"]["status"]),
                                 ("working", None, "rolledBack"))

    def test_a_step_with_no_effect_is_only_marked(self):
        run = self.completed(self.STEPS[:2])
        run = self.engine.rollback(run["runId"], "read", reason="recount")
        self.assertEqual(calls(self.log), [])
        self.assertEqual((run["steps"]["count"]["status"], run["next"]), ("rolledBack", "count"))

    def test_a_step_that_failed_before_its_worker_started_isnt_compensated(self):
        steps = [dict(s) for s in self.STEPS]
        steps[3]["input"] = {"page": "${steps.write.output.missing}"}
        run = self.engine.start(self.plan(steps), {"path": "README.md"})
        self.assertEqual((run["status"], run["error"]["step"]), ("failed", "publish"))
        open(self.log, "w").close()
        run = self.engine.rollback(run["runId"], "read", reason="fix the page reference")
        self.assertEqual(calls(self.log), [f"echo {run['runId']}:compensate-write-1"])
        self.assertEqual(run["steps"]["publish"]["undone"]["status"], "failed")
        self.assertEqual(run["rollbacks"][0]["status"], "failed")

    def test_rolling_back_past_an_effect_without_a_compensate_step_is_refused(self):
        steps = [dict(s) for s in self.STEPS]
        del steps[2]["compensate"]
        run = self.completed(steps)
        with self.assertRaisesRegex(engine.EngineError, "can't be rolled back past write: it takes an action "
                                    "with an effect outside the system"):
            self.engine.rollback(run["runId"], "read", reason="undo")
        self.assertEqual(self.engine.load(run["runId"])["status"], "completed")
        self.engine.rollback(run["runId"], "write", reason="republish")  # publish has one

    def test_a_compensating_step_is_decided_by_the_policy_like_any_other(self):
        run = self.engine.start(self.plan(self.STEPS[:1] + [self.SEND]), {"path": "README.md"})
        run = self.engine.approve(run["runId"], item_id=run["pending"]["id"])
        self.assertEqual(run["status"], "completed")
        rid = run["runId"]
        run = self.engine.rollback(rid, "read", reason="sent to the wrong list")
        self.assertEqual((run["status"], run["pending"]["step"]), ("input_required", "compensate-send-1"))
        self.assertEqual(run["pending"]["rules"], ["approve.message.send"])
        item = self.engine.item(run["pending"]["id"])
        self.assertEqual(item["present"]["actions"], [{"action": "message.send"}])

        run = self.engine.deny(rid, "not yet", item_id=run["pending"]["id"])  # a denial fails the run
        self.assertEqual(run["status"], "failed")
        self.assertEqual(run["steps"]["send"]["status"], "completed")
        self.assertTrue(run["rollback"])

        run = self.engine.rollback(rid, "read", reason="sent to the wrong list, again")  # tried again
        self.assertEqual(len(run["rollbacks"]), 1)  # the unfinished one is kept
        self.assertEqual(run["steps"]["compensate-send-1"]["history"][0]["approval"]["decision"], "denied")
        run = self.engine.approve(rid, item_id=run["pending"]["id"])
        self.assertEqual((run["status"], run["next"]), ("working", "send"))
        self.assertEqual(run["steps"]["send"]["status"], "rolledBack")
        self.assertEqual(calls(self.log)[-1], f"echo {rid}:compensate-send-1")

    def test_only_a_completed_or_failed_run_rolls_back_to_a_step_that_completed(self):
        run = self.engine.start(self.plan(self.STEPS[:1] + [self.SEND]), {"path": "README.md"})
        with self.assertRaisesRegex(engine.EngineError, "is input_required; only a completed or failed run"):
            self.engine.rollback(run["runId"], "read", reason="undo")
        run = self.completed()
        for to, why in (("nope", "has no completed step 'nope'"), ("read", "needs a reason")):
            with self.subTest(to), self.assertRaisesRegex(engine.EngineError, why):
                self.engine.rollback(run["runId"], to, reason="" if to == "read" else "undo")
        e = engine.Engine(self.tmp / "runs", workflows_dir=self.tmp / "workflows", workers=self.workers,
                          log=lambda *a: None)
        with self.assertRaisesRegex(engine.EngineError, "needs an actor ID"):
            e.rollback(run["runId"], "read", reason="undo")
        with engine.marked("run_other"), self.assertRaisesRegex(engine.EngineError, "inside run run_other"):
            self.engine.rollback(run["runId"], "read", reason="undo")
        self.assertEqual(self.engine.load(run["runId"])["status"], "completed")

    def test_a_plan_with_a_compensate_step_that_doesnt_check_is_refused(self):
        for comp, why in (({"worker": "echo"}, "compensate must be a step with a worker and an input"),
                          ({"worker": "echo", "input": {}, "retries": 3}, "unknown field 'retries' in compensate"),
                          ({"worker": "nope", "input": {}}, "unknown worker 'nope'")):
            with self.subTest(why), self.assertRaisesRegex(engine.EngineError, why):
                self.engine.start(self.plan([dict(self.STEPS[2], compensate=comp)]), {"path": "x"})


def stoppable(inp, key, cap):
    """An in-process worker that declares it returns within 5 seconds of its run's stop."""
    return inp, {"usd": 0.0, "tokens": 0}


stoppable.stop_within = 5


class StopTree(Base):
    """A stop reaches the whole job: the run, its delegates and theirs (#412)."""

    def job(self):
        """Barry's open run, his delegate explore, and explore's delegate code-review."""
        e = self.engine
        root = e.open("loop", passport="barry")
        child = e.delegate(root, "map", "explore", ["Find where approvals are answered."])
        deeper = self.deeper(child)
        return e.load(root["runId"]), e.load(child["runId"]), deeper

    def deeper(self, child, sid="deeper"):
        """A delegate of child, started as a delegation step that the policy allowed would
        start it. explore's passport delegates to no one, so the step is taken directly."""
        e = self.engine
        output, _ = e.start_delegate(child, {"id": sid}, {"passport": "code-review", "context": []},
                                     f"{child['runId']}:{sid}")
        e.save(child)
        return e.load(output["runId"])

    def states(self, *runs):
        return [self.engine.load(r["runId"])["status"] for r in runs]

    def test_cancelling_a_run_stops_its_delegates_and_theirs(self):
        e = self.engine
        root, child, deeper = self.job()
        e.cancel(root["runId"], by="ci")
        self.assertEqual([n["state"] for n in self.flat(e.tree(root["runId"]))], ["stopping"] * 3)
        for r in (child, deeper, root):  # each stops when whatever drives it next looks
            r = self.make().resume(r["runId"])
            self.assertEqual(r["status"], "cancelled")
            self.assertEqual(r["error"]["message"], "cancelled by ci")
        self.assertEqual(e.load(deeper["runId"])["error"]["stoppedWith"], root["runId"])
        self.assertNotIn("stoppedWith", e.load(root["runId"])["error"])
        self.assertEqual([n["state"] for n in self.flat(e.tree(root["runId"]))], ["stopped"] * 3)
        with self.assertRaises(engine.Stopped):
            e.turn(e.load(child["runId"]), "t1", self.model("late"))

    def test_cancelling_a_delegate_stops_it_and_its_own_not_its_delegator(self):
        e = self.engine
        root, child, deeper = self.job()
        e.cancel(child["runId"], by="ci")
        for r in (child, deeper):
            self.make().resume(r["runId"])
        self.assertEqual(self.states(root, child, deeper), ["working", "cancelled", "cancelled"])

    def test_a_stopped_run_starts_no_new_step_turn_or_delegation(self):
        e = self.engine
        root, child, _ = self.job()
        e.cancel(root["runId"], by="ci")
        with self.assertRaises(engine.Stopped):
            e.append(e.load(child["runId"]), {"id": "s1", "worker": "echo", "input": {}})
        with self.assertRaises(engine.Stopped):
            e.delegate(e.load(root["runId"]), "again", "explore", [])
        self.assertEqual(calls(self.log), [])
        self.assertEqual(self.states(root, child), ["cancelled", "cancelled"])

    def test_a_paused_delegate_is_cancelled_at_once_and_a_late_answer_revives_nothing(self):
        e = self.engine
        root, child, _ = self.job()
        self.assertIsNone(e.escalate(e.load(child["runId"]), "which", "Which module?"))
        pending = e.load(child["runId"])["pending"]["id"]
        e.cancel(root["runId"], by="ci")
        self.assertEqual(self.states(child), ["cancelled"])  # at once: nothing drives a paused run
        self.assertEqual(e.items(status="answered")[0]["answer"]["decision"], "cancelled")
        with self.assertRaisesRegex(engine.EngineError, "isn't waiting for an answer"):
            e.answer(child["runId"], "answered", by="ci", item_id=pending, text="late")

    def test_an_approval_that_lands_after_the_stop_doesnt_run_the_step(self):
        e = self.engine
        run = e.execute(e.append(e.open("loop", passport="barry"),
                                 {"id": "push", "worker": "echo", "input": {}, "actions": [{"action": "vcs.push"}]}))
        self.assertEqual(run["status"], "input_required")
        e.mark(run, {"by": "ci", "at": engine.now(), "root": run["runId"]})  # the stop, before anything acted on it
        with self.assertRaisesRegex(engine.EngineError, "was cancelled; there is nothing left to answer"):
            e.approve(run["runId"], by="ci")
        self.assertEqual((self.states(run), calls(self.log)), (["cancelled"], []))

    def test_a_delegate_started_as_the_stop_lands_is_stopped_too(self):
        e = self.engine
        root = e.open("loop", passport="barry")
        save = e.save

        def stop_as_the_child_is_saved(run):
            save(run)
            if (run.get("parent") or {}).get("runId") == root["runId"] and not e.cancel_path(root["runId"]).exists():
                self.make().cancel(root["runId"], by="ci")  # its delegator doesn't list it yet
        e.save = stop_as_the_child_is_saved
        child = e.delegate(root, "map", "explore", [])
        e.save = save
        self.assertTrue(e.cancel_path(child["runId"]).exists())
        self.assertEqual(e.stop_request(child["runId"])["root"], root["runId"])
        self.assertEqual(self.make().resume(child["runId"])["status"], "cancelled")

    def test_stopping_again_changes_nothing_and_the_stop_survives_a_restart(self):
        e = self.engine
        root, child, deeper = self.job()
        e.cancel(root["runId"], by="first")
        e.cancel(root["runId"], by="second")
        self.assertEqual(e.stop_request(deeper["runId"])["by"], "first")
        later = self.make()  # a new process, after a restart
        for r in (root, child, deeper):
            self.assertEqual(later.resume(r["runId"])["error"]["message"], "cancelled by first")
        with self.assertRaisesRegex(engine.EngineError, "already cancelled"):
            later.cancel(root["runId"], by="third")

    def test_a_stop_reaches_a_delegate_still_open_after_its_delegator_ended(self):
        e = self.engine
        root, child, _ = self.job()
        root = e.finish(e.load(root["runId"]), "handed off")
        self.assertEqual(root["status"], "completed")
        e.cancel(root["runId"], by="ci")
        self.assertEqual(self.make().resume(child["runId"])["status"], "cancelled")

    def test_a_link_whose_records_disagree_is_refused_not_followed(self):
        e = self.engine
        root, child, _ = self.job()
        other = e.open("other", passport="barry")  # another tenant's job, in the same directory here
        theirs = e.delegate(other, "map", "explore", [])
        root = e.load(root["runId"])
        root["delegations"] += [theirs["runId"], "../outside", "run_missing"]
        e.save(root)
        e.cancel(root["runId"], by="ci")
        self.assertFalse(e.cancel_path(theirs["runId"]).exists())
        self.assertTrue(e.cancel_path(child["runId"]).exists())
        refused = e.tree(root["runId"])["refused"]
        self.assertEqual(refused, [{"runId": theirs["runId"], "reason": "its record names another delegator"},
                                   {"runId": "../outside", "reason": "not a run ID"},
                                   {"runId": "run_missing", "reason": "no record"}])

    def test_a_stopped_delegate_settles_its_reserve_once_and_an_unknown_charge_keeps_it(self):
        e = self.engine
        root = e.open("loop", passport="barry")
        child = e.delegate(root, "map", "explore", [])
        held = child["budget"]["usd"]
        self.assertEqual(e.spent(e.load(root["runId"]))["usd"], held)
        e.turn(child, "t1", self.model("looked", usd=0.02))
        e.cancel(child["runId"], by="ci")
        self.make().resume(child["runId"])
        self.assertEqual(e.spent(e.load(root["runId"]))["usd"], 0.02)  # settled: what it spent, counted once

        other = e.delegate(e.load(root["runId"]), "map2", "explore", [])
        def cut_short(key):
            self.make().cancel(other["runId"], by="ci")
            raise TimeoutError("gave up waiting for the provider")
        with self.assertRaises(engine.Stopped):
            e.turn(other, "t1", cut_short)
        other = e.load(other["runId"])
        self.assertEqual((other["status"], other["turns"]["t1"]["cost"]), ("cancelled", None))
        self.assertEqual(e.unknown_charges(other), ["turn t1"])
        self.assertEqual(e.spent(e.load(root["runId"]))["usd"], round(0.02 + other["budget"]["usd"], 6))
        node = e.tree(root["runId"])["children"][1]
        self.assertEqual((node["reserved"], node["unknown"]), (other["budget"], ["turn t1"]))
        self.assertIn("find out what turn t1 did and spent outside the system", node["next"])

    def left_for_the_next(self, root):
        """What root could still give a delegate, as carve works it out."""
        root = self.engine.load(root["runId"])
        spent = self.engine.spent(root)
        return {k: round(self.engine.budget_of(root)[k] - spent[k], 6) for k in ("usd", "tokens")}

    def test_a_delegates_worker_that_starts_then_times_out_keeps_its_allowance_reserved(self):
        self.workers["hangs"] = starts_then_hangs
        e = self.engine = self.make()
        receipt = self.tmp / "receipt"
        root = e.open("loop", passport="barry")
        whole = self.left_for_the_next(root)
        child = e.delegate(root, "map", "explore", [])
        given = {k: child["budget"][k] for k in ("usd", "tokens")}
        e.append(child, {"id": "s1", "worker": "hangs", "input": {"receipt": str(receipt)}, "budget": {"seconds": 3}})
        child = e.execute(child)
        state = child["steps"]["s1"]
        self.assertTrue(receipt.exists(), "the worker started before its time ran out")
        self.assertEqual((child["status"], state["status"], state["cost"], state["effect"]),
                         ("failed", "failed", None, "unknown"))
        self.assertIn("ran past its budget of 3 seconds", child["error"]["message"])
        held = {k: round(whole[k] - given[k], 6) for k in whole}
        for look in (lambda: None, lambda: self.make().resume(child["runId"]),
                     lambda: self.make().cancel(child["runId"], by="ci"), lambda: self.make().tree(root["runId"])):
            with contextlib.suppress(engine.EngineError):  # an ended run is neither resumed nor cancelled
                look()
            self.assertEqual(self.left_for_the_next(root), held)
        node = self.make().tree(root["runId"])["children"][0]
        self.assertEqual((node["state"], node["reserved"], node["unknown"]), ("failed", child["budget"], ["step s1"]))
        self.assertIn("find out what step s1 did and spent", node["next"])
        self.assertIn("unknown charges: step s1", engine.describe(node)[0])
        entries(self)

    def test_a_delegates_failed_turn_keeps_its_allowance_unless_the_call_says_what_it_spent(self):
        cases = {
            "nothing known": (TimeoutError("no reply"), None, ["turn t1"]),
            "a malformed figure": (measured("odd", usd=float("nan")), None, ["turn t1"]),
            "a negative figure": (measured("odd", usd=-1), None, ["turn t1"]),
            "a figure too large to add": (measured("odd", usd=10 ** 400), None, ["turn t1"]),
            "part of a token": (measured("odd", tokens=1.5), None, ["turn t1"]),
            "measured": (measured("cut off"), {"usd": 0.02, "tokens": 200}, []),
            "refused before the call": (engine.NotInvoked("no key"), {"usd": 0.0, "tokens": 0}, []),
        }
        e = self.engine
        for name, (err, cost, unknown) in cases.items():
            with self.subTest(name):
                root = e.open("loop", passport="barry")
                whole = self.left_for_the_next(root)
                child = e.delegate(root, "map", "explore", [])
                e.turn(child, "t0", self.model("looked", usd=0.01, tokens=100))
                with self.assertRaises(engine.Stopped):
                    e.turn(child, "t1", mock.Mock(side_effect=err))
                child = e.load(child["runId"])
                self.assertEqual((child["status"], child["turns"]["t1"]["cost"]), ("failed", cost))
                self.assertEqual(e.unknown_charges(child), unknown)
                spent = {k: round({"usd": 0.01, "tokens": 100}[k] + (cost or {}).get(k, 0), 6) for k in whole}
                self.assertEqual(child["cost"], spent)  # what is known is kept, and counted once
                taken = {k: child["budget"][k] for k in whole} if unknown else spent
                self.assertEqual(self.left_for_the_next(root), {k: round(whole[k] - taken[k], 6) for k in whole})

    def test_a_failed_workers_cost_and_effect_are_unknown_unless_it_never_started(self):
        e = self.engine
        for name, err, cost, effect in (("raised", ValueError("bad"), None, "unknown"),
                                        ("measured", measured("late"), {"usd": 0.02, "tokens": 200}, "unknown"),
                                        ("another run's stop", engine.Stopped({}, "stopped"), None, "unknown"),
                                        ("refused", engine.NotInvoked("no key"), {"usd": 0.0, "tokens": 0}, None)):
            with self.subTest(name):
                e.workers["fails"] = fails(err)
                run = e.execute(e.append(e.open("loop"), {"id": "s1", "worker": "fails", "input": {}}))
                state = run["steps"]["s1"]
                self.assertEqual((run["status"], state["cost"], state.get("effect")), ("failed", cost, effect))
                self.assertEqual(run["cost"], cost or {"usd": 0.0, "tokens": 0})
                self.assertEqual(e.unknown_charges(run), ["step s1"] if cost is None else [])
                self.assertEqual(bool(state["startedAt"]), name != "refused")  # what a rollback compensates by

    def test_a_worker_that_isnt_there_or_cant_be_sent_never_started(self):
        e = self.engine
        e.workers["here"] = lambda _inp, _key, _cap: self.fail("it ran")  # which no process can be sent
        for name, step, why in (("missing", {"worker": "gone"}, "no worker 'gone'"),
                                ("unsendable", {"worker": "here", "budget": {"seconds": 5}}, "can't be sent")):
            with self.subTest(name):
                e.workers["gone"] = self.workers["echo"]
                root = e.open("loop", passport="barry")
                whole = self.left_for_the_next(root)
                child = e.append(e.delegate(root, "map", "explore", []), {"id": "s1", "input": {}, **step})
                del e.workers["gone"]  # as in an engine started without it
                child = e.execute(child)
                self.assertEqual(child["status"], "failed")
                self.assertIn(why, child["error"]["message"])
                self.assertEqual(e.unknown_charges(child), [])
                self.assertEqual(self.left_for_the_next(root), whole)

    def test_taking_a_failed_turn_again_doesnt_settle_what_it_left_unknown(self):
        e = self.engine
        for name, err, unknown in (("unknown", TimeoutError("no reply"), ["turn t1 (attempt 1)", "turn t1 (attempt 2)"]),
                                   ("measured", measured("cut off"), ["turn t1 (attempt 2)"])):
            with self.subTest(name):
                root = e.open("loop", passport="barry")
                whole = self.left_for_the_next(root)
                child = e.append(e.delegate(root, "map", "explore", []), {"id": "s1", "worker": "echo", "input": {}})
                child = e.execute(child)
                with self.assertRaises(engine.Stopped):
                    e.turn(child, "t1", mock.Mock(side_effect=err))
                child = e.rollback(child["runId"], "s1", by="ci", reason="try again")

                def dies(_key):
                    raise KeyboardInterrupt  # as a process killed mid-call leaves it, still working
                with self.assertRaises(KeyboardInterrupt):
                    e.turn(child, "t1", dies)
                child = e.load(child["runId"])
                e.turn(child, "t1", self.model("done", usd=0.01, tokens=100))
                child = e.finish(child, "done")
                self.assertEqual(e.unknown_charges(child), unknown)
                self.assertEqual([old["status"] for old in child["turns"]["t1"]["history"]], ["failed", "interrupted"])
                self.assertEqual(self.left_for_the_next(root),
                                 {k: round(whole[k] - child["budget"][k], 6) for k in whole})

    def cut_off_in_s2(self, step=None):
        """A delegate whose process died in step s2, after s1: (root, what root had, delegate)."""
        e = self.engine
        e.workers["dies"] = fails(KeyboardInterrupt())
        root = e.open("loop", passport="barry")
        whole = self.left_for_the_next(root)
        child = e.append(e.delegate(root, "map", "explore", []), {"id": "s1", "worker": "echo", "input": {}})
        child = e.append(e.execute(child), {"id": "s2", "worker": "dies", "input": {}, **(step or {})})
        with self.assertRaises(KeyboardInterrupt):
            e.execute(child)
        return root, whole, e.load(child["runId"])

    def test_a_step_whose_process_died_stays_unknown_whatever_the_next_attempt_does(self):
        e = self.engine
        for name, worker in (("succeeds", self.workers["echo"]), ("refuses", fails(engine.NotInvoked("no key"))),
                             ("missing", None)):
            with self.subTest(name):
                root, whole, child = self.cut_off_in_s2()
                key = child["steps"]["s2"]["idempotencyKey"]
                if worker:
                    e.workers["dies"] = worker
                else:
                    del e.workers["dies"]
                child = e.resume(child["runId"])
                child = e.finish(child, "done") if name == "succeeds" else child
                state = child["steps"]["s2"]
                own = {"usd": 0.001, "tokens": 10} if name == "succeeds" else {"usd": 0.0, "tokens": 0}
                self.assertEqual((state["status"], state["cost"], state.get("effect")),
                                 ("completed" if name == "succeeds" else "failed", own, None))
                self.assertEqual([(old["cost"], old["effect"], old["idempotencyKey"]) for old in state["history"]],
                                 [(None, "unknown", key)])
                self.assertEqual(state["idempotencyKey"], key)
                self.assertEqual(e.unknown_charges(child), ["step s2 (attempt 1)"])
                self.assertEqual(self.left_for_the_next(root),
                                 {k: round(whole[k] - child["budget"][k], 6) for k in whole})

    def test_a_cut_off_step_whose_input_no_longer_resolves_stays_unknown(self):
        e = self.engine
        _, _, child = self.cut_off_in_s2()
        child["plan"]["steps"][1]["input"] = {"x": "${steps.gone.output}"}
        child = e.execute(child)
        self.assertEqual((child["status"], e.unknown_charges(child)), ("failed", ["step s2"]))

    def test_rolling_back_doesnt_settle_a_call_still_marked_working_when_its_run_ended(self):
        e = self.engine
        for part in ("step", "turn"):
            with self.subTest(part):
                root, whole, child = self.cut_off_in_s2()
                if part == "turn":
                    child["steps"]["s2"].update(status="not_started", startedAt=None)
                    with self.assertRaises(KeyboardInterrupt):
                        e.turn(child, "t1", mock.Mock(side_effect=KeyboardInterrupt()))
                call = "step s2" if part == "step" else "turn t1"
                child = e.fail(child, "gave up")
                self.assertEqual(e.unknown_charges(child), [call])
                child = e.rollback(child["runId"], "s1", by="ci", reason="try again")
                self.assertEqual(e.unknown_charges(child), [call])
                e.workers["dies"] = self.workers["echo"]
                child = e.resume(child["runId"])
                if part == "turn":
                    e.turn(child, "t1", self.model("done", usd=0.01, tokens=100))
                child = e.finish(child, "done")
                self.assertEqual(e.unknown_charges(child), [f"{call} (attempt 1)"])
                self.assertEqual(self.left_for_the_next(root),
                                 {k: round(whole[k] - child["budget"][k], 6) for k in whole})

    def test_a_delegation_whose_process_died_spent_nothing_itself(self):
        e = self.engine
        root = e.open("loop", passport="barry")
        with mock.patch.object(e, "start_delegate", side_effect=KeyboardInterrupt()), \
                self.assertRaises(KeyboardInterrupt):
            e.delegate(root, "map", "explore", [])
        root = e.load(root["runId"])
        self.assertEqual(e.delegate(root, "map", "explore", [])["status"], "working")
        self.assertEqual(e.unknown_charges(e.load(root["runId"])), [])

    def test_a_rollback_compensates_a_step_an_earlier_attempt_may_have_started(self):
        """The attempt that ended the run never started, but the one its process died in may have."""
        e, writes = self.engine, [{"action": "fs.write"}]
        undo = {"worker": "undo", "input": {}, "actions": writes}
        for name, then in (("refused", engine.NotInvoked("no key")), ("no compensate step", engine.NotInvoked("no key")),
                           ("first attempt refused", None)):
            with self.subTest(name):
                e.workers["undo"] = undone = mock.Mock(return_value=({}, {"usd": 0.0, "tokens": 0}))
                e.workers["dies"] = fails(KeyboardInterrupt() if then else engine.NotInvoked("no key"))
                step = {"id": "s2", "worker": "dies", "input": {}, "actions": writes}
                run = e.execute(e.append(e.open("loop"), {"id": "s1", "worker": "echo", "input": {}}))
                run = e.append(run, step)
                if name != "no compensate step":
                    run["plan"]["steps"][1]["compensate"] = undo
                if then:
                    with self.assertRaises(KeyboardInterrupt):
                        e.execute(run)
                    e.workers["dies"] = fails(then)
                    run = e.load(run["runId"])
                run = e.execute(run)
                self.assertEqual((run["status"], run["steps"]["s2"]["startedAt"]), ("failed", None))
                if name == "no compensate step":
                    with self.assertRaisesRegex(engine.EngineError, "can't be rolled back past s2"):
                        e.rollback(run["runId"], "s1", by="ci", reason="undo it")
                else:
                    run = e.rollback(run["runId"], "s1", by="ci", reason="undo it")
                    self.assertEqual(run["steps"]["s2"]["status"], "rolledBack")
                self.assertEqual(undone.call_count, 1 if name == "refused" else 0)

    def test_waiting_after_a_crash_isnt_work(self):
        """The attempt its process died in keeps its start, and what came next, a wait for a
        person or the run lying idle, isn't time its delegate worked."""
        e, long_ago = self.engine, "2026-01-01T00:00:00Z"
        for name in ("declined", "input no longer resolves", "run again"):
            with self.subTest(name):
                _, _, child = self.cut_off_in_s2()
                state = child["steps"]["s2"]
                state["startedAt"] = long_ago
                before = e.worked(child)
                if name == "declined":
                    child["plan"]["steps"][1]["approval"] = True
                    child = e.execute(child)
                    child = e.deny(child["runId"], "no", by="ci", direction="do something else")
                    self.assertEqual(child["steps"]["s2"]["status"], "declined")
                    self.assertEqual(child["steps"]["s2"]["startedAt"], long_ago)  # so a rollback compensates it
                elif name == "run again":
                    e.workers["dies"] = self.workers["echo"]
                    clock = iter((10, 14.5))
                    with mock.patch.object(engine, "monotonic", lambda: next(clock)):
                        child = e.execute(child)
                    before += 4.5
                else:
                    child["plan"]["steps"][1]["input"] = {"x": "${steps.gone.output}"}
                    child = e.execute(child)
                    self.assertEqual(child["status"], "failed")
                self.assertAlmostEqual(e.worked(child), before)
                self.assertGreater(e.seconds_left(child), 0)

    def test_waiting_after_a_delegation_was_lost_isnt_work(self):
        """A delegation spends nothing itself, but the wait after its process died isn't work either."""
        e, long_ago = self.engine, "2026-01-01T00:00:00Z"
        for name in ("declined", "input no longer resolves"):
            with self.subTest(name):
                run = e.open("loop", passport="barry")
                with mock.patch.object(e, "start_delegate", side_effect=KeyboardInterrupt()), \
                        self.assertRaises(KeyboardInterrupt):
                    e.delegate(run, "map", "explore", [])
                run = e.load(run["runId"])
                run["steps"]["map"]["startedAt"] = long_ago
                if name == "declined":
                    run["grant"] = {"granted": [], "approval": ["agent.delegate"], "never": []}
                    run = e.execute(run)
                    run = e.deny(run["runId"], "no", by="ci", direction="do it yourself")
                    run.pop("grant")
                    self.assertEqual(run["steps"]["map"]["status"], "declined")
                    self.assertEqual(e.delegate(run, "next", "explore", [])["status"], "working")
                else:
                    run["plan"]["steps"][0].update(literal=False, input={"x": "${steps.gone.output}"})
                    run = e.execute(run)
                    self.assertEqual(run["status"], "failed")
                self.assertLess(e.worked(run), 60)
                self.assertEqual(e.unknown_charges(run), [])

    def test_a_second_rollback_doesnt_compensate_an_attempt_already_undone(self):
        e, writes = self.engine, [{"action": "fs.write"}]
        e.workers["undo"] = undone = mock.Mock(return_value=({}, {"usd": 0.0, "tokens": 0}))
        e.workers["fails"] = fails(ValueError("bad"))
        run = e.execute(e.append(e.open("loop"), {"id": "s1", "worker": "echo", "input": {}}))
        run = e.append(run, {"id": "s2", "worker": "fails", "input": {}, "actions": writes})
        run["plan"]["steps"][1]["compensate"] = {"worker": "undo", "input": {}, "actions": writes}
        run = e.rollback(e.execute(run)["runId"], "s1", by="ci", reason="undo it")
        self.assertEqual(undone.call_count, 1)
        e.workers["fails"] = fails(engine.NotInvoked("no key"))
        run = e.resume(run["runId"])
        self.assertEqual((run["status"], run["steps"]["s2"]["attempt"]), ("failed", 2))
        e.rollback(run["runId"], "s1", by="ci", reason="undo it")
        self.assertEqual(undone.call_count, 1)

    def test_an_unfinished_rollback_tried_again_doesnt_repeat_what_it_already_undid(self):
        e, writes, undone = self.engine, [{"action": "fs.write"}], []

        def undo(inp, _key, _cap):
            undone.append(inp["step"])
            if undone == ["s3", "s2"]:
                raise ValueError("the page is locked")
            return {}, {"usd": 0.0, "tokens": 0}
        e.workers["undo"] = undo
        run = e.append(e.open("loop"), {"id": "s1", "worker": "echo", "input": {}})
        for sid in ("s2", "s3"):
            run = e.append(e.execute(run), {"id": sid, "worker": "echo", "input": {}, "actions": writes})
            run["plan"]["steps"][-1]["compensate"] = {"worker": "undo", "input": {"step": sid}, "actions": writes}
        run = e.finish(e.execute(run), "done")
        run = e.rollback(run["runId"], "s1", by="ci", reason="undo it")
        self.assertEqual((run["status"], undone), ("failed", ["s3", "s2"]))
        run = e.rollback(run["runId"], "s1", by="ci", reason="undo it")
        self.assertEqual((run["status"], undone), ("working", ["s3", "s2", "s2"]))

    def test_a_failure_that_says_it_overspent_is_audited_and_reported_as_over_its_budget(self):
        e = self.engine
        for name, usd, cap, kind in (("over the step's cap", 0.2, {"usd": 0.1}, "budget.refused"),
                                     ("over the delegate's budget", 2, {"tokens": 1000}, "budget.refused"),
                                     ("within both", 0.05, {"usd": 0.1}, "step.failed")):
            with self.subTest(name):
                e.workers["fails"] = fails(measured("cut off", usd=usd))
                child = e.delegate(e.open("loop", passport="barry"), "map", "explore", [])
                child = e.execute(e.append(child, {"id": "s1", "worker": "fails", "input": {}, "budget": cap}))
                last = [x["kind"] for x in entries(self) if x.get("runId") == child["runId"]]
                self.assertEqual(last[-2:], [kind, "run.failed"])
                self.assertIn("cut off", child["error"]["message"])
                self.assertEqual("over its budget" in child["error"]["message"], kind == "budget.refused")
        for usd, kinds in ((2, ["turn.failed", "budget.refused", "run.failed"]), (0.05, ["turn.failed", "run.failed"])):
            with self.subTest("turn", usd=usd):
                child = e.delegate(e.open("loop", passport="barry"), "map", "explore", [])
                with self.assertRaisesRegex(engine.Stopped, "cut off"):
                    e.turn(child, "t1", mock.Mock(side_effect=measured("cut off", usd=usd)))
                found = [x["kind"] for x in entries(self) if x.get("runId") == child["runId"]]
                self.assertEqual(found[-len(kinds):], kinds)
                message = e.load(child["runId"])["error"]["message"]
                self.assertEqual("its run spent 2.0 usd, over its budget" in message, usd == 2)

    def test_a_call_that_failed_late_is_over_its_time_whether_or_not_its_cost_is_known(self):
        e = self.engine
        for part in ("step", "turn"):
            for name, err, late in (("known", measured("cut off", usd=0.01), 10000), ("unknown", RuntimeError("cut off"), 10000),
                                    ("in time", RuntimeError("cut off"), 1)):
                with self.subTest(part, cost=name):
                    e.workers["fails"], clock = fails(err), iter((0, late))
                    child = e.delegate(e.open("loop", passport="barry"), "map", "explore", [])
                    if part == "step":
                        child = e.append(child, {"id": "s1", "worker": "fails", "input": {}})
                    with mock.patch.object(engine, "monotonic", lambda: next(clock)):
                        if part == "step":
                            e.execute(child)
                        else:
                            with self.assertRaises(engine.Stopped):
                                e.turn(child, "t1", mock.Mock(side_effect=err))
                    child = e.load(child["runId"])
                    found = [k for k, *_ in kinds(self, child["runId"])]
                    self.assertEqual(found.count("budget.refused"), 1 if late > 1 else 0)
                    self.assertEqual("cut off; its run worked 10000 seconds" in child["error"]["message"], late > 1)
                    self.assertEqual(bool(e.unknown_charges(child)), name != "known")

    def test_a_turn_cancelled_as_it_failed_over_budget_is_still_audited_as_over(self):
        e = self.engine
        child = e.delegate(e.open("loop", passport="barry"), "map", "explore", [])

        def gave_up(_key):
            e.cancel(child["runId"], by="ci")
            raise measured("stopped waiting", usd=2)
        with self.assertRaises(engine.Stopped):
            e.turn(child, "t1", gave_up)
        self.assertEqual([k for k, *_ in kinds(self, child["runId"])][-3:],
                         ["turn.failed", "budget.refused", "run.cancelled"])

    def test_money_held_for_a_delegate_isnt_reported_as_spent(self):
        e = self.engine
        root = e.open("loop", passport="barry")
        e.delegate(root, "map", "explore", [])
        root["budget"] = {"usd": 0.4, "tokens": 10 ** 9}
        self.assertRegex(e.over_run_budget(root), "^spent or reserved for its delegates 0.5 usd, over its budget")
        root["delegations"] = []
        root["cost"]["usd"] = 0.5
        self.assertRegex(e.over_run_budget(root), "^spent 0.5 usd, over its budget")

    def test_a_rollback_compensates_a_declined_step_only_if_it_may_have_started(self):
        e = self.engine
        for cut, calls in ((True, 1), (False, 0)):
            with self.subTest(cut=cut):
                e.workers["undo"] = undone = mock.Mock(return_value=({}, {"usd": 0.0, "tokens": 0}))
                e.workers["dies"] = fails(KeyboardInterrupt())
                run = e.execute(e.append(e.open("loop"), {"id": "s1", "worker": "echo", "input": {}}))
                run = e.append(run, {"id": "s2", "worker": "dies", "input": {}, "actions": [{"action": "fs.write"}]})
                run["plan"]["steps"][1]["compensate"] = {"worker": "undo", "input": {},
                                                         "actions": [{"action": "fs.write"}]}
                if cut:
                    with self.assertRaises(KeyboardInterrupt):
                        e.execute(run)
                    run = e.load(run["runId"])
                run["plan"]["steps"][1]["approval"] = True  # it now waits for a person
                run = e.execute(run)
                self.assertEqual(run["status"], "input_required")
                run = e.deny(run["runId"], "no", by="ci", direction="do something else")
                self.assertEqual(run["steps"]["s2"]["status"], "declined")
                run = e.finish(run, "done")
                self.assertEqual(e.unknown_charges(run), ["step s2"] if cut else [])
                run = e.rollback(run["runId"], "s1", by="ci", reason="undo it")
                self.assertEqual((undone.call_count, run["steps"]["s2"]["status"]),
                                 (calls, "rolledBack" if cut else "declined"))

    def test_a_delegate_known_to_have_spent_more_than_its_reserve_counts_as_what_it_spent(self):
        e = self.engine
        root = e.open("loop", passport="barry")
        whole = self.left_for_the_next(root)
        child = e.delegate(root, "map", "explore", [])
        over = {"usd": round(child["budget"]["usd"] * 2, 6), "tokens": 10}
        with self.assertRaises(engine.Stopped):  # over its budget, and its cost is known
            e.turn(child, "t1", self.model("dear", **over))
        child = e.load(child["runId"])
        child["turns"]["t0"] = {"status": "failed", "cost": None}
        e.save(child)
        self.assertEqual(e.unknown_charges(child), ["turn t0"])
        self.assertEqual(self.left_for_the_next(root), {"usd": round(whole["usd"] - over["usd"], 6),
                                                        "tokens": whole["tokens"] - child["budget"]["tokens"]})

    def test_a_step_with_no_time_left_never_starts_and_costs_nothing(self):
        receipt = self.tmp / "receipt"
        with self.assertRaises(engine.NoTimeLeft):
            engine.call_worker(starts_then_hangs, {"receipt": str(receipt)}, "key", {"seconds": 0})
        self.assertFalse(receipt.exists())
        self.assertEqual(engine.charge_of(engine.NoTimeLeft("x")), {"usd": 0.0, "tokens": 0})

    def test_running_a_step_again_doesnt_settle_what_its_first_attempt_left_unknown(self):
        e = self.engine
        e.workers["fails"] = mock.Mock(side_effect=ValueError("bad"))
        plan = {"name": "two", "version": 1, "inputs": {}, "output": "done",
                "steps": [{"id": "a", "worker": "echo", "input": {}}, {"id": "b", "worker": "fails", "input": {}}]}
        with mock.patch.object(engine, "load_plan", return_value=plan):
            run = e.start("two")
            self.assertEqual(e.unknown_charges(run), ["step b"])
            run = e.rollback(run["runId"], "a", by="ci", reason="try again")
            self.assertEqual(e.unknown_charges(run), ["step b"])
            e.workers["fails"] = self.workers["echo"]
            run = e.resume(run["runId"])
        self.assertEqual((run["status"], run["steps"]["b"]["attempt"]), ("completed", 2))
        self.assertEqual(e.unknown_charges(run), ["step b (attempt 1)"])

    def test_a_run_mid_call_reports_still_stopping_and_what_its_call_allows(self):
        e = self.engine
        self.workers["stoppable"] = stoppable
        e = self.make()
        run = e.append(e.open("loop"), {"id": "s1", "worker": "stoppable", "input": {}})
        run["steps"]["s1"].update(status="working", startedAt=engine.now())  # as its process sees it mid-call
        run2 = e.append(e.open("loop"), {"id": "s1", "worker": "echo", "input": {}})
        for r in (run, run2):
            r["steps"]["s1"].update(status="working", startedAt=engine.now())
            e.save(r)
            e.cancel(r["runId"], by="ci")
        declared, unknown = e.tree(run["runId"]), e.tree(run2["runId"])
        self.assertEqual(declared["state"], "stopping")
        self.assertEqual(declared["active"], [{"call": "step s1", "interruptible": False, "within": 5}])
        self.assertEqual(unknown["active"], [{"call": "step s1", "interruptible": False, "within": None}])
        self.assertIn("once its running call returns", unknown["next"])
        self.assertIn("returns within 5s on its own", engine.describe(declared)[0])
        self.assertIn("can't be interrupted", engine.describe(unknown)[0])

    def test_a_capped_worker_is_ended_part_way_and_its_effect_and_cost_stay_unknown(self):
        e = self.engine
        run = e.append(e.open("loop"), {"id": "slow", "worker": "wait", "input": {"seconds": 30},
                                         "budget": {"seconds": 60}})
        threading.Timer(1.0, lambda: self.make().cancel(run["runId"], by="ci")).start()
        started = time.monotonic()
        run = e.execute(run)
        self.assertLess(time.monotonic() - started, 15, "the stop ended the worker's process")
        state = run["steps"]["slow"]
        self.assertEqual((run["status"], state["status"], state["effect"], state["cost"]),
                         ("cancelled", "interrupted", "unknown", None))
        self.assertEqual(e.unknown_charges(run), ["step slow"])
        self.assertEqual(engine.cancellation(engine.wait, {"seconds": 60}), {"interruptible": True, "within": 0.5})
        entries(self)  # the audit log's chain still holds

    def test_the_tree_command_shows_what_finished_stopped_and_remains(self):
        e = self.engine
        root, child, deeper = self.job()
        e.finish(e.load(deeper["runId"]), "reviewed")
        e.cancel(child["runId"], by="ci")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = engine.cmd_tree(Namespace(run_id=root["runId"], json=False), e)
        lines = out.getvalue().splitlines()
        self.assertEqual(code, 1)  # something is still active
        self.assertIn(f"{root['runId']} (barry): active", lines[0])
        self.assertIn(f"  {child['runId']} (explore): stopping", lines[1])
        self.assertIn("holding $0.5000 in reserve", lines[1])
        self.assertIn(f"    {deeper['runId']} (code-review): finished", lines[2])
        self.assertEqual(lines[-1], "totals: 1 finished, 1 stopping, 1 active; $0.5000 still held in reserve")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            engine.cmd_tree(Namespace(run_id=root["runId"], json=True), e)
        self.assertEqual(json.loads(out.getvalue())["totals"]["stopping"], 1)

    def flat(self, node):
        return [node] + [n for c in node["children"] for n in self.flat(c)]


if __name__ == "__main__":
    unittest.main()
