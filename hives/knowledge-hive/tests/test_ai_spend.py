"""Offline checks of the draft accounting and forecast contracts (docs/ai-spend/, #347) against
made-up cases. They show the contracts' rules and worked examples agree with each other and fit
today's ledger. They don't show that any product keeps these accounts: nothing does yet.

Standard library only. Run from the repo root:
  python3 -B -m unittest discover -s hives/knowledge-hive/tests
"""
import copy
import importlib.util
import json
import re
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
                self.assertEqual({"disagrees": False, "leftOut": [], "unconfirmed": False, "providerTotal": own,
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

    def test_only_chat_completions_has_a_rule_for_another_publishers_counts(self):
        for api in set(spend.APIS) - {"openai-chat-completions"}:
            with self.assertRaises(spend.ContractError):
                spend.tokens(api, {}, documented=False)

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
        self.assertEqual(spend.by(a["lines"], "team"), (a["byTeam"], []))
        self.assertEqual(spend.by(a["lines"], "businessUnit"), (a["byBusinessUnit"], []))
        self.assertEqual(spend.by([*a["lines"], a["late"]], "team"), (a["byTeam"], [a["late"]["id"]]))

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
            self.assertEqual(spend.rate_card({"detail": use, "missing": {}, "leftOut": []}, price)["usd"], part["usd"][k])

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

    def test_when_only_use_can_be_estimated_only_use_is_shown(self):
        self.subset(FORECAST["useOnly"]["expect"], spend.forecast(FORECAST["useOnly"]["forecast"]))

    def test_a_part_whose_cost_is_still_to_come_is_named_and_keeps_its_use(self):
        actual = copy.deepcopy(FORECAST["actual"])
        del actual["parts"][0]["usd"]
        got = spend.compare(FORECAST["second"], actual)
        self.subset({"costNotRecorded": ["main model work"], "costUnknown": ["a person's review"], "compared": ["agent review", "retries"],
                     "spent": Decimal("0.17"), "provisional": True,
                     "countsForNext": False, "useOverLikely": FORECAST["againstSecond"]["useOverLikely"]}, got)

    def test_a_cost_nobody_forecast_is_named_and_not_compared(self):
        actual = copy.deepcopy(FORECAST["actual"])
        actual["parts"].append({"name": "document search tool", "usd": 4})
        self.subset({"costNotForecast": ["document search tool"], "spent": Decimal("0.62"), "notRecorded": []},
                    spend.compare(FORECAST["second"], actual))

    def test_use_that_only_one_side_has_is_named(self):
        for name, change, expect in (
                ("forecast in tokens, none recorded", {0: {"tokens": None}},
                 {"useNotRecorded": {"main model work": ["tokens"]}, "provisional": True, "countsForNext": False}),
                ("recorded in tokens, none forecast", {1: {"tokens": 900}},
                 {"useNotForecast": {"agent review": ["tokens"]}, "provisional": False, "countsForNext": True}),
                ("forecast in minutes, recorded in hours", {3: {"units": {"hours": 1}}},
                 {"useNotRecorded": {"a person's review": ["minutes"]}, "useNotForecast": {"a person's review": ["hours"]},
                  "provisional": True})):
            actual = copy.deepcopy(FORECAST["actual"])
            for i, new in change.items():
                part = {**actual["parts"][i], **new}
                actual["parts"][i] = {k: v for k, v in part.items() if v is not None}
            with self.subTest(name):
                self.subset(expect, spend.compare(FORECAST["second"], actual))

    def test_a_part_that_ran_with_no_cost_on_either_side_is_named(self):
        actual = copy.deepcopy(FORECAST["actual"])
        actual["parts"] += [{"name": "document search tool"}, {"name": "an extra tool"}]
        self.subset({"costUnknown": ["a person's review", "document search tool", "an extra tool"], "notRecorded": [],
                     "notForecast": ["an extra tool"]}, spend.compare(FORECAST["second"], actual))

    def test_the_owner_is_told_when_costs_nobody_forecast_pass_the_high_figure(self):
        for usd, told in ((Decimal("1.48"), False), (Decimal("1.49"), True), (40, True)):  # 0.62 and 2.10 at most
            actual = copy.deepcopy(FORECAST["actual"])
            actual["parts"].append({"name": "an extra tool", "usd": usd})
            self.subset({"tellOwner": told, "inside": True, "stops": False}, spend.compare(FORECAST["second"], actual))

    def test_the_owner_is_told_when_the_parts_that_ran_pass_their_own_high_figures(self):
        actual = {**FORECAST["actual"], "parts": [{"name": "agent review", "usd": Decimal("0.31")}]}
        self.subset({"tellOwner": True, "inside": False}, spend.compare(FORECAST["second"], actual))

    def test_nothing_to_compare_is_not_inside_the_range(self):
        got = spend.compare(FORECAST["second"], {**FORECAST["actual"], "parts": []})
        self.subset({"compared": [], "spent": None, "overLikely": None, "inside": None, "tellOwner": False,
                     "countsForNext": False}, got)

    def test_a_part_listed_twice_is_refused_not_dropped(self):
        f, actual = FORECAST["second"], FORECAST["actual"]
        for pair in ((f, {**actual, "parts": actual["parts"] + actual["parts"][:1]}),
                     ({**f, "parts": f["parts"] + f["parts"][:1]}, actual)):
            with self.assertRaisesRegex(spend.ContractError, "listed twice"):
                spend.compare(*pair)

    def test_a_range_out_of_order_is_refused(self):
        with self.assertRaisesRegex(spend.ContractError, "out of order"):
            spend.forecast({"parts": [{"name": "x", "usd": {"low": 2, "likely": 1, "high": 3}}]})

    def test_a_likelihood_needs_enough_finished_jobs(self):
        least, done = FORECAST["likelihood"]["least"], {"outcome": "completed"}
        self.assertIsNone(spend.likelihood([done] * (least - 1) + [{"outcome": "failed"}] * 5, least))
        self.assertEqual(spend.likelihood([done] * least, least), least)


PERSON = "a person's review"
NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def printed(text):
    """Every number in a piece of a document. "$0.0140" and "0.014" are the same number."""
    return {Decimal(n.replace(",", "").rstrip(".")) for n in NUMBER.findall(text)}


def held(value):
    """Every number anywhere in a case, whatever its sign."""
    if isinstance(value, dict):
        return set().union(*map(held, value.values()))
    if isinstance(value, list):
        return set().union(*map(held, value))
    return {abs(Decimal(value))} if isinstance(value, (int, Decimal)) and not isinstance(value, bool) else set()


def worked_out(case):
    """What a printed example adds that its case doesn't hold: each worked out from the case."""
    if case["doc"] == "Cached input and reasoning.":  # what counting the parts again would give
        d = case["expect"]["detail"]
        return {Decimal(sum(d.values()))}
    if case["doc"] == "A helper.":  # what the helper and its own helper come to
        return {spend.job(case["steps"][0]["recordedIn"], case["lines"])["known"]}
    if case["doc"] == "A subscription.":  # what nobody claimed, and what each request added
        return {Decimal(case["uses"]["all"] - sum(case["uses"]["by"].values())), Decimal(0)}
    if case["doc"] == "An invoice.":  # what adding the two would wrongly give
        return {case["expect"]["known"] + case["then"]["known"]}
    return set()


class Documents(Case):
    def test_every_figure_a_worked_example_prints_is_in_its_case(self):
        checked = 0
        for case in [*CASES["tokens"], *CASES["jobs"], *CASES["shares"], CASES["attribution"]]:
            if "doc" in case:
                with self.subTest(case["doc"]):
                    numbers = printed(example(case["doc"]))
                    prices = held(CASES["prices"][case["price"]]["perMillion"]) if "price" in case else set()
                    self.assertEqual(numbers - held(case) - prices - worked_out(case), set())
                    checked += len(numbers)
        self.assertGreater(checked, 40)

    def test_the_forecast_example_prints_the_made_up_forecast(self):
        text = (DOCS / "forecast.md").read_text(encoding="utf-8").split("## Worked example")[1].split("\n## ")[0]
        first, second, price = FORECAST["first"], FORECAST["second"], FORECAST["price"]
        rows = [[flat(c) for c in line.strip("|").split("|")] for line in text.splitlines() if line.startswith("|")][2:]
        want = [(p["name"], [f"${p['usd'][k]:.2f}" for k in spend.RANGE] if "usd" in p
                 else [f"{p['units'][k]} min" for k in spend.RANGE] if "units" in p else ["unknown"] * 3, p["restsOn"])
                for p in first["parts"]]
        want.append(("known parts, dollars", [f"${FORECAST['firstExpect']['usd'][k]:.2f}" for k in spend.RANGE],
                     "Search and the person's time not included"))
        self.assertEqual([(r[0].lower(), r[1:4], r[4]) for r in rows], want)
        made = [first["parts"][0]["madeFrom"][k] for k in spend.RANGE]
        low, likely, high = ((f"{m['input']:,}", f"{m['output']:,}") for m in made)
        actual = {p["name"]: p for p in FORECAST["actual"]["parts"]}
        last, before = FORECAST["againstSecond"], FORECAST["againstFirst"]
        usd = [f"${FORECAST['secondExpect']['usd'][k]:.2f}" for k in spend.RANGE]
        for sentence in (
                f"${price['new']} per million input tokens and ${price['output']} per million output.",
                f"Budget: ${first['budgetUsd']:.2f}, all of it reserved",
                f"low is {low[0]} input and {low[1]} output tokens, likely {likely[0]} and {likely[1]}, high {high[0]} and {high[1]}.",
                f'Revision {second["revision"]} says "{second["why"]}", with known parts of {usd[0]}, {usd[1]} and {usd[2]}.',
                f"now above the ${second['budgetUsd']:.2f} budget",
                f"cost ${last['spent']:.2f} at the rate card and took {actual[PERSON]['units']['minutes']} minutes",
                f"Against revision {second['revision']} it is inside the range and ${last['overLikely']:.2f} over the likely figure.",
                f"Against revision {first['revision']} it is ${before['overLikely']:.2f} over"):
            self.assertIn(sentence, flat(text))
        after = text[text.index("Budget: "):]
        counts = {Decimal(FORECAST[k]["revision"]) for k in ("first", "second")}
        self.assertEqual(printed(after) - held(FORECAST) - counts, set())
        self.assertGreater(len(printed(after)), 12)

    def test_every_worked_example_has_a_case(self):
        section = (DOCS / "accounting.md").read_text(encoding="utf-8").split("## Worked examples")[1].split("\n## ")[0]
        titles = {p.split("**")[1] for p in section.split("\n\n") if p.startswith("**")}
        cases = [*CASES["tokens"], *CASES["jobs"], *CASES["shares"], CASES["attribution"]]
        self.assertEqual(titles, {c["doc"] for c in cases if "doc" in c})


if __name__ == "__main__":
    unittest.main()
