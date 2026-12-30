"""Offline checks of the draft privacy contract (docs/ai-spend/privacy.md, #351): the ten things
it says must be proven before it is used, with made-up people. Stripping incoming telemetry and
deleting old telemetry files run the real code. The access rules have no code yet, so those
tests check ai_spend_access.py, a written-out copy of the rules. They protect nothing.

Standard library only. Run from the repo root:
  python3 -B -m unittest discover -s hives/observability-hive/tests
"""
import copy
import importlib.util
import json
import random
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


access = load("ai_spend_access", HERE / "ai_spend_access.py")
signals = load("ai_spend_privacy_signals", HERE.parent / "scripts" / "signals.py")
spend = load("ai_spend_privacy_accounting", ROOT / "hives/knowledge-hive/tests/ai_spend.py")
export, check_signals = signals.export, signals.check_signals
WORLD = json.loads((HERE / "fixtures" / "ai-spend" / "privacy.json").read_text(encoding="utf-8"))
NOW = datetime(2030, 4, 2, 9, 0, tzinfo=timezone.utc)
LOG = {"who", "role", "scope", "decision", "policy", "at"}


def ask(case, world=WORLD):
    return access.decide(world, case["who"], case["ask"])


class Access(unittest.TestCase):
    maxDiff = None

    def test_what_is_out_of_scope_is_refused_whole_in_the_same_words(self):
        for case in WORLD["refused"]:
            with self.subTest(case["name"]):
                got = ask(case)
                self.assertEqual({k: v for k, v in got.items() if k != "log"}, {"allowed": False, "message": access.REFUSED})
                self.assertEqual((set(got["log"]), got["log"]["decision"], got["log"]["who"]), (LOG, "refused", case["who"]))

    def test_someone_elses_job_and_no_job_look_exactly_alike(self):
        both = [access.decide(WORLD, "usr_lead_a", {"view": "job", "job": j}) for j in ("job_b1", "job_nowhere")]
        self.assertEqual(both[0], both[1])

    def test_what_is_in_scope_is_shown_less_what_the_role_cant_see(self):
        for case in WORLD["allowed"]:
            with self.subTest(case["name"]):
                got = ask(case)
                self.assertTrue(got["allowed"])
                self.assertEqual(got["rows"], case["rows"])
                self.assertEqual(got["folded"], case.get("folded", []))
                self.assertEqual(got["partial"], case.get("partial", True), "lines with no customer aren't shown")
                self.assertEqual(got["log"] is not None, case.get("logged", False))
                if "removed" in case:
                    self.assertEqual(got["removed"], case["removed"])
                if got["log"]:
                    self.assertEqual(set(got["log"]), LOG, "the log never repeats what was shown")

    def test_the_whole_houses_auditor_can_list_every_job_and_is_told_it_is_complete(self):
        got = access.decide(WORLD, "usr_chief_auditor", {"view": "jobs", "areas": ["house"]})
        self.assertEqual(({r["id"] for r in got["rows"]}, got["partial"]), ({j["id"] for j in WORLD["jobs"]}, False))

    def test_no_small_group_can_be_worked_out_by_subtraction(self):
        """Nested made-up areas, asked about one at a time by finance for the whole House. For each
        figure given, take away every figure given for the areas inside it: if an area is hidden or
        any cost is left, enough people must be in the hidden areas. People who are in none of the
        smallest areas don't count, because any cost of theirs is on a wider level itself.
        Otherwise whoever is left must be nobody, or enough people. Each person is in one area only."""
        rng, least = random.Random(351), WORLD["policy"]["smallestGroup"]
        some_left = some_deep = some_direct = 0
        for _ in range(1500):
            areas, people, placed = {"house": {"in": None}}, {}, {}

            def grow(area, depth):
                inside = [f"{area}-{i}" for i in range(rng.randint(2, 4))] if depth < 3 and rng.random() < 0.8 else []
                for child in inside:
                    areas[child] = {"in": area}
                    grow(child, depth + 1)
                people[area] = sum(people[c] for c in inside) + (
                    rng.choice([0, 0, 0, rng.randint(1, 9)]) if inside else rng.randint(1, 14))
                placed[area] = sum(placed[c] for c in inside) if inside else people[area]
                areas[area]["people"] = people[area] if rng.random() < 0.9 else None

            grow("house", 0)
            world = {**WORLD, "areas": areas, "grants": [{"who": "usr_f", "role": "finance", "scope": "house"}]}
            wider = {v["in"] for v in areas.values()}
            world["jobs"] = [{**WORLD["jobs"][0], "id": f"job_{a}", "team": a, "usd": rng.randint(1, 99)}
                             for a in areas if a not in wider or rng.random() < 0.3]
            given = {}
            for area in areas:
                got = access.decide(world, "usr_f", {"view": "totals", "areas": [area]})
                given.update({r["area"]: r["usd"] for r in got["rows"]})

            def nearest(area):
                """The figures given closest below area, passing over areas with none."""
                below = [a for a, v in areas.items() if v["in"] == area]
                return [x for a in below for x in ([a] if a in given else nearest(a))]

            for area in given:
                left = people[area] - sum(people[a] for a in nearest(area))
                cost = given[area] - sum(given[a] for a in nearest(area))
                self.assertGreaterEqual(placed[area], least, (area, areas))
                self.assertTrue(area == "house" or areas[area]["in"] in given, "every level above has its figure")
                hidden = [a for a, v in areas.items() if v["in"] == area and a not in given]
                if nearest(area) and (hidden or cost):
                    self.assertGreaterEqual(sum(placed[a] for a in hidden), least, (area, areas, given))
                    some_direct += any(j["team"] == area for j in world["jobs"])
                else:
                    self.assertTrue(left == 0 or left >= least, (area, areas, given))
                some_left += 0 < left < people[area]
                some_deep += area.count("-") >= 2
        self.assertGreater(min(some_left, some_deep, some_direct), 100, "the made-up areas are too easy")

    def test_people_in_no_team_dont_cover_a_small_one(self):
        """The contract's own example, with more people in the unit who are in no team."""
        for extra in (0, 1, 4, 5, 40):
            areas = copy.deepcopy(WORLD["areas"])
            for area in ("house", "tenant-1", "unit-1"):
                areas[area]["people"] += extra
            for view, unit in (("totals", 100), ("forecasts", 90), ("invoices", 96)):
                ask_for = {"view": view, "areas": ["unit-1", "team-a", "team-b"]}
                got = access.decide({**WORLD, "areas": areas}, "usr_finance", ask_for)
                self.assertEqual((got["rows"], got["folded"]), ([{"area": "unit-1", "usd": unit}], ["team-a", "team-b"]))

    def test_a_level_is_as_small_as_the_teams_inside_it(self):
        """Seven people, two of them in the only team: the level's cost would be that team's."""
        areas = {"house": {"in": None, "people": 27}, "u": {"in": "house", "people": 7}, "t": {"in": "u", "people": 2},
                 "v": {"in": "house", "people": 8}, "w": {"in": "house", "people": 12}}
        jobs = [{**WORLD["jobs"][0], "id": t, "team": t, "usd": usd} for t, usd in (("t", 11), ("v", 20), ("w", 30))]
        world = {**WORLD, "areas": areas, "jobs": jobs, "grants": [{"who": "usr_f", "role": "finance", "scope": "house"}]}
        got = access.decide(world, "usr_f", {"view": "totals", "areas": ["house", "u", "t", "v", "w"]})
        self.assertEqual((got["rows"], got["folded"]), ([{"area": "house", "usd": 61}, {"area": "w", "usd": 30}], ["u", "t", "v"]))
        areas = {"house": {"in": None, "people": 7}, "t": {"in": "house", "people": 2}}
        got = access.decide({**world, "areas": areas, "jobs": jobs[:1]}, "usr_f", {"view": "totals", "areas": ["house", "t"]})
        self.assertEqual((got["rows"], got["folded"]), ([], ["house", "t"]), "nor does the widest level get a figure")

    def test_a_hidden_level_isnt_given_away_by_the_areas_inside_it(self):
        areas = {"house": {"in": None, "people": 50}, "s": {"in": "house", "people": 3}, "m": {"in": "house", "people": 10},
                 "l": {"in": "house", "people": 37}, "m1": {"in": "m", "people": 5}, "m2": {"in": "m", "people": 5}}
        jobs = [{**WORLD["jobs"][0], "id": t, "team": t, "usd": usd} for t, usd in
                (("s", 11), ("m1", 20), ("m2", 30), ("l", 100))]
        world = {**WORLD, "areas": areas, "jobs": jobs, "grants": [{"who": "usr_f", "role": "finance", "scope": "house"}]}
        got = access.decide(world, "usr_f", {"view": "totals", "areas": ["house", "l", "m1", "m2"]})
        self.assertEqual(got["rows"], [{"area": "house", "usd": 161}, {"area": "l", "usd": 100}])

    def test_cost_recorded_on_a_wider_level_isnt_given_away_by_the_areas_inside_it(self):
        """One job names the unit and no team. Showing both teams would leave its cost over."""
        areas = {"u": {"in": None, "people": 20}, "t1": {"in": "u", "people": 9}, "t2": {"in": "u", "people": 11}}
        lines = [("u", 15, "2030-03-02"), ("t1", 40, "2030-03-20"), ("t2", 30, "2030-03-20")]
        jobs = [{**WORLD["jobs"][0], "id": t, "team": t, "usd": usd, "on": on} for t, usd, on in lines]
        grants = [{"who": "usr_f", "role": "finance", "scope": "u"}]
        world = {**WORLD, "house": "u", "areas": areas, "jobs": jobs, "grants": grants}
        want = {"view": "totals", "areas": ["u", "t1", "t2"]}
        got = access.decide(world, "usr_f", want)
        self.assertEqual((got["rows"], got["folded"]), ([{"area": "u", "usd": 85}, {"area": "t2", "usd": 30}], ["t1"]))
        # The same areas are hidden in an export whose dates leave that job out.
        dates = {"view": "export", "purpose": "review", "from": "2030-03-10", "to": "2030-03-31"}
        self.assertEqual(access.decide(world, "usr_f", {**want, **dates})["folded"], ["t1"])
        got = access.decide({**world, "jobs": jobs[1:]}, "usr_f", want)
        self.assertEqual((len(got["rows"]), got["folded"]), (3, []), "with no such job, nothing needs hiding")
        # People in no team don't cover that cost, however many they are: it may be one person's.
        for people in (24, 25, 60):
            wide = {**world, "areas": {**areas, "u": {"in": None, "people": people}}}
            self.assertEqual(access.decide(wide, "usr_f", want)["folded"], ["t1"], people)
        got = access.decide({**wide, "jobs": jobs[1:]}, "usr_f", want)
        self.assertEqual(got["folded"], [], "with no such job, enough people in no team need no cover")

    def test_a_requester_is_told_when_their_own_job_is_left_out(self):
        for left_out, jobs in ((True, ("job_a1", "job_away")), (True, ("job_a1", "job_stray")), (False, ("job_a1", "job_a2"))):
            world = {**WORLD, "jobs": [j for j in WORLD["jobs"] if j["id"] in jobs]}
            for view in ("totals", "jobs"):
                got = access.decide(world, "usr_asker", {"view": view})
                self.assertEqual((len(got["rows"]), got["partial"]), (1, left_out), (view, jobs))

    def test_when_the_check_cant_run_everything_is_refused(self):
        cases = [*WORLD["allowed"], *WORLD["refused"]]
        for name, broken in (("no policy", {"policy": None}), ("no roles", {"policy": {"version": "x"}}),
                             ("no areas", {"areas": None}), ("no grants", {"grants": None}), ("no jobs", {"jobs": None})):
            for case in cases:
                with self.subTest(broken=name, case=case["name"]):
                    got = ask(case, {**WORLD, **broken})
                    self.assertEqual((got["allowed"], got["message"]), (False, access.REFUSED))

        for world in (None, {}, [], "x", {**WORLD, "policy": "x"}, {**WORLD, "grants": "x"}):
            self.assertEqual(access.decide(world, "usr_auditor", cases[0]["ask"])["message"], access.REFUSED)

    def test_an_export_over_the_row_limit_is_refused_not_cut_short(self):
        case = WORLD["tooMany"]
        got = ask(case)
        self.assertEqual((got["allowed"], got["message"]), (False, access.TOO_MANY))
        self.assertNotIn("rows", got)
        wider = {**WORLD, "policy": {**WORLD["policy"], "exportRows": case["rows"]}}
        self.assertEqual(len(ask(case, wider)["rows"]), case["rows"])

    def test_asking_changes_nothing(self):
        before = copy.deepcopy(WORLD)
        for case in [*WORLD["allowed"], *WORLD["refused"]]:
            ask(case)
        self.assertEqual(WORLD, before)


class Content(unittest.TestCase):
    def test_content_needs_a_current_complete_exception(self):
        today, good, policy = WORLD["now"][:10], WORLD["exception"], WORLD["policy"]
        self.assertTrue(access.content(good, "product-1", "usr_auditor", "prompt", today, policy))
        for who, field, exception in (("usr_lead_a", "prompt", good), ("usr_auditor", "answer", good),
                                      ("usr_auditor", "prompt", None), ("usr_auditor", "prompt", {})):
            self.assertFalse(access.content(exception, "product-1", who, field, today, policy))
        for case in WORLD["badExceptions"]:
            with self.subTest(case["name"]):
                self.assertFalse(access.content({**good, **case["change"]}, "product-1", "usr_auditor", "prompt", today, policy))

    def test_no_text_cell_can_run_as_a_formula(self):
        for text in ("=1+1", "+1", "-1", "@SUM(A1)", " =1", "\t=1", "\r=1", "\n=1"):
            self.assertEqual(access.cell(text), "'" + text)
        for text in ("team-a", "2030-03-01", "a=b"):
            self.assertEqual(access.cell(text), text)


class RealTelemetry(unittest.TestCase):
    """The parts of the contract that code already does, and a late correction, which it doesn't."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir, self.policy = Path(tmp.name), export.load_policy()

    def span(self, attributes, run="run_1"):
        t = signals.Tracer("workflows-hive/engine", "test", signals.MemorySink(), "tenant-1")
        span = t.emit("io.werkrbee.step", trace=t.trace_id(run), span=t.span_id(run, "s1"), parent=t.span_id(run),
                      start=export.stamp(NOW - timedelta(seconds=2)), end=export.stamp(NOW),
                      correlation={"runId": run, "step": "s1"}, attributes={})
        return {**span, "attributes": attributes}

    def pipeline(self, now=NOW):
        sink = export.FileSink(self.dir, "tenant-1", self.policy, lambda: now)
        return export.Pipeline([sink], self.policy, "tenant-1", "workflows-hive/engine", lambda: now)

    def test_an_email_a_key_a_prompt_and_an_unknown_field_are_never_stored(self):
        keep, drop = WORLD["incoming"]["keep"], WORLD["incoming"]["drop"]
        span = {**self.span({**keep, **drop}), "capture": {"policy": "their-own-claim", "retentionDays": 400,
                                                           "fields": ["gen_ai.input.messages", "gen_ai.output.messages"]}}
        self.assertTrue(self.pipeline().ingest(span, "made-up-harness"))
        stored = "".join(p.read_text(encoding="utf-8") for p in self.dir.rglob("*") if p.is_file())
        for name, value in drop.items():
            self.assertNotIn(value, stored, name)
        got, _ = export.read(self.dir, "tenant-1")
        self.assertEqual([s["attributes"] for s in got], [keep])
        kept, names = check_signals.sanitize({**keep, **drop})
        self.assertEqual((kept, names), (keep, sorted(drop)), "names what it dropped, never the values")

    def test_old_copies_expire_and_the_record_stays_byte_for_byte(self):
        self.assertEqual(self.policy["file"]["retentionDays"], WORLD["policy"]["telemetryKeptDays"])
        self.pipeline(NOW).ingest(self.span({}), "made-up-harness")
        folder = self.dir / export.folder("tenant-1")
        copy_file = folder / f"signals-{NOW.date().isoformat()}.jsonl"
        self.assertTrue(copy_file.is_file())
        # Even in the folder being cleaned, the record isn't on the list of what may be deleted.
        records = {folder / name: (name + "\n").encode() * 3 for name in ("ledger.jsonl", "audit.jsonl", "forecasts.jsonl")}
        for path, data in records.items():
            path.write_bytes(data)
        last = NOW + timedelta(days=WORLD["policy"]["telemetryKeptDays"] - 1)
        self.pipeline(last).ingest(self.span({}, "run_2"), "made-up-harness")
        self.assertTrue(copy_file.is_file(), "kept through its last day")
        self.pipeline(last + timedelta(days=1)).ingest(self.span({}, "run_3"), "made-up-harness")
        self.assertFalse(copy_file.exists())
        self.assertEqual({p: p.read_bytes() for p in records}, records)

    def test_a_late_correction_keeps_both_figures_and_changes_the_total_once(self):
        lines = [{"id": "ln_1", "job": "j", "usd": 10}, {"id": "ln_2", "job": "j", "usd": 5}]
        late = {"id": "rec_1", "kind": "correction", "line": "ln_1", "corrects": "ln_1", "usd": 8, "why": "late receipt"}
        before = copy.deepcopy((lines, late))
        self.assertEqual(spend.account(lines)["known"], 15)
        self.assertEqual(spend.account(lines, [late])["known"], 13)
        self.assertEqual(spend.account(lines, [late, late])["known"], 13)
        self.assertEqual((lines, late), before)


class Proofs(unittest.TestCase):
    # The ten things the contract lists. Those with made-up cases mark them in the fixture; the
    # rest name the test that shows them.
    CASES = {1: 6, 2: 2, 3: 3, 4: 6, 9: 1, 10: 1}
    TESTS = {5: (RealTelemetry, "test_an_email_a_key_a_prompt_and_an_unknown_field_are_never_stored"),
             6: (RealTelemetry, "test_old_copies_expire_and_the_record_stays_byte_for_byte"),
             7: (RealTelemetry, "test_a_late_correction_keeps_both_figures_and_changes_the_total_once"),
             8: (Access, "test_when_the_check_cant_run_everything_is_refused")}

    def test_each_of_the_ten_has_its_cases_or_its_test(self):
        listed = (ROOT / "docs/ai-spend/privacy.md").read_text(encoding="utf-8")
        listed = listed.split("## What must be proven offline")[1].split("\n## ")[0]
        numbers = {int(line.split(".")[0]) for line in listed.splitlines() if line.split(".")[0].isdigit()}
        self.assertEqual(numbers, set(self.CASES) | set(self.TESTS))
        found = [c["proof"] for c in [*WORLD["refused"], *WORLD["allowed"], *WORLD["badExceptions"], WORLD["tooMany"]]
                 if "proof" in c]
        self.assertEqual(set(found), set(self.CASES))
        for number, least in self.CASES.items():
            self.assertGreaterEqual(found.count(number), least, number)
        for where, name in self.TESTS.values():
            self.assertTrue(callable(getattr(where, name)))

    def test_the_cases_follow_what_the_contract_decided(self):
        text = " ".join((ROOT / "docs/ai-spend/privacy.md").read_text(encoding="utf-8").split())
        p = WORLD["policy"]
        self.assertIn(access.REFUSED, text)
        self.assertIn(f"| Stored exports | {p['exportsKeptDays']} days |", text)
        self.assertIn(f"As short as it says; {p['contentDays']} days at most", text)
        self.assertIn("fewer than five people", text)
        self.assertEqual(p["smallestGroup"], 5)
        self.assertEqual(set(p["roles"]), {"requester", "lead", "finance", "auditor"})
        self.assertIsNone(p["roles"]["finance"]["jobs"])


if __name__ == "__main__":
    unittest.main()
