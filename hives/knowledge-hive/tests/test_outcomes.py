"""Tests for cost per accepted outcome (scripts/outcomes.py) and the ledger and results
fields that join spend to outcomes. Synthetic ledgers, results and queues only.

Standard library only. Run from the repo root:
  python3 -B -m unittest discover -s hives/knowledge-hive/tests
"""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

HIVE = Path(__file__).resolve().parent.parent


def load(name):
    spec = importlib.util.spec_from_file_location(name, HIVE / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


outcomes = load("outcomes")
knowledge = load("check_knowledge")
START, END = datetime(2030, 3, 1, tzinfo=timezone.utc), datetime(2030, 4, 1, tzinfo=timezone.utc)


def spent(usd=0.1, at="2030-03-05T10:00:00Z", passport="barry", capability="orchestration", basis="metered",
          **join):
    e = {"at": at, "basis": basis, "passport": passport, "capability": capability, **join}
    if usd is not None:
        e["usd"] = usd
    else:
        e["tokens"] = 100
    return e


def result(rid, outcome="passed", kind="run", evidence=(), **more):
    return {"id": rid, "at": "2030-04-02T00:00:00Z", "kind": kind, "subject": "synthetic", "outcome": outcome,
            "summary": "synthetic", "evidence": list(evidence) or [{"kind": "note", "text": "synthetic"}], **more}


def evaluation(rid, met, of, usd=9.0):
    return result(rid, kind="eval", eval={"passport": "patricia", "version": 1, "pins": "sha256:" + "1" * 64,
                                          "suite": "cases.json", "baseline": None, "findings": [],
                                          "runs": [{"met": met, "ran": of, "of": of, "missed": [], "usd": usd}]})


def approval(run_id, status="answered", decision="approved"):
    return {"id": f"sha256:{run_id}", "kind": "approval", "source": {"runId": run_id, "step": "s1"},
            "createdAt": "2030-03-05T10:00:00Z", "status": status,
            "answer": {"decision": decision, "by": "usr_0000001"} if status == "answered" else None}


class Outcomes(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs named pipes")
    def test_a_named_pipe_a_folder_or_a_link_in_the_queue_is_skipped(self):
        def stop(*_):
            raise AssertionError("it waited on a named pipe")

        self.addCleanup(signal.signal, signal.SIGALRM, signal.signal(signal.SIGALRM, stop))
        self.addCleanup(signal.alarm, 0)
        signal.alarm(20)
        os.mkfifo(self.tmp / "pipe.json")
        (self.tmp / "folder.json").mkdir()
        for name, link in (("symbolic", os.symlink), ("hard", os.link)):
            (self.tmp / name).write_text(json.dumps(approval(f"run_{name}")))
            link(self.tmp / name, self.tmp / f"{name}.json")
        (self.tmp / "run.json").write_text(json.dumps(approval("run_a")))
        self.assertEqual(outcomes.queue(self.tmp), ([approval("run_a")], 4))

    def run_report(self, ledger, results=(), items=None, start=START, end=END):
        (self.tmp / "ledger.jsonl").write_text("".join((e if isinstance(e, str) else json.dumps(e)) + "\n"
                                                       for e in ledger))
        (self.tmp / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in results))
        queue = None
        if items is not None:
            queue = self.tmp / "queue"
            queue.mkdir(exist_ok=True)
            for n, i in enumerate(items):
                (queue / f"{n}.json").write_text(json.dumps(i))
        return outcomes.report([self.tmp / "ledger.jsonl"], [self.tmp / "results.jsonl"], queue, start, end)

    def test_an_approval_whose_decision_cant_be_read_leaves_its_run_waiting(self):
        for bad in (["denied"], {"denied": 1}, None, 5, "open", "SECRET"):
            with self.subTest(decision=bad):
                results = [result("r1", evidence=[{"kind": "run", "runId": "run_a"}])]
                out = self.run_report([spent(runId="run_a")], results, [approval("run_a", decision=bad)])
                [judged] = out["work"]
                self.assertEqual((judged["outcomes"], judged["accepted"]), (0, 0), judged)
                self.assertIn("has an answer that can't be read", judged["why"])
                out = self.run_report([spent(runId="run_a")], results,
                                      [approval("run_a", decision="denied"), approval("run_a", decision=bad)])
                self.assertIn("was denied or expired", out["work"][0]["why"])
                self.assertNotIn("SECRET", json.dumps(out))

    @staticmethod
    def row(out, agent):
        return next(r for r in out["rows"] if r["agent"] == agent)

    def test_no_run_is_accepted_while_a_queue_file_that_may_hold_a_denial_cant_be_read(self):
        ledger = [spent(runId="run_a"), spent(runId="run_b"), spent(runId="run_c"), spent(taskId="t1")]
        results = [result("r1", evidence=[{"kind": "run", "runId": "run_a"}, {"kind": "task", "taskId": "t1"}]),
                   result("r2", "failed", evidence=[{"kind": "run", "runId": "run_b"}])]
        denied = dict(approval("run_a", decision="denied"), id="sha256:" + "9" * 64)
        listing = [sys.executable, HIVE.parent / "workflows-hive" / "scripts" / "review_queue.py",
                   "--state-dir", self.tmp / "runs"]
        for text in ("{", "[]", "5", "[" * 200000, json.dumps(dict(denied, status=["answered"])),
                     json.dumps(dict(denied, source=None)), json.dumps(dict(denied, source={"runId": 5})),
                     json.dumps(dict(denied, source={"runId": ""})), json.dumps(dict(denied, source={"runId": "run_a/b"})),
                     json.dumps(dict(denied, kind=None)), json.dumps(dict(denied, kind=["approval"])),
                     json.dumps(dict(denied, kind="")), json.dumps(dict(denied, kind="aproval")),
                     *(json.dumps(dict(denied, kind=kind, source=source)) for source in (denied["source"], None)
                       for kind in outcomes.ITEM_SOURCE if kind != "approval"),
                     json.dumps(dict(denied, kind="escalation", source={"runId": "run_a/b", "ask": "q"}))):
            with self.subTest(text=text[:40]):
                queue = self.tmp / "queue"
                queue.mkdir(exist_ok=True)
                bad = queue / f"{'9' * 64}.json"
                bad.write_text(text)
                out = self.run_report(ledger, results, [approval("run_c", decision="denied")])
                judged = {w["id"]: (w["outcomes"], w["accepted"]) for w in out["work"]}
                self.assertEqual(judged, {"run_a": (0, 0), "run_b": (1, 0), "run_c": (1, 0), "t1": (1, 1)})
                self.assertEqual(out["coverage"]["unreadQueueFiles"], 1)
                said = "\n".join(outcomes.table(out))
                self.assertIn("coverage  1 queue file can't be read, so no run counts as accepted", said)
                self.assertIn("review_queue.py list --all names", said)  # and it does:
                listed = subprocess.run([*listing, "list", "--all"], capture_output=True, text=True).stdout
                self.assertRegex(listed, "(?m)^.*9{12}.*(malformed|unreadable)|^unreadable.*9{12}")
        for kind, needs in outcomes.ITEM_SOURCE.items():  # no approval of a run
            if kind != "approval":
                bad.write_text(json.dumps({"id": "x", "kind": kind, "status": None, "source": dict.fromkeys(needs, "run_a")}))
                out = self.run_report(ledger, results, [])
                self.assertEqual((out["coverage"]["unreadQueueFiles"], out["totals"]["run"]["accepted"]), (0, 1), kind)
        self.assertNotIn("queue file", "\n".join(outcomes.table(out)))

    def test_the_queue_is_read_as_the_engine_writes_it(self):
        spec = importlib.util.spec_from_file_location("engine", HIVE.parent / "workflows-hive" / "scripts" / "run.py")
        engine = importlib.util.module_from_spec(spec)
        with mock.patch.object(sys, "path", [str(HIVE.parent / "workflows-hive" / "scripts"), *sys.path]):
            spec.loader.exec_module(engine)
        self.assertEqual(outcomes.ITEM_SOURCE, engine.ITEM_SOURCE)
        self.assertEqual(outcomes.RUN_ID.pattern, engine.RUN_ID.pattern)

    def test_a_queue_folder_that_cant_be_listed_stops_the_report(self):
        (self.tmp / "ledger.jsonl").write_text(json.dumps(spent(runId="run_a")) + "\n")
        (self.tmp / "file").write_text("{}")
        shut = self.tmp / "shut"
        shut.mkdir()
        shut.chmod(0)
        self.addCleanup(shut.chmod, 0o700)
        for name in ("missing", "file", "shut"):
            if name == "shut" and os.access(shut, os.R_OK):  # root reads it all the same
                continue
            with self.subTest(queue=name), self.assertRaises(SystemExit) as stopped:
                outcomes.main(["--ledger", str(self.tmp / "ledger.jsonl"), "--queue", str(self.tmp / name)])
            self.assertIn(f"{name} can't be listed", str(stopped.exception))
        (self.tmp / "empty").mkdir()
        self.assertEqual(outcomes.queue(self.tmp / "empty"), ([], 0))
        self.assertEqual(outcomes.queue(None), ([], 0))

    def test_an_approval_that_was_cancelled_can_be_read(self):
        results = [result("r1", evidence=[{"kind": "run", "runId": "run_a"}])]
        [judged] = self.run_report([spent(runId="run_a")], results, [approval("run_a", decision="cancelled")])["work"]
        self.assertEqual(judged["outcomes"], 1, judged)

    def test_an_evaluation_costs_its_tagged_calls_per_case_met(self):
        out = self.run_report([spent(0.1, passport="patricia", capability="governance-review", evaluation="e1"),
                               spent(0.1, passport="patricia", capability="governance-review", evaluation="e1")],
                              [evaluation("e1", 3, 4)])
        s = self.row(out, "patricia")["work"]["eval"]
        self.assertEqual((s["units"], s["outcomes"], s["accepted"]), (1, 4, 3))
        self.assertEqual(s["spend"]["usd"], 0.2, "the ledger's spend; the result's own $9 isn't added")
        self.assertEqual(s["perAccepted"], round(0.2 / 3, 6))

    def test_a_run_is_accepted_only_when_it_passed_and_no_approval_was_denied(self):
        ledger = [spent(0.3, runId="run_a"), spent(0.2, runId="run_b"), spent(0.5, runId="run_c"),
                  spent(0.4, runId="run_d")]
        results = [result("r-a", evidence=[{"kind": "run", "runId": "run_a"}]),
                   result("r-b", evidence=[{"kind": "run", "runId": "run_b"}])]
        out = self.run_report(ledger, results, [approval("run_b", decision="denied"), approval("run_d", "open")])
        s = self.row(out, "barry")["work"]["run"]
        self.assertEqual((s["units"], s["outcomes"], s["accepted"], s["awaiting"]), (4, 2, 1, 2))
        self.assertEqual(s["spend"]["usd"], 0.5, "spend on the two runs with an outcome")
        self.assertEqual(s["awaitingSpend"]["usd"], 0.9, "awaiting is shown apart, never as waste")
        self.assertEqual(s["perAccepted"], 0.5)
        why = {w["id"]: w["why"] for w in out["work"]}
        self.assertIn("denied or expired", why["run_b"])
        self.assertIn("no result names it", why["run_c"])
        self.assertIn("still open", why["run_d"])

    def test_a_review_stood_or_was_overturned_by_its_result(self):
        review = {"passport": "patricia", "capability": "governance-review"}
        out = self.run_report([spent(0.01, taskId="t1", **review), spent(0.01, taskId="t2", **review),
                               spent(0.01, taskId="t3", **review)],
                              [result("c1", kind="check", evidence=[{"kind": "task", "taskId": "t1"}]),
                               result("c2", "failed", kind="check", evidence=[{"kind": "task", "taskId": "t2"}])])
        s = self.row(out, "patricia")["work"]["task"]
        self.assertEqual((s["outcomes"], s["accepted"], s["awaiting"]), (2, 1, 1))
        why = {w["id"]: w["why"] for w in out["work"]}
        self.assertIn("the verdict stood", why["t1"])
        self.assertIn("overturned", why["t2"])

    def test_unattributed_and_unpriced_spend_is_shown_not_dropped(self):
        out = self.run_report([spent(0.7), spent(None, runId="run_a"), "not json"],
                              [result("r-a", evidence=[{"kind": "run", "runId": "run_a"}])])
        barry = self.row(out, "barry")
        self.assertEqual((barry["unattributed"]["usd"], out["unattributed"]["entries"]), (0.7, 1))
        run = barry["work"]["run"]
        self.assertEqual((run["spend"]["usd"], run["spend"]["unpriced"], run["perAccepted"]), (None, 1, None),
                         "an unpriced entry is unknown, never free")
        self.assertEqual(out["coverage"]["unreadLines"], 1)

    def test_partly_unpriced_spend_gives_a_lower_bound_not_a_figure(self):
        self.run_report([spent(0.5, runId="run_a"), spent(None, runId="run_a")],
                        [result("r-a", evidence=[{"kind": "run", "runId": "run_a"}])])
        with contextlib.redirect_stdout(io.StringIO()) as text:
            outcomes.main(["--ledger", str(self.tmp / "ledger.jsonl"), "--results", str(self.tmp / "results.jsonl"),
                           "--month", "2030-03", "--json"])
        s = json.loads(text.getvalue())["totals"]["run"]
        self.assertEqual((s["spend"]["usd"], s["spend"]["unpriced"], s["perAccepted"], s["perAcceptedAtLeast"]),
                         (0.5, 1, 0.5, True))
        with contextlib.redirect_stdout(io.StringIO()) as text:
            outcomes.main(["--ledger", str(self.tmp / "ledger.jsonl"), "--results", str(self.tmp / "results.jsonl"),
                           "--month", "2030-03"])
        self.assertIn("at least $0.5000 per accepted run", text.getvalue())

    def test_work_several_agents_spent_on_is_counted_once_in_the_totals(self):
        out = self.run_report([spent(0.3, runId="run_a"), spent(0.2, runId="run_a", passport="helper")],
                              [result("r-a", evidence=[{"kind": "run", "runId": "run_a"}])])
        self.assertEqual([r["shared"] for r in out["rows"]], [1, 1])
        self.assertEqual((out["totals"]["run"]["units"], out["totals"]["run"]["accepted"]), (1, 1))
        self.assertEqual(out["totals"]["run"]["spend"]["usd"], 0.5)

    def test_the_period_bounds_spend_and_a_correction_supersedes(self):
        out = self.run_report([spent(0.3, runId="run_a"), spent(9.0, runId="run_a", at="2030-02-27T00:00:00Z")],
                              [result("r-a", evidence=[{"kind": "run", "runId": "run_a"}]),
                               result("r-a2", "failed", evidence=[{"kind": "run", "runId": "run_a"}],
                                      supersedes="r-a")])
        s = out["totals"]["run"]
        self.assertEqual((s["spend"]["usd"], s["accepted"]), (0.3, 0), "only March's spend; the correction stands")

    def test_reading_writes_nothing_and_the_text_says_what_it_didnt_read(self):
        self.run_report([spent(0.1, runId="run_a")])
        before = {p: p.read_bytes() for p in self.tmp.rglob("*") if p.is_file()}
        with contextlib.redirect_stdout(io.StringIO()) as out:
            outcomes.main(["--ledger", str(self.tmp / "ledger.jsonl"), "--results", str(self.tmp / "results.jsonl"),
                           "--month", "2030-03"])
        self.assertEqual({p: p.read_bytes() for p in self.tmp.rglob("*") if p.is_file()}, before)
        text = out.getvalue()
        self.assertIn("coverage  queue not given", text)
        self.assertIn("1 awaiting an outcome, $0.1000", text)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            outcomes.main(["--ledger", str(self.tmp / "ledger.jsonl"), "--month", "March"])

    def test_the_checker_reads_the_join_fields(self):
        problems = []
        knowledge_dir = self.tmp / "knowledge"
        knowledge_dir.mkdir()
        (knowledge_dir / "ledger.jsonl").write_text(json.dumps(spent(0.1, evaluation="e1")) + "\n"
                                                    + json.dumps(spent(0.1, evaluation="")) + "\n")
        knowledge.check_ledger(knowledge_dir / "ledger.jsonl", problems.append)
        self.assertEqual(problems, ["ledger.jsonl:2: evaluation must be a non-empty string"])
        problems = []
        (knowledge_dir / "results.jsonl").write_text(
            json.dumps(result("c1", kind="check", evidence=[{"kind": "task", "taskId": "t1"}])) + "\n")
        knowledge.check_results(knowledge_dir / "results.jsonl", problems.append)
        self.assertEqual(problems, [])

    def check_line(self, **fields):
        path, problems = self.tmp / "ledger.jsonl", []
        path.write_text(json.dumps(spent(0.1, **fields)) + "\n")
        knowledge.check_ledger(path, problems.append)
        return problems

    def test_the_checker_reads_what_a_provider_said_about_a_call(self):
        detail = {"input": 100, "output": 20}
        good = {"tokens": 120, "tokenDetail": {**detail, "cacheRead": 60, "cacheWrite": 40, "reasoning": 20},
                "servedModel": "gpt-test-2030-01-01", "requestId": "req_1",
                "usage": {"prompt_tokens": 100, "prompt_tokens_details": {"cached_tokens": 60}}}
        self.assertEqual(self.check_line(**good), [])
        self.assertEqual(self.check_line(tokens=120, tokenDetail=detail), [], "a line from before the new fields")
        self.assertEqual(self.check_line(tokens=120, tokenDetail=detail, missing={
            "servedModel": "not-exposed", "requestId": "not-collected", "cacheRead": "pending"}), [])
        cases = (
            ({"tokenDetail": {**detail, "cacheRead": 61, "cacheWrite": 40}}, "cacheRead and cacheWrite must fit inside input"),
            ({"tokenDetail": {**detail, "reasoning": 21}}, "reasoning must fit inside output"),
            ({"tokenDetail": {**detail, "reasoning": None}}, "all non-negative integers"),
            ({"tokenDetail": {**detail, "audio": 1}}, "all non-negative integers"),
            ({"tokenDetail": {"input": 100, "cacheRead": 1}}, "all non-negative integers"),
            ({"servedModel": "Dear Sam, here is"}, "servedModel must be an identifier"),
            ({"requestId": ""}, "requestId must be an identifier"),
            ({"usage": {}}, "only named numbers"),
            ({"usage": {"note": "text"}}, "only named numbers"),
            ({"usage": {"Dear Sam": 1}}, "only named numbers"),
            ({"usage": {"a": {"b": {"c": 1}}}}, "only named numbers"),
            ({"missing": {}}, "missing must give"),
            ({"missing": {"cacheRead": "unknown"}}, "missing must give"),
            ({"missing": {"usd": "pending"}}, "missing must give"),
            ({"missing": {"requestId": "pending"}}, "requestId is given, so it can't be missing"),
            ({"missing": {"reasoning": "pending"}}, "reasoning is given, so it can't be missing"),
        )
        for change, expected in cases:
            with self.subTest(change=change):
                [problem] = self.check_line(**{**good, **change})
                self.assertIn(expected, problem)

    def test_the_new_fields_change_no_total(self):
        old = [spent(0.1, runId="r1", tokens=120, tokenDetail={"input": 100, "output": 20}), spent(0.2, taskId="t1")]
        new = [{**old[0], "tokenDetail": {"input": 100, "output": 20, "cacheRead": 60, "reasoning": 5},
                "servedModel": "gpt-test", "requestId": "req_1", "usage": {"prompt_tokens": 100}},
               {**old[1], "missing": {"cacheRead": "not-exposed"}}]
        self.assertEqual(self.run_report(old), self.run_report(new))


if __name__ == "__main__":
    unittest.main()
