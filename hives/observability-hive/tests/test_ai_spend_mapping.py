"""Offline checks of the reporting map (docs/ai-spend/reporting-map.md, #382): made-up producers,
each with facts missing, mapped to the accounting contract, the real ledger's format and the
real telemetry pipeline. agents-hive's server tests put the direct and hosted ones through the
server's own parsers. Nothing here shows that a vendor's product reports anything.

Standard library only. Run from the repo root:
  python3 -B -m unittest discover -s hives/observability-hive/tests
"""
import importlib.util
import json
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


signals = load("ai_spend_mapping_signals", HERE.parent / "scripts" / "signals.py")
spend = load("ai_spend_mapping_accounting", ROOT / "hives/knowledge-hive/tests/ai_spend.py")
knowledge = load("ai_spend_mapping_knowledge", ROOT / "hives/knowledge-hive/scripts/check_knowledge.py")
export, check_signals = signals.export, signals.check_signals
CASES = json.loads((HERE / "fixtures" / "ai-spend" / "mapping.json").read_text(encoding="utf-8"))["producers"]
FACTS = ("servedModel", "requestId", "cacheRead", "cacheWrite", "reasoning")
NOW = datetime(2030, 3, 5, 10, 0, tzinfo=timezone.utc)
ATTRIBUTES = {"input": "gen_ai.usage.input_tokens", "output": "gen_ai.usage.output_tokens",
              "cacheRead": "gen_ai.usage.cache_read.input_tokens", "cacheWrite": "gen_ai.usage.cache_write.input_tokens"}


def account(case):
    """One made-up producer's report as the contract keeps it. What wasn't said is in missing."""
    body = case["body"]
    if case["kind"] == "credits":  # never turned into tokens or dollars
        return {"units": {"supplier-credits": body["credits"]},
                "missing": dict.fromkeys(("servedModel", "requestId", "tokens", "usd"), "not-exposed")}
    if case["kind"] == "harness":  # its new input leaves out cached text, and its model is the one asked for
        t = body["tokens"]
        return {"tokens": t["new"] + t["cacheRead"] + t["output"], "usd": body["estimatedUsd"],
                "tokenDetail": {"input": t["new"] + t["cacheRead"], "output": t["output"], "cacheRead": t["cacheRead"]},
                "missing": dict.fromkeys((f for f in FACTS if f != "cacheRead"), "not-exposed")}
    got = spend.tokens(case["contractApi"], body["usage"], case.get("documented", True))
    out = {"tokens": got["total"], "tokenDetail": got["detail"], "requestId": case["requestId"], "missing": got["missing"]}
    if body.get("model"):
        out["servedModel"] = body["model"]
    else:
        out["missing"] = {"servedModel": "not-exposed", **got["missing"]}
    return out


class Mapping(unittest.TestCase):
    maxDiff = None

    def problems(self, line):
        found = []
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ledger.jsonl"
            path.write_text(json.dumps(line) + "\n", encoding="utf-8")
            knowledge.check_ledger(path, found.append)
        return found

    def test_each_producer_maps_to_what_it_said_and_no_more(self):
        self.assertEqual({c["kind"] for c in CASES}, {"direct", "hosted", "harness", "credits"})
        for case in CASES:
            with self.subTest(case["name"]):
                self.assertEqual(account(case), case["expect"])
                self.assertTrue(case["expect"]["missing"], "every example leaves something out")

    def test_missing_is_never_a_zero_or_the_name_asked_for(self):
        for case in CASES:
            with self.subTest(case["name"]):
                got = account(case)
                given = {**got, **got.get("tokenDetail", {})}
                self.assertFalse(set(got["missing"]) & set(given))
                if case["kind"] != "credits":
                    self.assertEqual({f for f in FACTS if f in given} | set(got["missing"]), set(FACTS))
                self.assertNotEqual(got.get("servedModel"), case.get("asked", ""))

    def test_the_real_ledger_takes_each_line_except_one_with_only_credits(self):
        for case in CASES:
            with self.subTest(case["name"]):
                line = {"at": "2030-03-05T10:00:00Z", "basis": "estimated", **account(case)}
                if case["kind"] == "credits":  # a gap the reporting map states
                    self.assertTrue(any("needs usd, tokens or both" in p for p in self.problems(line)))
                else:
                    self.assertEqual(self.problems({**line, "model": case["asked"]}), [])

    def test_each_one_replays_through_the_real_pipeline_with_its_ids(self):
        policy = export.load_policy()
        with tempfile.TemporaryDirectory() as tmp:
            sink = export.FileSink(tmp, "tenant-a", policy, lambda: NOW)
            pipe = export.Pipeline([sink], policy, "tenant-a", "made-up/producer", lambda: NOW)
            sent = {}
            for n, case in enumerate(c for c in CASES if c["kind"] != "credits"):
                got, run = account(case), f"run_{n}"
                t = signals.Tracer("workflows-hive/engine", "test", signals.MemorySink(), "tenant-a")
                span = t.emit("io.werkrbee.turn", trace=t.trace_id(run), span=t.span_id(run, "turn"),
                              start=export.stamp(NOW - timedelta(seconds=1)), end=export.stamp(NOW),
                              correlation={"runId": run, "turn": 1}, attributes={})
                attributes = {"gen_ai.request.model": case["asked"],
                              **{ATTRIBUTES[k]: v for k, v in got["tokenDetail"].items() if k in ATTRIBUTES}}
                if "servedModel" in got:
                    attributes["gen_ai.response.model"] = got["servedModel"]
                self.assertTrue(pipe.ingest({**span, "attributes": attributes}, "made-up-" + case["kind"]))
                sent[run] = (span["trace"], attributes)
            back, report = export.read(tmp, "tenant-a")
        self.assertEqual({s["correlation"]["runId"]: (s["trace"], s["attributes"]) for s in back}, sent)
        self.assertEqual((report["read"], report["invalid"]), (3, 0))

    def test_telemetry_has_no_place_yet_for_reasoning_or_effort(self):
        # The contract says so. When the approved list gains them, change both.
        given = {"gen_ai.usage.reasoning.output_tokens": 200, "gen_ai.request.reasoning.level": "high"}
        self.assertEqual(check_signals.sanitize(given), ({}, sorted(given)))


if __name__ == "__main__":
    unittest.main()
