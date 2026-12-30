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

    def test_no_small_group_can_be_worked_out_by_subtraction(self):
        rng, least = random.Random(351), WORLD["policy"]["smallestGroup"]
        hidden_some = 0
        for _ in range(3000):
            sizes = [rng.choice([None, *range(1, 25)]) for _ in range(rng.randint(1, 6))]
            outside = rng.choice([0, 0, rng.randint(1, 9)])
            areas = {"unit": {"in": None, "people": sum(n or 3 for n in sizes) + outside}}
            areas.update({f"t{i}": {"in": "unit", "people": n} for i, n in enumerate(sizes)})
            show = access.shown(areas, "unit", least)
            self.assertTrue(all(areas[a]["people"] >= least for a in show))
            # Whoever is left when every shown team is taken from the unit's own figure.
            left = areas["unit"]["people"] - sum(areas[a]["people"] for a in show)
            self.assertTrue(left == 0 or left >= least or not show, (areas, show))
            hidden_some += left > 0
        self.assertGreater(hidden_some, 500)

    def test_when_the_check_cant_run_everything_is_refused(self):
        cases = [*WORLD["allowed"], *WORLD["refused"]]
        for name, broken in (("no policy", {"policy": None}), ("no roles", {"policy": {"version": "x"}}),
                             ("no areas", {"areas": None}), ("no grants", {"grants": None}), ("no jobs", {"jobs": None})):
            for case in cases:
                with self.subTest(broken=name, case=case["name"]):
                    got = ask(case, {**WORLD, **broken})
                    self.assertEqual((got["allowed"], got["message"]), (False, access.REFUSED))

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
        self.assertTrue(access.content(good, "usr_auditor", "prompt", today, policy))
        for who, field, exception in (("usr_lead_a", "prompt", good), ("usr_auditor", "answer", good),
                                      ("usr_auditor", "prompt", None), ("usr_auditor", "prompt", {})):
            self.assertFalse(access.content(exception, who, field, today, policy))
        for case in WORLD["badExceptions"]:
            with self.subTest(case["name"]):
                self.assertFalse(access.content({**good, **case["change"]}, "usr_auditor", "prompt", today, policy))

    def test_no_text_cell_can_run_as_a_formula(self):
        for text in ("=1+1", "+1", "-1", "@SUM(A1)", " =1", "\t=1", "\r=1", "\n=1"):
            self.assertEqual(access.cell(text), "'" + text)
        for text in ("team-a", "2030-03-01", "a=b"):
            self.assertEqual(access.cell(text), text)


class RealTelemetry(unittest.TestCase):
    """The parts of the contract that code already does."""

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
