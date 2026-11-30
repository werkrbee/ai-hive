"""observability-hive's health, performance and quality projection (scripts/health.py):
rates with their denominators, nearest-rank percentiles, where a unit's time went, whose
failure it was, gaps apart from outages, quality from evaluations only, objectives and their
alert proposals, one caller and one tenant at a time, and the report. Synthetic signals only;
nothing is sent."""
import contextlib
import hashlib
import importlib.util
import io
import json
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

HIVE = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("health", HIVE / "scripts" / "health.py")
health = importlib.util.module_from_spec(spec)
spec.loader.exec_module(health)
export, check_signals = health.export, health.lifecycle.check_signals

NOW = datetime(2030, 3, 10, 12, 0, tzinfo=timezone.utc)
PINS = "sha256:" + "1" * 64


def t(seconds_ago):
    return (NOW - timedelta(seconds=seconds_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def hexid(*parts, size=16):
    return hashlib.sha256(":".join(map(str, parts)).encode()).hexdigest()[:size]


def span(name, trace, sid, start, end, parent=None, error=None, tenant="tenant-a", **correlation):
    s = {"contract": "1.0", "kind": "span", "name": name, "tenant": tenant,
         "source": {"producer": "workflows-hive/engine", "version": "test"},
         "conventions": {"genai": "v0.1.0", "core": "v1.45.0"}, "observedAt": t(start), "basis": "measured",
         "correlation": correlation, "trace": {"traceId": hexid(trace, size=32), "spanId": hexid(trace, sid),
                                               "sampled": True},
         "startAt": t(start), "endAt": t(end), "status": "error" if error else "ok",
         "attributes": {"error.type": error} if error else {}}
    if parent:
        s["trace"]["parentSpanId"] = hexid(trace, parent)
    assert check_signals.check(s)[0] == [], check_signals.check(s)
    return s


def event(name, at, decision, **correlation):
    s = {"contract": "1.0", "kind": "event", "name": name, "tenant": "tenant-a",
         "source": {"producer": "workflows-hive/engine", "version": "test"},
         "conventions": {"genai": "v0.1.0", "core": "v1.45.0"}, "observedAt": t(at), "basis": "measured",
         "correlation": correlation, "attributes": {"io.werkrbee.decision": decision}}
    assert check_signals.check(s)[0] == [], check_signals.check(s)
    return s


def run(trace, start, end, error=None, agent="barry", **correlation):
    return span("io.werkrbee.run", trace, "root", start, end, error=error, agent=agent, runId=f"run_{trace}",
                **correlation)


def child(name, trace, sid, start, end, error=None, agent="barry", parent="root", **correlation):
    return span(name, trace, sid, start, end, parent=parent, error=error, agent=agent, **correlation)


def row(name, scores=()):
    r = {"passport": name, "pins": PINS, "eval": None, "evaluations": []}
    if scores:
        r["eval"] = {"suite": "suite.json", "baseline": {"result": f"{name}-1", "met": scores[0], "of": 15}}
        r["evaluations"] = [{"id": f"{name}-{n}", "at": f"2030-0{n}-01T00:00:00Z", "outcome": "passed", "pins": PINS,
                             "runs": [{"met": met, "of": 15}]} for n, met in enumerate(scores, 1)]
    return r


class Repo:
    def __init__(self, *rows):
        self.rows = {r["passport"]: r for r in rows}


class Health(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def scope(self, signals, tenant="tenant-a", **more):
        folder = self.tmp / "signals" / export.folder(tenant)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "signals-2030-03-10.jsonl").write_text("".join(json.dumps(s) + "\n" for s in signals))
        path = self.tmp / "scope.json"
        path.write_text(json.dumps({"tenant": "tenant-a", "sources": {"signals": "signals"}, **more}))
        return path

    def build(self, signals, repo=None, **kw):
        out = health.build(self.scope(signals, **kw.pop("scope", {})), "tenant-a", now=NOW,
                           repo=repo or Repo(row("barry"), row("patricia")), **kw)
        return {a["agent"]: a for a in out["agents"]}, out

    def test_percentiles_are_nearest_rank_and_rates_keep_their_denominators(self):
        self.assertEqual([health.percentile(range(1, 21), p) for p in (50, 95, 100)], [10, 19, 20])
        self.assertEqual((health.percentile([7], 95), health.percentile([], 50)), (7, None))
        signals = [run(f"r{n}", 1000 + n * 10, 1000 + n * 10 - (n + 1), error="run.failed" if n == 0 else None)
                   for n in range(4)]  # durations 1, 2, 3 and 4 seconds, the first failed
        barry = self.build(signals)[0]["barry"]
        self.assertEqual(barry["completion"], {"value": 0.75, "good": 3, "of": 4})
        self.assertEqual((barry["errors"]["value"], barry["errors"]["agent"]), (0.25, 1))
        self.assertEqual((barry["latency"]["p50"], barry["latency"]["p95"]), (2.0, 4.0))
        self.assertEqual(barry["throughput"]["perHour"], round(4 / 168, 6))

    def test_a_slow_tool_and_a_slow_model_are_told_apart(self):
        signals = [run("a", 100, 90), child("chat model-a", "a", "m", 99, 91),
                   run("b", 50, 40), child("execute_tool search", "b", "x", 49, 41)]
        barry = self.build(signals)[0]["barry"]
        self.assertEqual((barry["time"]["model"], barry["time"]["tool"]), (8.0, 8.0))
        self.assertEqual((barry["time"]["queue"], barry["time"]["runtime"]), (2.0, 2.0))
        one = health.units(signals, NOW - timedelta(hours=1), NOW)
        parts = [health.breakdown(u)[0] for u in one]
        self.assertEqual([p["model"] for p in parts], [8.0, 0.0])
        self.assertEqual([p["tool"] for p in parts], [0.0, 8.0])

    def test_delegated_time_and_its_overlap_with_the_agents_own_work(self):
        signals = [run("d", 100, 70), child("io.werkrbee.step", "d", "s1", 98, 72, step="s1", runId="run_d"),
                   child("io.werkrbee.task", "d", "task", 95, 75, agent="patricia", parent="s1", taskId="task-1"),
                   child("chat model-b", "d", "pm", 94, 76, agent="patricia", parent="task", taskId="task-1")]
        barry = self.build(signals)[0]["barry"]
        self.assertEqual(barry["time"]["delegated"], 20.0, "patricia's task, beneath barry's step")
        self.assertEqual(barry["time"]["tool"], 6.0, "the step's time outside the delegate's")
        self.assertEqual(barry["delegatedOverlap"], 0.0, "the step only holds the delegation")
        signals.append(child("chat model-a", "d", "bm", 90, 80, parent="s1", runId="run_d"))
        barry = self.build(signals)[0]["barry"]
        self.assertEqual(barry["delegatedOverlap"], 10.0, "its own model call while patricia worked")
        self.assertEqual(barry["time"]["delegated"], 20.0)

    def test_an_outage_is_not_missing_telemetry(self):
        signals = [run("up", 3 * 3600 + 30, 3 * 3600 + 20),
                   run("down", 2 * 3600 + 30, 2 * 3600 + 20, error="run.failed"),
                   child("chat model-a", "down", "m", 2 * 3600 + 29, 2 * 3600 + 21, error="timeout")]
        barry = self.build(signals, window="5h")[0]["barry"]
        self.assertEqual(barry["availability"], {"value": 0.5, "good": 1, "of": 2, "gaps": 3, "hours": 5})
        self.assertEqual(barry["errors"]["source"], 1, "the model timed out beneath it")
        self.assertEqual(barry["drill"]["failed"][0]["why"], "source")
        nothing = self.build([], window="5h")[0]["barry"]
        self.assertEqual((nothing["availability"]["value"], nothing["availability"]["gaps"]), (None, 5))
        self.assertEqual((nothing["freshness"], nothing["completion"]["value"]), ("unknown", None))

    def test_whose_failure_it_was(self):
        signals = [run("x", 100, 90, error="run.failed"),
                   child("io.werkrbee.task", "x", "t", 99, 91, agent="patricia", error="task.failed", taskId="t1"),
                   run("y", 80, 70, error="run.failed")]
        barry = self.build(signals)[0]["barry"]
        self.assertEqual((barry["errors"]["delegate"], barry["errors"]["agent"]), (1, 1))

    def test_retries_and_waiting_on_a_person(self):
        approval = "sha256:" + "9" * 64
        signals = [run("w", 200, 100), child("io.werkrbee.step", "w", "s1a", 199, 190, step="s1", runId="run_w"),
                   child("io.werkrbee.step", "w", "s1b", 189, 180, step="s1", runId="run_w"),
                   event("io.werkrbee.step.decided", 170, "paused", runId="run_w", step="s2", approval=approval),
                   event("io.werkrbee.approval.answered", 110, "approved", runId="run_w", step="s2",
                         approval=approval)]
        barry = self.build(signals)[0]["barry"]
        self.assertEqual(barry["retries"], {"steps": 1, "retried": 1, "attempts": 2})
        self.assertEqual(barry["time"]["human"], 60.0)
        self.assertEqual((barry["latency"]["p50"], barry["latency"]["workingP50"]), (100.0, 40.0))
        open_wait = [run("v", 50, 10), event("io.werkrbee.step.decided", 40, "paused", runId="run_v", step="s1",
                                             approval="sha256:" + "8" * 64)]
        self.assertEqual(self.build(open_wait)[0]["barry"]["waiting"][0]["since"], t(40))

    def test_quality_is_read_from_evaluations_and_a_decline_asserts_no_cause(self):
        agents, _ = self.build([run("q", 10, 5)], repo=Repo(row("barry", [15, 15, 12]), row("patricia")))
        q = agents["barry"]["quality"]
        self.assertEqual((q["trend"], q["latest"]["met"], q["sample"], q["evaluator"]),
                         ("declining", 12, 15, "trust_eval.py"))
        self.assertEqual(q["note"], "a trend is what the scores did, not why")
        self.assertEqual(agents["patricia"]["quality"]["state"], "unknown")
        self.assertEqual(agents["barry"]["completion"]["value"], 1.0, "completing is not quality")

    def slos(self, **changes):
        o = {"id": "barry-completion", "agent": "barry", "owner": "@team-a", "indicator": "completion",
             "objective": 0.9, "window": "1d", "minimumEvidence": 4, "runbook": "https://example.org/runbook",
             "alert": {"window": "1h", "burnRate": 2.0, "every": "6h"}}
        o.update(changes)
        path = self.tmp / "slos.json"
        path.write_text(json.dumps({"slos": [o]}))
        return path

    def test_an_objective_burning_its_budget_proposes_one_alert_per_window(self):
        signals = [run(f"ok{n}", 7200 + n * 60, 7200 + n * 60 - 5) for n in range(8)]
        signals += [run(f"bad{n}", 600 + n * 60, 600 + n * 60 - 5, error="run.failed") for n in range(2)]
        alert = {"window": "1h", "burnRate": 2.0, "every": "6h", "minimumEvidence": 2}
        _, out = self.build(signals, slos=self.slos(alert=alert))
        [o] = out["slos"]
        self.assertEqual((o["state"], o["sli"], o["burnRate"]), ("missed", 0.8, 10.0))
        self.assertFalse(o["proposal"]["sent"])
        again = health.build(self.tmp / "scope.json", "tenant-a", now=NOW + timedelta(minutes=5),
                             repo=Repo(row("barry"), row("patricia")), slos=self.slos(alert=alert))
        self.assertEqual(again["slos"][0]["proposal"]["key"], o["proposal"]["key"], "read again, still one")

    def test_a_burn_rate_needs_its_own_minimum_evidence(self):
        signals = [run(f"ok{n}", 7200 + n * 60, 7200 + n * 60 - 5) for n in range(20)]
        signals.append(run("bad", 300, 295, error="run.failed"))
        _, out = self.build(signals, slos=self.slos(alert={"window": "5m", "burnRate": 2.0, "every": "6h"}))
        [o] = out["slos"]
        self.assertEqual((o["state"], o["burnRate"], o["proposal"]), ("met", None, None))
        self.assertIn("1 units over 5m, fewer than the 4", o["burnWhy"])
        self.assertIn("burn rate unknown", health.slo_line(o))
        _, out = self.build(signals, slos=self.slos(alert={"window": "5m", "burnRate": 2.0, "every": "6h",
                                                          "minimumEvidence": 1}))
        self.assertEqual(out["slos"][0]["burnRate"], 10.0, "a floor of one, given, is honoured")
        with self.assertRaises(health.ScopeError):
            self.build([], slos=self.slos(alert={"window": "1h", "burnRate": 2.0, "every": "6h",
                                                 "minimumEvidence": 0}))

    def test_a_window_of_part_hours_counts_its_last_minutes(self):
        signals = [run("late", 120, 90, error="run.failed"), run("early", 80 * 60, 79 * 60)]
        barry = self.build(signals, window="90m")[0]["barry"]
        self.assertEqual(barry["availability"], {"value": 0.5, "good": 1, "of": 2, "gaps": 0, "hours": 2},
                         "the failure 90 seconds ago is in the newest hour; the success in the shorter first")
        short = self.build(signals, window="30m")[0]["barry"]["availability"]
        self.assertEqual((short["value"], short["of"], short["hours"]), (0.0, 1, 1), "a window under an hour")

    def test_an_objective_needs_its_minimum_evidence_and_rests_in_maintenance(self):
        signals = [run("only", 600, 595, error="run.failed")]
        _, out = self.build(signals, slos=self.slos())
        self.assertEqual(out["slos"][0]["state"], "unknown")
        self.assertIn("fewer than the 4", out["slos"][0]["why"])
        signals = [run(f"bad{n}", 600 + n * 60, 595 + n * 60, error="run.failed") for n in range(5)]
        window = [{"from": t(3600), "to": t(-3600)}]
        _, out = self.build(signals, slos=self.slos(minimumEvidence=1, maintenance=window))
        self.assertEqual(out["slos"][0]["state"], "unknown", "units in maintenance aren't counted")
        self.assertTrue(out["slos"][0]["maintenance"])

    def test_a_latency_objective_leaves_out_waiting_on_a_person(self):
        approval = "sha256:" + "7" * 64
        signals = [run("l", 400, 100), event("io.werkrbee.step.decided", 390, "paused", runId="run_l", step="s1",
                                             approval=approval),
                   event("io.werkrbee.approval.answered", 120, "approved", runId="run_l", step="s1", approval=approval)]
        _, out = self.build(signals, slos=self.slos(indicator="latency", threshold=60, minimumEvidence=1))
        self.assertEqual(out["slos"][0]["state"], "met")

    def test_an_slo_file_missing_a_field_is_refused_whole(self):
        for change in ({"owner": ""}, {"runbook": None}, {"objective": 1.5}, {"indicator": "vibes"},
                       {"agent": "nobody"}, {"alert": {"window": "1h"}}, {"window": "soon"},
                       {"minimumEvidence": True}, {"maintenance": {"from": "x"}}):
            with self.assertRaises(health.ScopeError, msg=change):
                self.build([], slos=self.slos(**change))

    def test_a_caller_reads_only_its_own_tasks(self):
        signals = [span("io.werkrbee.task", "mine", "root", 50, 40, agent="patricia", taskId="t1", client="c1"),
                   span("io.werkrbee.task", "theirs", "root", 30, 20, agent="patricia", taskId="t2", client="c2")]
        agents, out = self.build(signals, scope={"clients": ["c1"]})
        self.assertEqual(agents["patricia"]["units"], 1)
        self.assertNotIn("t2", json.dumps(out))
        self.assertEqual(out["coverage"]["signals"]["read"], 1, "another caller's signals aren't counted")

    def test_a_caller_keeps_the_waits_in_its_own_runs(self):
        approval = "sha256:" + "6" * 64
        signals = [run("cr", 200, 100, client="c1"),
                   event("io.werkrbee.step.decided", 190, "paused", runId="run_cr", step="s1", approval=approval),
                   event("io.werkrbee.approval.answered", 130, "approved", runId="run_cr", step="s1",
                         approval=approval),
                   run("other", 90, 80, client="c2"),
                   event("io.werkrbee.step.decided", 88, "paused", runId="run_other", step="s1",
                         approval="sha256:" + "5" * 64)]
        agents, out = self.build(signals, scope={"clients": ["c1"]})
        self.assertEqual((agents["barry"]["units"], agents["barry"]["time"]["human"]), (1, 60.0))
        self.assertEqual(agents["barry"]["waiting"], [], "the other caller's open wait isn't read")

    def test_another_tenants_signal_refuses_the_read(self):
        path = self.scope([run("z", 10, 5)])
        folder = self.tmp / "signals" / export.folder("tenant-a")
        with open(folder / "signals-2030-03-10.jsonl", "a") as f:
            f.write(json.dumps(span("io.werkrbee.run", "o", "root", 10, 5, tenant="tenant-b", agent="barry")) + "\n")
        with self.assertRaises(health.CrossTenant):
            health.build(path, "tenant-a", now=NOW, repo=Repo(row("barry")))

    def test_the_report_holds_the_same_numbers_and_is_accessible(self):
        signals = [run("h", 20, 10), run("i", 40, 35, error="run.failed")]
        _, out = self.build(signals)
        page = health.report(out)
        self.assertIn('<html lang="en">', page)
        self.assertIn("<caption>", page)
        self.assertEqual(page.count('scope="col"'), 9)
        self.assertIn('<th scope="row">', page)
        self.assertNotIn("<script", page)
        self.assertIn(health.pct(out["agents"][0]["completion"]), page)
        out["agents"][0]["agent"] = "<b>x</b>"
        self.assertNotIn("<b>x</b>", health.report(out), "values are escaped")

    def test_the_command_prints_and_writes_only_the_report_asked_for(self):
        path = self.scope([run("c", 20, 10)])
        before = {p: p.read_bytes() for p in self.tmp.rglob("*") if p.is_file()}
        with contextlib.redirect_stdout(io.StringIO()) as out:
            health.main(["list", "--scope", str(path), "--tenant", "tenant-a", "--json"])
        self.assertEqual(json.loads(out.getvalue())["tenant"], "tenant-a")
        self.assertEqual(before, {p: p.read_bytes() for p in self.tmp.rglob("*") if p.is_file()})
        page = self.tmp / "report.html"
        with contextlib.redirect_stdout(io.StringIO()):
            health.main(["report", "--scope", str(path), "--tenant", "tenant-a", "--out", str(page)])
        self.assertTrue(page.read_text().startswith("<!DOCTYPE html>"))


if __name__ == "__main__":
    unittest.main()
