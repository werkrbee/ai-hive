"""Offline checks of the draft accounting and forecast contracts (docs/ai-spend/, #347) against
made-up cases. They show the contracts' rules and worked examples agree with each other and fit
today's ledger. They don't show that any product keeps these accounts: nothing does yet.

Standard library only. Run from the repo root:
  python3 -B -m unittest discover -s hives/knowledge-hive/tests
"""
import copy
import importlib.util
import json
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
DOCS = ROOT / "docs" / "ai-spend"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # a dataclass looks its module up here
    spec.loader.exec_module(module)
    return module


spend = load("ai_spend", HERE / "ai_spend.py")
knowledge = load("ai_spend_check_knowledge", HERE.parent / "scripts" / "check_knowledge.py")
outcomes = load("ai_spend_outcomes", HERE.parent / "scripts" / "outcomes.py")
ledger = load("ai_spend_ledger", ROOT / "hives/agents-hive/servers/a2a/hive_a2a/ledger.py")
CASES, FORECAST = spend.load("accounting.json"), spend.load("forecast.json")
OLD = spend.FIXTURES / "old-ledger.jsonl"


def flat(text):
    return " ".join(text.replace("*", "").split())


def example(title):
    """One worked example's paragraph from the accounting contract, as plain text."""
    text = (DOCS / "accounting.md").read_text(encoding="utf-8")
    _, found, rest = text.partition(f"**{title}**")
    return flat(rest.split("\n\n")[0]) if found else ""


class Case(unittest.TestCase):
    maxDiff = None

    def subset(self, expect, got):
        self.assertEqual(expect, {k: got[k] for k in expect})


class Tokens(Case):
    def test_each_way_of_reporting_counts_every_token_once(self):
        for case in CASES["tokens"]:
            with self.subTest(case["name"]):
                got = spend.tokens(case["api"], case["usage"], case.get("documented", True))
                own = got["providerTotal"]
                self.assertEqual({"disagrees": False, "atLeast": False, "unconfirmed": False, "providerTotal": own,
                                  **case["expect"]}, got)
                if got["detail"]:
                    self.assertEqual(got["total"], got["detail"]["input"] + got["detail"]["output"])

    def test_the_price_uses_each_kind_and_names_what_it_lacks(self):
        for case in CASES["tokens"]:
            with self.subTest(case["name"]):
                counted = spend.tokens(case["api"], case["usage"], case.get("documented", True))
                got = spend.rate_card(counted, CASES["prices"][case["price"]]["perMillion"])
                self.assertEqual(got, {"usd": case["usd"], "unpriced": case.get("unpriced", []),
                                       "unsure": case.get("unsure", [])})
                if "atFullPriceUsd" in case:
                    d, p = counted["detail"], CASES["prices"][case["price"]]["perMillion"]
                    self.assertEqual((d["input"] * p["new"] + d["output"] * p["output"]) / spend.MILLION,
                                     case["atFullPriceUsd"])

    def test_no_price_is_unknown_not_free(self):
        counted = spend.tokens(CASES["tokens"][0]["api"], CASES["tokens"][0]["usage"])
        self.assertIsNone(spend.rate_card(counted, None)["usd"])

    def test_every_documented_api_has_a_case(self):
        self.assertEqual(set(spend.APIS), {c["api"] for c in CASES["tokens"]} - {"someone-elses"})


class Jobs(Case):
    def test_what_each_job_cost_before_and_after_later_records(self):
        for case in CASES["jobs"]:
            with self.subTest(case["name"]):
                before = copy.deepcopy(case)
                lines, steps = case["lines"], case.get("steps", ())
                self.subset(case["expect"], spend.job(case["job"], lines, steps))
                if "records" in case:
                    self.subset(case["then"], spend.job(case["job"], lines, steps, case["records"]))
                    # The same record arriving twice changes nothing.
                    self.subset(case["then"], spend.job(case["job"], lines * 2, steps, case["records"] * 2))
                self.assertEqual(case, before, "the original lines and records are never changed")

    def test_what_would_be_counted_twice_is_refused(self):
        for case in CASES["refused"]:
            with self.subTest(case["name"]), self.assertRaisesRegex(spend.ContractError, case["error"]):
                spend.job("j", case["lines"], case.get("steps", ()), case.get("records", ()))

    def test_shares_and_what_is_left_over_add_up_to_the_original(self):
        for case in CASES["shares"]:
            with self.subTest(case["name"]):
                if "error" in case:
                    with self.assertRaisesRegex(spend.ContractError, case["error"]):
                        spend.share(case["total"], case.get("uses"), case.get("amounts"))
                    continue
                got, left = spend.share(case["total"], case.get("uses"), case.get("amounts"))
                self.assertEqual((got, left), (case["expect"], case["left"]))
                self.assertEqual(sum(got.values()) + left, case["total"])

    def test_what_names_no_business_unit_is_unattributed_not_dropped(self):
        a = CASES["attribution"]
        self.assertEqual(spend.by(a["lines"], "team"), a["byTeam"])
        self.assertEqual(spend.by(a["lines"], "businessUnit"), a["byBusinessUnit"])

    def test_the_owner_is_told_when_a_late_figure_passes_the_ceiling(self):
        c = CASES["ceiling"]
        self.assertFalse(spend.passed_ceiling(c["lines"], [], c["ceiling"]))
        self.assertFalse(spend.passed_ceiling(c["lines"], c["small"], c["ceiling"]))
        self.assertTrue(spend.passed_ceiling(c["lines"], c["large"], c["ceiling"]))


class TodaysLedger(Case):
    """The new facts about a call fit the real ledger, its checker and what adds it up."""

    def totals(self, path):
        report = outcomes.report([path], [])
        return ledger.read_totals(path), report["totals"], report["unattributed"], report["rows"]

    def problems(self, path):
        found = []
        knowledge.check_ledger(path, found.append)
        return found

    def test_old_lines_are_valid_and_add_up_the_same_once_they_carry_the_new_facts(self):
        self.assertEqual(self.problems(OLD), [])
        months = ledger.read_totals(OLD)
        self.assertAlmostEqual(months["2030-03"], 0.5771)
        self.assertEqual(months["2030-04"], 0)
        lines = [json.loads(x) for x in OLD.read_text(encoding="utf-8").splitlines()]
        added = 0
        for line in lines:
            if "tokenDetail" in line:
                added += 1
                line["tokenDetail"].update(cacheRead=100, reasoning=50)
                line.update(servedModel="model-a-2030", requestId="req_new", usage={"input_tokens": 1},
                            missing={"cacheWrite": "not-exposed"})
        self.assertEqual(added, 2)
        with tempfile.TemporaryDirectory() as tmp:
            new = Path(tmp) / "ledger.jsonl"
            new.write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
            self.assertEqual(self.problems(new), [])
            self.assertEqual(self.totals(new), self.totals(OLD))

    def test_an_old_line_says_not_collected_and_never_zero(self):
        lines = [json.loads(x) for x in OLD.read_text(encoding="utf-8").splitlines()]
        for line in lines:
            for name in ("servedModel", "requestId", *spend.PARTS):
                self.assertEqual(spend.fact(line, name), (None, "not-collected"))
        new = {"servedModel": "m", "tokenDetail": {"input": 5, "output": 1, "cacheRead": 0},
               "missing": {"reasoning": "not-exposed"}}
        self.assertEqual(spend.fact(new, "cacheRead"), (0, None))
        self.assertEqual(spend.fact(new, "reasoning"), (None, "not-exposed"))

    def test_the_worked_examples_are_lines_the_checker_accepts(self):
        lines = []
        for case in CASES["tokens"]:
            got = spend.tokens(case["api"], case["usage"], case.get("documented", True))
            if got["detail"] and case["usd"] is not None:
                lines.append({"at": "2030-03-05T10:00:00Z", "basis": "estimated", "usd": float(case["usd"]),
                              "tokens": got["total"], "tokenDetail": got["detail"],
                              **({"missing": got["missing"]} if got["missing"] else {})})
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ledger.jsonl"
            path.write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
            self.assertEqual(self.problems(path), [])
        self.assertGreater(len(lines), 5)


class Forecasts(Case):
    def test_known_parts_add_up_and_unknown_parts_are_named(self):
        self.subset(FORECAST["firstExpect"], spend.forecast(FORECAST["first"]))
        self.subset(FORECAST["secondExpect"], spend.forecast(FORECAST["second"]))
        whole = {"parts": FORECAST["first"]["parts"][:3]}
        self.assertEqual(spend.forecast(whole)["label"], "total")

    def test_the_model_part_follows_from_its_tokens(self):
        part, price = FORECAST["first"]["parts"][0], FORECAST["price"]
        for k, use in part["madeFrom"].items():
            self.assertEqual(use["input"] + use["output"], part["tokens"][k])
            self.assertEqual(spend.rate_card({"detail": use, "missing": {}}, price)["usd"], part["usd"][k])

    def test_a_forecast_never_changes_the_budget_or_stops_the_job(self):
        got = spend.forecast(FORECAST["second"])
        self.assertTrue(got["mayPassBudget"])
        self.assertEqual((got["budget"], got["stops"]), (FORECAST["second"]["budgetUsd"], False))

    def test_a_revision_keeps_the_first_forecast_and_says_why(self):
        first = copy.deepcopy(FORECAST["first"])
        both = spend.revise([FORECAST["first"]], FORECAST["second"])
        self.assertEqual((both[0], len(both)), (first, 2))
        with self.assertRaisesRegex(spend.ContractError, "what changed and why"):
            spend.revise(both, {**FORECAST["second"], "why": ""})
        with self.assertRaisesRegex(spend.ContractError, "ended"):
            spend.revise(both, FORECAST["second"], ended=True)

    def test_what_happened_is_compared_with_the_first_and_the_last_forecast(self):
        self.subset(FORECAST["againstSecond"], spend.compare(FORECAST["second"], FORECAST["actual"]))
        self.subset(FORECAST["againstFirst"], spend.compare(FORECAST["first"], FORECAST["actual"]))

    def test_a_price_change_is_not_a_planning_error(self):
        c = FORECAST["priceChange"]
        self.subset(c["expect"], spend.compare(c["forecast"], c["actual"]))

    def test_a_job_past_its_high_figure_tells_the_owner_and_keeps_running(self):
        c = FORECAST["pastHigh"]
        self.subset(c["expect"], spend.compare(FORECAST["first"], c["actual"]))

    def test_a_cancelled_failed_or_unfinished_account_doesnt_teach_the_next_forecast(self):
        for change in ({"outcome": "cancelled"}, {"outcome": "failed"}, {"pending": ["an invoice"]}):
            got = spend.compare(FORECAST["second"], {**FORECAST["actual"], **change})
            self.assertFalse(got["countsForNext"], change)
            self.assertEqual(got["provisional"], "pending" in change)

    def test_no_estimate_says_so_and_never_borrows_the_reservation(self):
        got = spend.forecast(FORECAST["none"])
        self.assertEqual((got["label"], got["usd"], got["reservation"]), ("no estimate", None, 5))
        with self.assertRaisesRegex(spend.ContractError, "must say why"):
            spend.forecast({**FORECAST["none"], "whyNone": ""})

    def test_a_range_out_of_order_is_refused(self):
        with self.assertRaisesRegex(spend.ContractError, "out of order"):
            spend.forecast({"parts": [{"name": "x", "usd": {"low": 2, "likely": 1, "high": 3}}]})

    def test_a_likelihood_needs_enough_finished_jobs(self):
        least, done = FORECAST["likelihood"]["least"], {"outcome": "completed"}
        self.assertIsNone(spend.likelihood([done] * (least - 1) + [{"outcome": "failed"}] * 5, least))
        self.assertEqual(spend.likelihood([done] * least, least), least)


class Documents(Case):
    def test_the_cases_give_the_figures_the_contracts_print(self):
        checked = 0
        for case in [*CASES["tokens"], *CASES["jobs"], *CASES["shares"], CASES["attribution"]]:
            if "doc" in case:
                text = example(case["doc"])
                for figure in case["shown"]:
                    self.assertIn(figure, text, case["doc"])
                    checked += 1
        self.assertGreater(checked, 15)
        text = flat((DOCS / "forecast.md").read_text(encoding="utf-8"))
        for key in ("firstShown", "secondShown", "actualShown"):
            for figure in FORECAST[key]:
                self.assertIn(figure, text)

    def test_every_worked_example_has_a_case(self):
        section = (DOCS / "accounting.md").read_text(encoding="utf-8").split("## Worked examples")[1].split("\n## ")[0]
        titles = {p.split("**")[1] for p in section.split("\n\n") if p.startswith("**")}
        cases = [*CASES["tokens"], *CASES["jobs"], *CASES["shares"], CASES["attribution"]]
        self.assertEqual(titles, {c["doc"] for c in cases if "doc" in c})


if __name__ == "__main__":
    unittest.main()
