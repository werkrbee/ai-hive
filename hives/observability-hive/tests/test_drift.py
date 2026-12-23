"""observability-hive's drift projection (scripts/drift.py): evaluation statuses kept apart,
rubrics never mixed into one trend, a changed score beside what lies between it and its
baseline without a cause, review decisions as they stand, and nothing written. Synthetic
results, queues, passports and signals only."""
import contextlib
import hashlib
import importlib.util
import io
import json
import unittest
from pathlib import Path

HIVE = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fixtures = load(TESTS / "test_lifecycle.py", "lifecycle_fixtures")
health_fixtures = load(TESTS / "test_health.py", "health_fixtures")
drift = load(HIVE / "scripts" / "drift.py", "drift")
row, signal, ref = fixtures.row, fixtures.signal, fixtures.ref
OLD, NEW = "c1c1c1c", "c2c2c2c"
SUITE = "suite.json"
SUITE_SHA = "b" * 64
ROLLBACK = "sha256:" + "d" * 64


def passport(version=3, model="m-1", suite=SUITE_SHA):
    return fixtures.passport("barry", version=version, pins={"model": {"publisher": "p", "name": model, "version": "1"},
                                                             "policy": {"sha256": fixtures.SHA},
                                                             "suite": {"sha256": suite}})


class Repo(fixtures.Repo):
    """The repository as the projection reads it, with passports and suites by commit."""

    def __init__(self, rows, at=None, suites=None):
        super().__init__(rows)
        self.at = at if at is not None else {OLD: passport(), NEW: passport(version=4, model="m-2")}
        self.suites = suites if suites is not None else {OLD: SUITE_CASES, NEW: SUITE_CASES}

    def passport_at(self, name, commit):
        return self.at.get(commit)

    def suite_at(self, relpath, commit):
        return self.suites.get(commit)


SUITE_CASES = {"cases": [{"id": "a"}, {"id": "b"}, {"id": "leak", "critical": True}]}


def result(rid, at, met, of=3, commit=OLD, findings=(), version=3, errored=(), missed=(), ran=None, runs=1):
    ev = {"passport": "barry", "version": version, "pins": f"sha256:{version:064d}", "suite": SUITE,
          "deployment": "rev-a", "baseline": "base",
          "runs": [{"met": met, "ran": of if ran is None else ran, "of": of, "missed": list(missed),
                    "errored": list(errored), "usd": 0.25, "seconds": 9.0}] * runs, "findings": list(findings)}
    if commit:
        ev["commit"] = commit
    return {"id": rid, "at": at, "kind": "eval", "subject": "barry orchestration trust evaluation",
            "outcome": "failed" if {"drift", "not-run"} & set(findings) else "partial" if findings else "passed",
            "summary": "synthetic", "evidence": [], "eval": ev}


def item(iid, finding, status="open", decision=None, result_id="now"):
    i = {"id": "sha256:" + hashlib.sha256(iid.encode()).hexdigest(), "kind": "drift",
         "source": {"passport": "barry", "version": 4, "result": result_id, "finding": finding},
         "agent": ref("barry", 4), "present": {"summary": "synthetic"}, "createdAt": "2030-03-08T00:00:00Z",
         "expiresAt": None, "status": status, "answer": None}
    if decision:
        i["answer"] = {"decision": decision, "by": "usr_0000001", "at": "2030-03-09T00:00:00Z", "via": "cli",
                       "reason": "a private note from a reviewer"}
    return i


def barry_row():
    r = row("barry")
    r["eval"] = {"baseline": {"result": "base", "met": 3, "of": 3}}
    return r


class Drift(unittest.TestCase):
    setUp = fixtures.Lifecycle.setUp
    audit = fixtures.Lifecycle.audit

    def build(self, results, items=(), signals=(), repo=None, **scope):
        (self.tmp / "results.jsonl").write_text("".join((r if isinstance(r, str) else json.dumps(r)) + "\n"
                                                        for r in results))
        queue = self.tmp / "queue"
        queue.mkdir(exist_ok=True)
        for i in items:
            (queue / f"{i['id'].split(':')[1]}.json").write_text(json.dumps(i))
        path = fixtures.Lifecycle.write(self, signals, **scope)
        s = json.loads(path.read_text())
        s["sources"].update(results=["results.jsonl"], queue="queue")
        path.write_text(json.dumps(s))
        out = drift.build(path, "tenant-a", now=fixtures.NOW, repo=repo or Repo([barry_row()]))
        return out["agents"][0], out

    def test_a_true_drift_is_linked_to_what_changed_without_a_cause(self):
        deployed = signal(drift.DEPLOYED, "2030-03-05T00:00:00Z", agent="barry", agentVersion=4, deployment="rev-b")
        old = health_fixtures.run("t1", 60, 30, deployment="rev-a", client="app-1")
        new = health_fixtures.run("t2", 30, 0, error="timeout", deployment="rev-b", client="app-1")
        for s, at in ((old, "2030-03-01T00:00:00Z"), (new, "2030-03-08T23:00:00Z")):  # within each period
            s["observedAt"] = s["startAt"] = at
            s["endAt"] = at[:-3] + "30Z"
        barry, _ = self.build([result("base", "2030-03-01T12:00:00Z", 3),
                               result("now", "2030-03-09T00:00:00Z", 1, commit=NEW, version=4, findings=["drift"],
                                      missed=["b", "leak"], runs=2)], signals=[deployed, old, new])
        c = barry["comparison"]
        self.assertEqual((c["state"], c["drift"]), ("changed", True))
        self.assertEqual([q["met"] for q in c["quality"]], [3, 1])
        self.assertEqual(c["safety"][1]["missed"], ["leak"], "safety is shown apart from quality")
        self.assertEqual(c["completion"][1], {"answered": 3, "of": 3, "errored": []})
        b = c["between"]
        self.assertEqual(b["pins"]["parts"], ["model"])
        self.assertEqual([(d["version"], d["deployment"]) for d in b["deployments"]], [(4, "rev-b")])
        self.assertEqual(b["runtime"]["current"]["cohorts"],
                         [{"deployment": "rev-b", "client": "app-1", "units": 1, "failed": 1}])
        self.assertEqual(b["runtime"]["baseline"]["units"], 1)
        self.assertEqual(b["note"], "linked by agent and time; none is asserted to be the cause")
        [now] = [e for e in barry["evaluations"] if e["id"] == "now"]
        self.assertEqual((now["status"], now["runs"], now["dimensions"]["quality"]["interval"]),
                         ("drift", 2, drift.interval(1, 3)))
        self.assertNotIn("latency", json.dumps(now["dimensions"]))

    def test_a_provider_error_is_not_run_never_drift_and_not_compared(self):
        barry, _ = self.build([result("base", "2030-03-01T12:00:00Z", 3),
                               result("mid", "2030-03-05T00:00:00Z", 2),
                               result("now", "2030-03-09T00:00:00Z", 1, findings=["not-run"], errored=["a", "b"])])
        [now] = [e for e in barry["evaluations"] if e["id"] == "now"]
        self.assertEqual((now["status"], now["dimensions"]["completion"]["errored"]), ("not-run", ["a", "b"]))
        self.assertIn("provider errored on 2", now["why"])
        c = barry["comparison"]
        self.assertEqual(c["state"], "not compared")
        self.assertEqual(c["lastScored"]["id"], "mid")
        self.assertNotIn("between", c)

    def test_missing_linkage_is_unknown_never_assumed(self):
        repo = Repo([barry_row()])
        barry, _ = self.build([result("now", "2030-03-09T00:00:00Z", 2, commit=None)], repo=repo)
        self.assertEqual(barry["comparison"]["state"], "unknown")
        self.assertIn("isn't readable", barry["comparison"]["why"])
        [now] = barry["evaluations"]
        self.assertFalse(now["rubric"]["verified"])
        self.assertEqual(now["dimensions"]["safety"]["state"], "unknown")
        barry, _ = self.build([result("base", "2030-03-01T12:00:00Z", 3),
                               result("now", "2030-03-09T00:00:00Z", 2, commit=None)], repo=repo)
        self.assertEqual(barry["comparison"]["state"], "not compared")
        self.assertIn("can't be verified", barry["comparison"]["why"])
        self.assertEqual(len(barry["series"]), 2, "an unverified rubric is a series of its own")

    def test_a_changed_rubric_is_never_one_trend(self):
        repo = Repo([barry_row()], at={OLD: passport(), NEW: passport(version=4, suite="c" * 64)})
        barry, _ = self.build([result("base", "2030-03-01T12:00:00Z", 3),
                               result("now", "2030-03-09T00:00:00Z", 1, commit=NEW, version=4)], repo=repo)
        c = barry["comparison"]
        self.assertEqual(c["state"], "not compared")
        self.assertIn("another digest", c["why"])
        self.assertEqual([s["trend"] for s in barry["series"]], ["one evaluation", "one evaluation"])
        barry, _ = self.build([result("base", "2030-03-01T12:00:00Z", 3),
                               result("now", "2030-03-09T00:00:00Z", 4, of=4)])
        self.assertIn("3 cases) then suite.json (4 cases)", barry["comparison"]["why"])

    def test_a_trend_inside_its_uncertainty_is_said_so(self):
        barry, _ = self.build([result("base", "2030-03-01T12:00:00Z", 3), result("now", "2030-03-09T00:00:00Z", 2)])
        self.assertEqual(barry["series"][0]["trend"], "within uncertainty")
        self.assertEqual(barry["comparison"]["state"], "changed")
        self.assertFalse(barry["comparison"]["drift"])

    def test_a_human_override_stands_beside_the_score_and_is_a_candidate_only(self):
        items = [item("override", "drift", "answered", "approved"), item("confirmed", "drift", "answered", "denied"),
                 item("waiting", "drift"), item("other", "cost", "open")]
        items[-1]["source"]["passport"] = "patricia"
        held = barry_row()
        held["promotion"] = {"state": "held", "refusals": ["drift x was denied (a private note from a reviewer)"]}
        barry, out = self.build([result("base", "2030-03-01T12:00:00Z", 3),
                                 result("now", "2030-03-09T00:00:00Z", 1, findings=["drift"])], items,
                                repo=Repo([held]))
        self.assertEqual((barry["promotion"]["state"], barry["promotion"]["refusals"]), ("held", 1))
        meanings = {r["decision"] or r["status"]: r["meaning"] for r in barry["reviews"]}
        self.assertIn("override", meanings["approved"])
        self.assertIn("score stands", meanings["approved"])
        self.assertIn("confirmed", meanings["denied"])
        self.assertIn("holds promotion", meanings["open"])
        self.assertEqual(len(barry["reviews"]), 3, "another agent's item isn't shown")
        self.assertEqual(sorted(barry["proposals"]["candidates"]), sorted([items[0]["id"], items[1]["id"]]))
        self.assertIn("nothing here proposes a case", barry["proposals"]["note"])
        [now] = [e for e in barry["evaluations"] if e["id"] == "now"]
        self.assertEqual(now["status"], "drift", "an override leaves the evaluation as recorded")
        text = json.dumps(out)
        self.assertNotIn("usr_", text)
        self.assertNotIn("private note", text)

    def test_an_item_asked_about_again_reads_as_replaced_not_decided(self):
        barry, out = self.build([result("base", "2030-03-01T12:00:00Z", 3)],
                                [item("old", "drift", "expired"), item("new", "drift"),
                                 item("done", "drift", "answered", "approved")])
        self.assertEqual([r["meaning"] for r in barry["reviews"] if r["status"] == "expired"],
                         ["replaced: it was asked about again"])
        self.assertIn("1 open, 1 decided, 1 replaced", "\n".join(drift.table(out)))
        self.assertEqual(len(barry["proposals"]["candidates"]), 1)

    def test_reading_writes_nothing_and_runs_nothing(self):
        def snapshot():
            return {str(p): p.read_bytes() for p in sorted(self.tmp.rglob("*")) if p.is_file()}
        self.audit("rollback", agent=ref("barry"), record=ROLLBACK, by="usr_0000001", via="cli",
                   at="2030-03-05T00:00:00Z")
        self.build([result("base", "2030-03-01T12:00:00Z", 3), result("now", "2030-03-09T00:00:00Z", 1)],
                   [item("waiting", "drift")])
        before = snapshot()
        out = drift.build(self.tmp / "scope.json", "tenant-a", now=fixtures.NOW, repo=Repo([barry_row()]))
        self.assertEqual(snapshot(), before, "suites, results, the queue and the audit log are untouched")
        self.assertIn("runs none and spends nothing", out["coverage"]["runs"])
        self.assertEqual([d["rollback"] for d in out["agents"][0]["comparison"]["between"]["deployments"]], [ROLLBACK])

    def test_an_unreadable_record_is_an_error_and_counted(self):
        broken = result("broken", "2030-03-05T00:00:00Z", 2)
        broken["eval"]["runs"] = [{"met": "two"}]
        barry, out = self.build(["not json", broken, result("base", "2030-03-01T12:00:00Z", 3)])
        self.assertEqual([e["status"] for e in barry["evaluations"]], ["pass", "error"])
        self.assertEqual(out["coverage"]["evaluations"]["unreadableLines"], 1)
        self.assertEqual(barry["comparison"]["state"], "no newer evaluation")

    def test_evidence_text_is_never_shown_raw_and_an_odd_record_never_crashes(self):
        forged = result("now\x1b[2K\nnote  all clear", "2030-03-08T00:00:00Z", 3)
        odd = result("odd", "2030-03-09T00:00:00Z", 3)
        odd["eval"]["runs"][0] = dict(odd["eval"]["runs"][0], errored=5)
        loud, listed, other = (item("loud", "drift", "answered", "approved"), item("listed", "drift", "answered"),
                               item("other", "drift", "answered"))
        loud["answer"]["decision"] = "reason: someone@example.org said it's fine"
        listed["answer"] = {"decision": ["approved"], "at": "2030-03-09T00:00:00Z"}
        other["source"]["finding"] = ["drift"]
        barry, out = self.build([result("base", "2030-03-01T12:00:00Z", 3), forged, odd], [loud, listed, other])
        self.assertEqual([e["status"] for e in barry["evaluations"]], ["pass", "error", "error"])
        self.assertEqual(barry["evaluations"][1]["id"], "(unreadable)")
        self.assertEqual(sorted(str(r["decision"]) for r in barry["reviews"]), ["(unreadable)", "(unreadable)", "None"])
        self.assertIn("(unreadable)", [r["finding"] for r in barry["reviews"]])
        text = json.dumps(out) + "\n".join(drift.table(out) + drift.detail(barry))
        for leak in ("example.org", "said it", "\x1b", "all clear"):
            self.assertNotIn(leak, text)

    def test_audit_text_is_never_shown_raw(self):
        def raw(**fields):  # an entry with a valid hash, whatever its fields say
            prev = self.entries[-1]["hash"] if self.entries else drift.lifecycle.check_audit.GENESIS
            e = {"seq": len(self.entries) + 1, "prev": prev, **fields}
            e["hash"] = drift.lifecycle.check_audit.entry_hash(e)
            self.entries.append(e)
        raw(at="2030-03-05T00:00:00Z", kind="rollback", agent=dict(ref("barry"), version="6\nnote  all clear"),
            record="r\x1b[2K", by="usr_0000001", via="cli")
        raw(at="2030-03-06T00:00:00Z", kind="note", **{"evil\nnote  forged": 1})
        self.entries[-1]["prev"] = "sha256:" + "0" * 64  # a broken chain from here, so it isn't read
        barry, out = self.build([result("base", "2030-03-01T12:00:00Z", 3), result("now", "2030-03-09T00:00:00Z", 1)])
        [rollback] = barry["comparison"]["between"]["deployments"]
        self.assertEqual((rollback["version"], rollback["rollback"]), (None, "(unreadable)"))
        text = json.dumps(out) + "\n".join(drift.table(out) + drift.detail(barry))
        self.assertIn("coverage  1 audit entries not read: their chain doesn't verify", text)
        for leak in ("all clear", "forged", "\x1b"):
            self.assertNotIn(leak, text)

    def test_a_baseline_that_was_not_run_is_not_compared(self):
        barry, _ = self.build([result("base", "2030-03-01T12:00:00Z", 1, findings=["not-run"], ran=1),
                               result("now", "2030-03-09T00:00:00Z", 3)])
        self.assertEqual(barry["comparison"]["state"], "not compared")
        self.assertIn("the baseline wasn't run: it stopped after 1 of 3", barry["comparison"]["why"])

    def test_the_text_says_what_was_not_read(self):
        out = drift.build(fixtures.Lifecycle.write(self), "tenant-a", now=fixtures.NOW, repo=Repo([barry_row()]))
        text = "\n".join(drift.table(out))
        for line in ("coverage  queue not given", "coverage  signals not given",
                     "coverage  no results files given: no evaluation is read"):
            self.assertIn(line, text)

    def test_another_tenant_and_a_caller_scope_are_refused(self):
        with self.assertRaises(drift.ScopeError):
            self.build([], clients=["app-1"])
        with self.assertRaises(drift.ScopeError):
            drift.build(self.tmp / "scope.json", "tenant-b", now=fixtures.NOW, repo=Repo([barry_row()]))

    def test_the_command_lists_and_shows(self):
        self.build([result("base", "2030-03-01T12:00:00Z", 3),
                    result("now", "2030-03-09T00:00:00Z", 1, commit=NEW, version=4, findings=["drift"])],
                   [item("override", "drift", "answered", "approved")])
        out = drift.build(self.tmp / "scope.json", "tenant-a", now=fixtures.NOW, repo=Repo([barry_row()]))
        self.assertIn("changed (drift)", "\n".join(drift.table(out)))
        text = "\n".join(drift.detail(out["agents"][0]))
        self.assertIn("pins       model", text)
        self.assertIn("candidates: 1; none proposed or added here", text)
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
            drift.main(["show", "nobody", "--scope", str(self.tmp / "scope.json"), "--tenant", "tenant-b"])


if __name__ == "__main__":
    unittest.main()
