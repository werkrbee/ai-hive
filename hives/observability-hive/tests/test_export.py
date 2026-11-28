"""observability-hive's export pipeline (scripts/export.py) and the OTLP sink's bounds: the
policy, caps, duplicates, sampling, lateness, the local file and its reader, imported
evidence, health, and export that fails, overflows or is cut short. Synthetic signals and
collectors on localhost only; nothing leaves the machine."""
import builtins
import contextlib
import io
import http.server
import importlib.util
import json
import os
import shutil
import stat
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

HIVE = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("signals", HIVE / "scripts" / "signals.py")
signals = importlib.util.module_from_spec(spec)
spec.loader.exec_module(signals)
export, check_signals = signals.export, signals.check_signals

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)


def policy(**changes):
    p = export.load_policy()
    for path, value in changes.items():
        section, key = path.split("__")
        p[section][key] = value
    return p


def span(tracer=None, run="run_1", step="s1", ended=NOW, status="ok", attributes=None, tenant="tenant-a"):
    """A valid span of the contract, built by a Tracer as a producer would."""
    tracer = tracer or signals.Tracer("workflows-hive/engine", "test", signals.MemorySink(), tenant)
    start = ended - timedelta(seconds=2)
    return tracer.emit("io.werkrbee.step", trace=tracer.trace_id(run), span=tracer.span_id(run, step),
                       parent=tracer.span_id(run), start=export.stamp(start), end=export.stamp(ended),
                       correlation={"runId": run, "step": step}, attributes=attributes or {},
                       error="step.failed" if status == "error" else None)


def pipeline(p=None, sinks=None, clock=lambda: NOW):
    sink = signals.MemorySink()
    return export.Pipeline(sinks if sinks is not None else [sink], p or policy(), "tenant-a", "workflows-hive/engine",
                           clock), sink


class Collector:
    """An OTLP/HTTP endpoint on localhost: answers each POST with the next status (the last
    one repeats), after a delay, and keeps how many spans it accepted."""

    def __init__(self, statuses=(200,), delay=0.0):
        self.spans, self.posts, statuses = [], [], list(statuses)
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                time.sleep(delay)
                status = statuses.pop(0) if len(statuses) > 1 else statuses[0]
                outer.posts.append(status)
                if status == 200:
                    outer.spans += [s for r in body["resourceSpans"] for s in r["scopeSpans"][0]["spans"]]
                self.send_response(status)
                self.end_headers()

            def log_message(self, *a):
                pass
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1/traces"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class Policy(unittest.TestCase):
    def test_the_shipped_policy_loads_and_names_its_version(self):
        p = export.load_policy()
        self.assertEqual((p["policy"], p["version"]), ("observability-hive/default", 1))

    def test_a_bad_policy_is_refused_whole_and_turns_export_off(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        for change in ({"sampling": {"spans": 0, "keepErrors": True}}, {"sampling": {"spans": 1.5, "keepErrors": True}},
                       {"export": {**export.load_policy()["export"], "retries": "3"}}, {"version": "1"},
                       {"cost": {"usdPerGiB": -1}}, {"limits": {}}):
            bad = {**export.load_policy(), **change}
            (tmp / "p.json").write_text(json.dumps(bad))
            with self.assertRaises(export.PolicyError, msg=change):
                export.load_policy(tmp / "p.json")
            with self.assertLogs("observability-hive", "WARNING"):
                self.assertIsNone(signals.from_env("p/q", "1", {"OBSERVABILITY_DIR": str(tmp / "out"),
                                                                "OBSERVABILITY_POLICY": str(tmp / "p.json")}))
        self.assertFalse((tmp / "out").exists())


class Pipeline(unittest.TestCase):
    def test_kept_signals_stay_valid_and_say_when_they_arrived(self):
        p, sink = pipeline()
        p.put(span())
        kept, = sink.signals
        self.assertEqual(check_signals.check(kept), ([], []))
        self.assertEqual(kept["ingestedAt"], export.stamp(NOW))
        self.assertEqual(p.counts["accepted"], 1)

    def test_a_repeated_span_is_one_span(self):
        p, sink = pipeline()
        for _ in range(3):
            p.put(span())
        p.put(span(step="s2"))
        self.assertEqual((len(sink.signals), p.counts["duplicate"]), (2, 2))

    def test_sampling_keeps_whole_traces_and_every_error(self):
        p, sink = pipeline(policy(sampling__spans=0.25))
        for n in range(400):
            for step in ("s1", "s2"):
                p.put(span(run=f"run_{n}", step=step))
            p.put(span(run=f"run_{n}", step="bad", status="error"))
        kept = {}
        for s in sink.signals:
            kept.setdefault(s["trace"]["traceId"], []).append(s)
        self.assertTrue(40 < sum(len(v) == 3 for v in kept.values()) < 160)  # about a quarter, whole
        for group in kept.values():
            self.assertIn(len(group), (1, 3))  # an error alone, or the whole trace
            for s in group:
                if s["status"] == "error":
                    self.assertNotIn("sampling", s)
                else:
                    self.assertEqual(s["sampling"], {"rate": 0.25})
        self.assertEqual(sum(s["status"] == "error" for s in sink.signals), 400)
        self.assertEqual(p.counts["sampledOut"] + p.counts["accepted"], 1200)

    def test_metrics_events_and_evaluations_are_never_sampled(self):
        p, sink = pipeline(policy(sampling__spans=0.01))
        others = [s for s in check_signals.read_lines(HIVE / "examples" / "slice.jsonl")
                  if s[1]["kind"] != "span" and s[1]["tenant"] == "tenant-a"]
        self.assertTrue(others)
        for _, s in others:
            p.put(s)
        self.assertEqual(len(sink.signals), len(others))

    def test_attributes_past_the_limits_are_dropped_by_name(self):
        p, sink = pipeline(policy(limits__attributes=2, limits__valuesPerAttribute=3))
        p.put(span(attributes={"io.werkrbee.step.status": "completed", "gen_ai.agent.name": "barry",
                               "io.werkrbee.cost.usd": 0.5}))
        self.assertEqual(sorted(sink.signals[0]["attributes"]), ["gen_ai.agent.name", "io.werkrbee.cost.usd"])
        for n in range(6):
            p.put(span(step=f"m{n}", attributes={"gen_ai.agent.name": f"agent-{n}"}))
        names = [s["attributes"].get("gen_ai.agent.name") for s in sink.signals[1:]]
        self.assertEqual(names, ["agent-0", "agent-1", None, None, None, None])  # barry was the first value
        self.assertEqual(p.counts["capped"], 5)

    def test_a_refused_signal_takes_no_labels_place(self):
        p, sink = pipeline(policy(limits__valuesPerAttribute=1, limits__signalBytes=1024))
        p.put(span(attributes={"gen_ai.agent.name": "big", "gen_ai.tool.name": "x" * 250,
                               "gen_ai.request.model": "y" * 250, "gen_ai.response.model": "z" * 250}))
        self.assertEqual(p.counts["refused"], 1)
        p.put(span(step="s2", attributes={"gen_ai.agent.name": "barry"}))
        self.assertEqual(sink.signals[0]["attributes"], {"gen_ai.agent.name": "barry"})

    def test_a_late_signal_is_kept_and_counted(self):
        p, sink = pipeline()
        p.put(span(ended=NOW - timedelta(hours=3)))
        self.assertEqual((len(sink.signals), p.counts["late"]), (1, 1))

    def test_an_oversized_or_foreign_signal_is_refused(self):
        p, sink = pipeline(policy(limits__signalBytes=1024))
        p.put(span(attributes={f"gen_ai.{k}": "x" * 200 for k in ("agent.name", "tool.name", "request.model",
                                                                    "response.model", "provider.name")}))
        p.put(span(tenant="tenant-b"))
        self.assertEqual((sink.signals, p.counts["refused"]), ([], 2))

    def test_past_the_days_budget_nothing_is_passed_until_the_next_day(self):
        day = [NOW]
        p, sink = pipeline(policy(budget__bytesPerDay=4096), clock=lambda: day[0])
        for n in range(20):
            p.put(span(step=f"s{n}"))
        kept = len(sink.signals)
        self.assertTrue(0 < kept < 20)
        self.assertEqual(p.counts["overBudget"], 20 - kept)
        self.assertLessEqual(p.health()["volume"]["bytesToday"], 4096)
        day[0] = NOW + timedelta(days=1)
        p.put(span(step="tomorrow", ended=day[0]))
        self.assertEqual(len(sink.signals), kept + 1)

    def test_a_failing_sink_is_counted_and_the_others_still_get_it(self):
        class Broken:
            def put(self, s):
                raise OSError("disk full")

            def flush(self, timeout=None):
                raise OSError("disk full")
        good = signals.MemorySink()
        p, _ = pipeline(sinks=[Broken(), good])
        p.put(span())
        self.assertEqual((len(good.signals), p.counts["failed"]), (1, 1))
        self.assertFalse(p.flush(0.1))


class LocalFile(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.day = NOW

    def sink(self, p=None):
        return export.FileSink(self.dir, "tenant-a", p or policy(), clock=lambda: self.day)

    def test_lines_are_deterministic_private_and_read_back_merged(self):
        p, _ = pipeline(sinks=[self.sink()])
        p.put(span())
        p.put(span(step="s2"))
        restarted, _ = pipeline(sinks=[self.sink()])  # another process, after a crash, emits again
        restarted.put(span())
        path = self.dir / export.folder("tenant-a") / "signals-2026-11-28.jsonl"
        lines = path.read_text().splitlines()
        self.assertEqual(lines[0], export.encode(json.loads(lines[0])))
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
        merged, report = export.read(self.dir, "tenant-a")
        self.assertEqual((len(lines), len(merged)), (3, 2))
        self.assertEqual(report, {"files": 1, "read": 2, "invalid": 0, "duplicate": 1})

    def test_a_day_over_its_budget_drops_and_the_next_day_starts_again(self):
        sink = self.sink(policy(file__bytesPerDay=2048))
        p, _ = pipeline(sinks=[sink])
        for n in range(10):
            p.put(span(step=f"s{n}"))
        written = sink.counts["written"]
        self.assertTrue(0 < written < 10)
        self.assertEqual(sink.counts["overBudget"], 10 - written)
        self.day = NOW + timedelta(days=1)
        p.put(span(step="tomorrow"))
        self.assertEqual(sink.counts["written"], written + 1)

    def test_files_past_their_retention_are_removed_and_nothing_else(self):
        folder = self.dir / export.folder("tenant-a")
        folder.mkdir()
        for name in ("signals-2026-10-01.jsonl", "signals-2026-11-27.jsonl", "notes.txt", "signals-old.jsonl"):
            (folder / name).write_text("")
        sink = self.sink(policy(file__retentionDays=7))
        sink.put(span())
        self.assertEqual(sorted(p.name for p in folder.iterdir()),
                         ["notes.txt", "signals-2026-11-27.jsonl", "signals-2026-11-28.jsonl", "signals-old.jsonl"])
        self.assertEqual(sink.counts["removed"], 1)

    def test_an_unwritable_directory_is_counted_never_raised(self):
        blocker = self.dir / "file"
        blocker.write_text("")
        sink = export.FileSink(blocker, "tenant-a", policy())
        sink.put(span())
        self.assertEqual(sink.counts["failed"], 1)

    def test_a_tenant_can_name_only_its_own_folder(self):
        for tenant in ("a/b", "", "a\\b", None):
            with self.assertRaises(export.PolicyError, msg=tenant):
                export.FileSink(self.dir, tenant, policy())
        names = {t: export.folder(t) for t in ("Acme", "acme", "..", "c:evil", "d:evil")}
        self.assertEqual(len({n.lower() for n in names.values()}), 5)  # distinct, even ignoring case
        for name in names.values():
            self.assertRegex(name, r"^[a-z0-9_][a-z0-9_.-]*-[0-9a-f]{12}$")

    def test_tenants_that_differ_only_in_case_never_share_a_folder(self):
        for tenant in ("Acme", "acme"):
            t = signals.Tracer("workflows-hive/engine", "test", signals.MemorySink(), tenant)
            p = export.Pipeline([export.FileSink(self.dir, tenant, policy())], policy(), tenant, "workflows-hive/engine",
                                lambda: NOW)
            p.put(span(tracer=t, tenant=tenant))
            p.flush(1)
        for tenant in ("Acme", "acme"):
            merged, _ = export.read(self.dir, tenant)
            self.assertEqual([s["tenant"] for s in merged], [tenant])
            self.assertEqual(export.health_reports(self.dir, tenant)["workflows-hive/engine"]["tenant"], tenant)

    def test_a_health_report_of_another_tenant_is_refused_and_a_broken_one_skipped(self):
        p, _ = pipeline(sinks=[self.sink()])
        p.put(span())
        p.flush(1)
        health = self.dir / export.folder("tenant-a") / "health"
        (health / "broken.json").write_text("{not json")
        self.assertEqual(list(export.health_reports(self.dir, "tenant-a")), ["workflows-hive/engine"])
        (health / "other.json").write_text(json.dumps({"tenant": "tenant-b"}))
        with self.assertRaises(check_signals.CrossTenant):
            export.health_reports(self.dir, "tenant-a")

    def test_the_reader_skips_what_is_invalid_and_refuses_another_tenant(self):
        folder = self.dir / export.folder("tenant-a")
        folder.mkdir()
        good = export.encode({**span(), "ingestedAt": export.stamp(NOW)})
        (folder / "signals-2026-11-28.jsonl").write_text("\n".join([good, "not json", '{"kind": "span"}']) + "\n")
        signals_, report = export.read(self.dir, "tenant-a")
        self.assertEqual((len(signals_), report["invalid"]), (1, 2))
        (folder / "signals-2026-11-29.jsonl").write_text(export.encode(span(tenant="tenant-b")) + "\n")
        with self.assertRaises(check_signals.CrossTenant):
            export.read(self.dir, "tenant-a")

    def test_the_tree_puts_each_span_under_its_parent_and_marks_what_it_cant_see(self):
        t = signals.Tracer("workflows-hive/engine", "test", signals.MemorySink(), "tenant-a")
        root = t.emit("io.werkrbee.run", trace=t.trace_id("run_1"), span=t.span_id("run_1"),
                      start=export.stamp(NOW - timedelta(seconds=5)), end=export.stamp(NOW),
                      correlation={"runId": "run_1"}, attributes={"io.werkrbee.cost.usd": 0.0123})
        lines = export.tree([span(tracer=t), root, span(tracer=t, run="run_2")])
        self.assertEqual(lines[1].split("  ")[1:4], ["io.werkrbee.run", "5.000s", "$0.0123"])
        self.assertTrue(lines[2].startswith("    io.werkrbee.step  2.000s  cost unknown  ok"))
        self.assertIn("(parent not seen)", lines[-1])


class Imported(unittest.TestCase):
    def test_imported_evidence_is_sanitized_checked_and_reported_as_imported(self):
        p, sink = pipeline()
        outside = {**span(), "source": {"producer": "other-harness/runner", "version": "9"}}
        outside["attributes"] = {"gen_ai.agent.name": "helper", "gen_ai.input.messages": [{"text": "my password"}],
                                 "gen_ai.tool.name": "Bearer abc.def", "custom.user": "a@b.example"}
        self.assertTrue(p.ingest(outside, "vendor-json"))
        kept, = sink.signals
        self.assertEqual(kept["source"]["adapter"], "vendor-json")
        self.assertEqual(kept["attributes"], {"gen_ai.agent.name": "helper"})
        self.assertNotIn("password", json.dumps(sink.signals))
        p.put(span(step="own"))
        h = p.health(expected=["agents-hive/a2a"])
        self.assertEqual(h["sources"], {"other-harness/runner": {"signals": 1, "coverage": "imported"},
                                        "workflows-hive/engine": {"signals": 1, "coverage": "instrumented"},
                                        "agents-hive/a2a": {"signals": 0, "coverage": "unknown"}})

    def test_an_imported_capture_exception_is_its_own_claim_and_lets_nothing_through(self):
        p, sink = pipeline()
        outside = {**span(), "capture": {"policy": "self-asserted", "fields": ["gen_ai.input.messages"],
                                         "retentionDays": 1},
                   "attributes": {"gen_ai.input.messages": [{"role": "user", "content": "SSN 078-05-1120"}]}}
        self.assertEqual(check_signals.check(outside)[0], [])  # valid as written, so only ingest can stop it
        self.assertTrue(p.ingest(outside, "vendor-json"))
        kept, = sink.signals
        self.assertNotIn("capture", kept)
        self.assertEqual(kept["attributes"], {})
        self.assertNotIn("078-05", json.dumps(sink.signals))

    def test_what_cant_be_imported_is_refused_and_counted(self):
        p, sink = pipeline()
        for bad, adapter in ((span(tenant="tenant-b"), "x"), ({"kind": "span"}, "x"), (span(), "Not An Adapter"),
                             ("text", "x")):
            self.assertFalse(p.ingest(bad, adapter))
        self.assertEqual((sink.signals, p.counts["refused"]), ([], 4))

    def test_the_import_command_writes_a_tenants_folder(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        (tmp / "in.jsonl").write_text(export.encode(span()) + "\nnot json\n")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = export.main(["import", str(tmp / "in.jsonl"), str(tmp / "out"), "--tenant", "tenant-a",
                                "--adapter", "vendor-json"])
        self.assertEqual((code, out.getvalue()), (1, "imported 1, refused 1\n"))
        merged, _ = export.read(tmp / "out", "tenant-a")
        self.assertEqual(merged[0]["source"]["adapter"], "vendor-json")
        reports = export.health_reports(tmp / "out", "tenant-a")
        self.assertEqual(list(reports), ["observability-hive/import"])


class Health(unittest.TestCase):
    def test_health_names_no_endpoint_header_or_path_and_prices_only_what_it_can(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        c = Collector()
        self.addCleanup(c.close)
        tracer = signals.from_env("workflows-hive/engine", "test", {
            "OBSERVABILITY_DIR": str(tmp), "OBSERVABILITY_TENANT": "tenant-a",
            "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT": c.url, "OTEL_EXPORTER_OTLP_HEADERS": "authorization=Bearer s3cret"})
        span(tracer=tracer)
        self.assertTrue(tracer.sink.flush(5))
        written = export.health_reports(tmp, "tenant-a")["workflows-hive/engine"]
        text = json.dumps(written)
        for leak in ("s3cret", "127.0.0.1", str(tmp)):
            self.assertNotIn(leak, text)
        self.assertEqual(written["sinks"]["otlp"]["sent"], 1)
        self.assertEqual(written["sinks"]["file"]["written"], 1)
        self.assertEqual(written["cost"], {"telemetry": {"usd": None, "basis": "unknown"},
                                           "evaluation": {"usd": None, "basis": "unknown"}})
        self.assertEqual(written["policy"], {"name": "observability-hive/default", "version": 1})
        priced, _ = pipeline(policy(cost__usdPerGiB=2.5))
        priced.put(span())
        cost = priced.health()["cost"]["telemetry"]
        self.assertEqual(cost["basis"], "estimated")
        self.assertAlmostEqual(cost["usd"], priced.bytes / 1024 ** 3 * 2.5, places=6)


class Export(unittest.TestCase):
    def sink(self, url, **limits):
        return signals.OtlpSink(url, policy=policy(**{f"export__{k}": v for k, v in limits.items()}))

    def test_a_failed_send_is_retried_with_backoff_and_then_lands(self):
        c = Collector(statuses=(503, 429, 200))
        self.addCleanup(c.close)
        sink = self.sink(c.url, backoffSeconds=0.01)
        sink.put(span())
        self.assertTrue(sink.flush(5))
        self.assertEqual((sink.counts["sent"], sink.counts["retried"], c.posts), (1, 2, [503, 429, 200]))

    def test_only_spans_go_over_otlp_and_only_spans_count_as_sent(self):
        c = Collector()
        self.addCleanup(c.close)
        sink = self.sink(c.url)
        event = next(s for _, s in check_signals.read_lines(HIVE / "examples" / "slice.jsonl") if s["kind"] == "event")
        sink.put(span())
        sink.put(event)
        self.assertTrue(sink.flush(5))
        self.assertEqual((sink.counts["sent"], sink.counts["dropped"], len(c.spans)), (1, 1, 1))

    def test_a_refusal_isnt_retried_and_retries_are_bounded(self):
        bad = Collector(statuses=(400,))
        self.addCleanup(bad.close)
        sink = self.sink(bad.url, backoffSeconds=0.01)
        sink.put(span())
        self.assertTrue(sink.flush(5))
        self.assertEqual((sink.counts["failed"], sink.counts["retried"], bad.posts), (1, 0, [400]))
        down = Collector(statuses=(503,))
        self.addCleanup(down.close)
        sink = self.sink(down.url, backoffSeconds=0.01, retries=2)
        sink.put(span())
        self.assertTrue(sink.flush(5))
        self.assertEqual((sink.counts["failed"], len(down.posts)), (1, 3))

    def test_overload_drops_by_items_and_bytes_and_never_blocks(self):
        slow = Collector(delay=0.5)
        self.addCleanup(slow.close)
        sink = self.sink(slow.url, queueItems=50)
        started = time.monotonic()
        for n in range(2000):
            sink.put(span(step=f"s{n}"))
        self.assertLess(time.monotonic() - started, 5)
        self.assertGreater(sink.counts["dropped"], 1800)
        small = self.sink(slow.url, queueBytes=4096)
        for n in range(50):
            small.put(span(step=f"s{n}"))
        self.assertLessEqual(small.health()["queuedBytes"], 4096)
        self.assertGreater(small.counts["dropped"], 0)

    def test_a_flush_cut_short_says_so_and_the_rest_still_goes(self):
        slow = Collector(delay=0.4)
        self.addCleanup(slow.close)
        sink = self.sink(slow.url)
        sink.put(span())
        self.assertFalse(sink.flush(0.05))
        self.assertTrue(sink.flush(5))
        h = sink.health()
        self.assertEqual((h["sent"], h["queued"]), (1, 0))
        self.assertGreaterEqual(h["lag"]["maxSeconds"], 0.3)


class Off(unittest.TestCase):
    def test_disabled_builds_nothing_and_writes_nothing(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        self.assertIsNone(signals.from_env("p/q", "1", {}))
        self.assertIsNone(signals.from_env("p/q", "1", {"OBSERVABILITY_DIR": str(tmp / "out"), "OTEL_SDK_DISABLED": "true"}))
        self.assertFalse((tmp / "out").exists())

    def test_no_opentelemetry_package_is_needed(self):
        real = builtins.__import__

        def no_sdk(name, *a, **kw):
            if name.split(".")[0] == "opentelemetry":
                raise ImportError(name)
            return real(name, *a, **kw)
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        builtins.__import__ = no_sdk
        try:
            fresh = importlib.util.module_from_spec(importlib.util.spec_from_file_location("signals_fresh", spec.origin))
            fresh.__spec__.loader.exec_module(fresh)
            tracer = fresh.from_env("p/q", "1", {"OBSERVABILITY_DIR": str(tmp), "OBSERVABILITY_TENANT": "tenant-a"})
            span(tracer=tracer)
        finally:
            builtins.__import__ = real
        self.assertNotIn("opentelemetry", sys.modules)
        self.assertEqual(len(export.read(tmp, "tenant-a")[0]), 1)


if __name__ == "__main__":
    unittest.main()
