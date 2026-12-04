#!/usr/bin/env python3
"""Export signals within a budget, keep them in a local file, and read them back.

Standard library only. signals.py's from_env() builds a Pipeline when a destination is
configured; nothing here runs otherwise. A Pipeline sits between a producer's Tracer and
its sinks, and applies the export policy (schema/export-policy.json, or the product's own)
to every signal before any sink sees it:

  - caps: a signal over the size limit is refused; attributes past the count limit, and a
    label's values past the cardinality limit, are dropped, by name, never by value
  - duplicates: a signal already passed, by its identity (a span's trace and span IDs,
    anything else its content), is dropped, so a resumed run that emits again merges
  - lateness: a signal that ended long before it arrived is kept and counted late
  - a volume budget: past the day's bytes, by UTC day, a signal is dropped and counted, so
    what a backend can be sent, and so charge for, has a cap
  - sampling: spans only, by trace ID so a trace is kept whole; an error span is always
    kept; metrics, events and evaluations are never sampled
  - imported evidence: a signal translated from another harness's or backend's format
    names its adapter, is sanitized and checked like any other, loses any capture
    exception it claims, and its producer is reported as imported, not instrumented

It never raises: telemetry can't change what a run decides. On the producer's thread it
does only the policy and, for a FileSink, one local append; sending is off-thread. Every drop is
counted, and health() reports the counts, each sink's state, batch lag, the volume and its
cost (unknown unless the policy prices it).

FileSink writes one tenant's signals to <directory>/<folder>/signals-<UTC date>.jsonl, one
compact JSON object per line with sorted keys, under a daily byte budget and a retention in
days; its health goes beside them. read() reads them back for one tenant, merging
duplicates, and tree() prints each trace.

Usage:
  python3 scripts/export.py tree DIR --tenant T      # each trace as a tree of spans
  python3 scripts/export.py read DIR --tenant T      # the merged signals, one per line
  python3 scripts/export.py health DIR --tenant T    # each producer's last health report
  python3 scripts/export.py import FILE DIR --tenant T --adapter NAME
                                                     # another harness's signals, as imported
"""
import argparse
import atexit
import hashlib
import importlib.util
import json
import os
import re
import sys
import threading
import time
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("observability_check_signals", HERE / "check_signals.py")
check_signals = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_signals)

POLICY = HERE.parent / "schema" / "export-policy.json"
FILE = re.compile(r"signals-(\d{4}-\d{2}-\d{2})\.jsonl")
ADAPTER = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
GIB = 1024 ** 3


class PolicyError(ValueError):
    """An export policy that can't be applied as written."""


# ---- The policy --------------------------------------------------------------------------

LIMITS = {  # where each number lives, and the least it may be
    ("sampling", "spans"): (float, 0.0), ("limits", "signalBytes"): (int, 1024), ("limits", "attributes"): (int, 1),
    ("limits", "valuesPerAttribute"): (int, 1), ("limits", "lateSeconds"): (int, 1), ("limits", "dedupWindow"): (int, 1),
    ("export", "queueItems"): (int, 1), ("export", "queueBytes"): (int, 1024), ("export", "retries"): (int, 0),
    ("export", "backoffSeconds"): (float, 0.0), ("export", "timeoutSeconds"): (float, 0.1),
    ("export", "flushSeconds"): (float, 0.0), ("budget", "bytesPerDay"): (int, 1024), ("file", "retentionDays"): (int, 1), ("file", "bytesPerDay"): (int, 1024),
}


def load_policy(path=None):
    """The export policy at path (default: the hive's), checked: every limit present, a
    number, and in range. A policy is all or nothing; a bad one is refused, never patched."""
    try:
        policy = json.loads(Path(path or POLICY).read_text())
    except (OSError, ValueError) as e:
        raise PolicyError(f"the export policy can't be read: {type(e).__name__}") from None
    if not isinstance(policy.get("policy"), str) or not isinstance(policy.get("version"), int) or \
            isinstance(policy.get("version"), bool):
        raise PolicyError("an export policy names itself (policy) and its version (an integer)")
    for (section, key), (kind, least) in LIMITS.items():
        value = (policy.get(section) or {}).get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or (kind is int and not isinstance(value, int)):
            raise PolicyError(f"{section}.{key} must be a number")
        if value < least or (section, key) == ("sampling", "spans") and not 0 < value <= 1:
            raise PolicyError(f"{section}.{key} is out of range")
    if not isinstance(policy["sampling"].get("keepErrors"), bool):
        raise PolicyError("sampling.keepErrors must be true or false")
    price = (policy.get("cost") or {}).get("usdPerGiB")
    if price is not None and (isinstance(price, bool) or not isinstance(price, (int, float)) or price < 0):
        raise PolicyError("cost.usdPerGiB must be null or a price")
    return policy


# ---- Helpers -----------------------------------------------------------------------------

def utcnow():
    return datetime.now(timezone.utc)


def stamp(t):
    return t.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def encode(signal):
    """A signal as it's written: compact, keys sorted, so the same signal is the same line."""
    return json.dumps(signal, sort_keys=True, separators=(",", ":"))


def identity(signal):
    """What makes two signals the same: a span's tenant, trace and span IDs; anything else,
    its content, without when it was ingested or how it was sampled."""
    if signal.get("kind") == "span" and isinstance(signal.get("trace"), dict):
        return ("span", signal.get("tenant"), signal["trace"].get("traceId"), signal["trace"].get("spanId"))
    rest = {k: v for k, v in signal.items() if k not in ("ingestedAt", "sampling")}
    return ("signal", hashlib.sha256(encode(rest).encode("utf-8")).hexdigest())


def bucket(trace_id):
    """Where a trace falls in [0, 1), from its ID, so every producer samples it the same."""
    return int(trace_id[:8], 16) / 0x100000000


def folder(tenant):
    """A tenant's folder name: readable, but safe on any filesystem. It is lowercase with
    only letters, digits, _ . and -, and ends in a hash of the tenant as given, so tenants
    that differ only in case, or in a character a filesystem treats specially, never share
    a folder, and none can name a path outside the directory."""
    if not isinstance(tenant, str) or not re.fullmatch(r"[A-Za-z0-9_:.-]{1,128}", tenant):
        raise PolicyError("a tenant is an opaque ID: letters, digits, _ : . -")
    readable = re.sub(r"[^a-z0-9_.-]", "_", tenant.lower()).lstrip(".")[:64] or "_"
    return f"{readable}-{hashlib.sha256(tenant.encode('utf-8')).hexdigest()[:12]}"


# ---- The pipeline ------------------------------------------------------------------------

class Pipeline:
    """A Tracer's sink: applies the policy, then hands each kept signal to every sink. put()
    never raises; every signal not passed on is counted by why."""

    def __init__(self, sinks, policy, tenant, producer=None, clock=utcnow):
        self.sinks, self.policy, self.tenant, self.producer, self.clock = list(sinks), policy, tenant, producer, clock
        self.counts = {"accepted": 0, "refused": 0, "duplicate": 0, "sampledOut": 0, "late": 0, "capped": 0,
                       "overBudget": 0, "failed": 0}
        self.bytes, self.day, self.day_bytes = 0, None, 0
        self.seen = OrderedDict()
        self.values = {}
        self.sources = {}
        self.lock = threading.Lock()
        atexit.register(self.flush, policy["export"]["flushSeconds"])

    def put(self, signal):
        try:
            with self.lock:
                kept = self._admit(signal)
            if kept is None:
                return
            for sink in self.sinks:
                try:
                    sink.put(kept)
                except Exception:
                    self._failed()
        except Exception:  # best effort: nothing about export may stop the work it observes
            self._failed()

    def _failed(self):
        with self.lock:
            self.counts["failed"] += 1

    def ingest(self, signal, adapter):
        """A signal from another harness or backend, translated by adapter: sanitized, checked
        and then passed like any other, its producer reported as imported. False if refused.
        A capture exception it carries is its own claim, not this product's policy, so it is
        dropped and its content attributes with it."""
        try:
            if not ADAPTER.fullmatch(adapter or "") or not isinstance(signal, dict) or \
                    signal.get("tenant") != self.tenant or not isinstance(signal.get("source"), dict):
                self.counts["refused"] += 1
                return False
            signal = json.loads(json.dumps(signal))
            signal["source"]["adapter"] = adapter
            signal.pop("capture", None)
            signal["attributes"], _ = check_signals.sanitize(signal.get("attributes"), signal.get("kind"))
            if check_signals.check(signal)[0]:
                self.counts["refused"] += 1
                return False
            before = self.counts["accepted"]
            self.put(signal)
            return self.counts["accepted"] > before
        except Exception:
            self.counts["refused"] += 1
            return False

    def _admit(self, signal):
        """The signal as it will be sent, or None, counted."""
        limits, now = self.policy["limits"], self.clock()
        if signal.get("tenant") != self.tenant:
            self.counts["refused"] += 1
            return None
        key = identity(signal)
        if key in self.seen:
            self.seen.move_to_end(key)
            self.counts["duplicate"] += 1
            return None
        signal = dict(signal)
        if signal.get("kind") == "span":
            rate, keep_errors = self.policy["sampling"]["spans"], self.policy["sampling"]["keepErrors"]
            if not (keep_errors and signal.get("status") == "error"):
                if bucket(signal["trace"]["traceId"]) >= rate:
                    self.counts["sampledOut"] += 1
                    return None
                if rate < 1:
                    signal["sampling"] = {"rate": rate}
        attrs = dict(signal.get("attributes") or {})
        capped, new_values = False, []
        for name in sorted(attrs)[limits["attributes"]:]:
            del attrs[name]
            capped = True
        for name, value in list(attrs.items()):
            spec = check_signals.ATTRIBUTES.get(name, {})
            if spec.get("class") == "label" and isinstance(value, str):
                seen = self.values.get((signal.get("kind"), name), set())
                if value not in seen and len(seen) >= limits["valuesPerAttribute"]:
                    del attrs[name]
                    capped = True
                elif value not in seen:
                    new_values.append(((signal.get("kind"), name), value))
        if "attributes" in signal:
            signal["attributes"] = attrs
        signal["ingestedAt"] = stamp(now)
        size = len(encode(signal).encode("utf-8"))
        if size > limits["signalBytes"]:
            self.counts["refused"] += 1
            return None
        if now.date() != self.day:
            self.day, self.day_bytes = now.date(), 0
        if self.day_bytes + size > self.policy["budget"]["bytesPerDay"]:
            self.counts["overBudget"] += 1
            return None
        self.day_bytes += size
        ended = check_signals.parse_time(signal.get("endAt") or signal["observedAt"])
        if (now - ended).total_seconds() > limits["lateSeconds"]:
            self.counts["late"] += 1
        for where, value in new_values:  # only a signal passed on takes a value's place
            self.values.setdefault(where, set()).add(value)
        self.counts["capped"] += capped
        self.counts["accepted"] += 1
        self.bytes += size
        self.seen[key] = True
        if len(self.seen) > limits["dedupWindow"]:
            self.seen.popitem(last=False)
        source = signal["source"]
        entry = self.sources.setdefault(source["producer"], {"signals": 0, "coverage": "instrumented"})
        entry["signals"] += 1
        if source.get("adapter"):
            entry["coverage"] = "imported"
        return signal

    def flush(self, timeout=None):
        """Flush every sink, within timeout seconds in all; True if all of it went. Then each
        sink that keeps health writes this pipeline's."""
        timeout = self.policy["export"]["flushSeconds"] if timeout is None else timeout
        deadline = time.monotonic() + timeout
        done = True
        for sink in self.sinks:
            try:
                left = max(0.0, deadline - time.monotonic())
                done = sink.flush(left) and done
            except Exception:
                done = False
        report = None
        for sink in self.sinks:
            if hasattr(sink, "keep_health"):
                try:
                    report = report or self.health()
                    sink.keep_health(self.producer, report)
                except Exception:
                    pass
        return done

    def health(self, expected=()):
        """The pipeline's state: what it was told to keep, what it kept and dropped and why,
        each sink's own counts, and the volume and its cost. It names no endpoint, header or
        path. A producer it was expected to hear from and hasn't is unknown."""
        price = (self.policy.get("cost") or {}).get("usdPerGiB")
        sources = {p: dict(v) for p, v in self.sources.items()}
        for producer in expected:
            sources.setdefault(producer, {"signals": 0, "coverage": "unknown"})
        return {"at": stamp(self.clock()), "tenant": self.tenant, "producer": self.producer,
                "policy": {"name": self.policy["policy"], "version": self.policy["version"]},
                "sampling": {"spans": self.policy["sampling"]["spans"],
                             "keepErrors": self.policy["sampling"]["keepErrors"]},
                "counts": dict(self.counts),
                "sinks": {getattr(s, "name", type(s).__name__): s.health() if hasattr(s, "health") else {}
                          for s in self.sinks},
                "volume": {"signals": self.counts["accepted"], "bytes": self.bytes, "bytesToday": self.day_bytes,
                           "budgetPerDay": self.policy["budget"]["bytesPerDay"]},
                "cost": {"telemetry": {"usd": round(self.bytes / GIB * price, 6), "basis": "estimated"}
                         if price is not None else {"usd": None, "basis": "unknown"},
                         "evaluation": {"usd": None, "basis": "unknown"}},
                "sources": sources}


# ---- The local file ----------------------------------------------------------------------

class FileSink:
    """One tenant's signals in daily files, appended one line at a time, so two producers
    can share a directory. A day over its byte budget drops and counts; files older than the
    retention are removed. Nothing here names where the files are."""

    name = "file"

    def __init__(self, directory, tenant, policy, clock=utcnow):
        self.root = Path(directory) / folder(tenant)
        self.retention, self.budget = policy["file"]["retentionDays"], policy["file"]["bytesPerDay"]
        self.clock = clock
        self.counts = {"written": 0, "overBudget": 0, "failed": 0, "removed": 0}
        self.day = None
        self.lock = threading.Lock()

    def put(self, signal):
        line = (encode(signal) + "\n").encode("utf-8")
        with self.lock:
            try:
                today = self.clock().date()
                if today != self.day:
                    self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
                    self._prune(today)
                    self.day = today
                fd = os.open(self.root / f"signals-{today.isoformat()}.jsonl",
                             os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
                try:
                    if os.fstat(fd).st_size + len(line) > self.budget:
                        self.counts["overBudget"] += 1
                        return
                    os.write(fd, line)
                finally:
                    os.close(fd)
                self.counts["written"] += 1
            except Exception:
                self.counts["failed"] += 1

    def _prune(self, today):
        oldest = today - timedelta(days=self.retention - 1)
        for path in self.root.iterdir():
            m = FILE.fullmatch(path.name)
            if m and datetime.strptime(m.group(1), "%Y-%m-%d").date() < oldest:
                path.unlink()
                self.counts["removed"] += 1

    def flush(self, timeout=None):
        return True  # every line is written as it comes

    def health(self):
        return dict(self.counts)

    def keep_health(self, producer, report):
        """The pipeline's last health report, beside the signals, one file per producer."""
        if not producer or not self.root.is_dir():
            return  # never makes the directory again, such as at exit after it was removed
        folder = self.root / "health"
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = folder / (producer.replace("/", "--") + ".json")
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps(report, indent=2, sort_keys=True) + "\n")
        os.replace(tmp, path)


# ---- Reading back ------------------------------------------------------------------------

def read(directory, tenant):
    """One tenant's signals, oldest file first, with duplicates merged (the first one read is
    kept) and anything that isn't a valid signal skipped, both counted. A line of another
    tenant refuses the read (check_signals.CrossTenant), never filtered quietly."""
    root = Path(directory) / folder(tenant)
    report = {"files": 0, "read": 0, "invalid": 0, "duplicate": 0}
    out, seen = [], set()
    files = sorted(p for p in root.iterdir() if FILE.fullmatch(p.name)) if root.is_dir() else []
    for path in files:
        report["files"] += 1
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                signal = json.loads(line)
            except ValueError:
                report["invalid"] += 1
                continue
            if isinstance(signal, dict) and signal.get("tenant") not in (None, tenant):
                check_signals.scoped([signal], tenant)  # raises CrossTenant
            if check_signals.check(signal)[0]:
                report["invalid"] += 1
                continue
            key = identity(signal)
            if key in seen:
                report["duplicate"] += 1
                continue
            seen.add(key)
            out.append(signal)
            report["read"] += 1
    return out, report


def health_reports(directory, tenant):
    """Each producer's last health report for one tenant. A file that isn't a report is
    skipped; a report of another tenant refuses the read, as read() does."""
    where = Path(directory) / folder(tenant) / "health"
    reports = {}
    for path in sorted(where.glob("*.json")) if where.is_dir() else []:
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(report, dict):
            continue
        if report.get("tenant") != tenant:
            raise check_signals.CrossTenant(f"a health report of another tenant given to a read for {tenant}")
        reports[path.stem.replace("--", "/")] = report
    return reports


def _seconds(span):
    return (check_signals.parse_time(span["endAt"]) - check_signals.parse_time(span["startAt"])).total_seconds()


def tree(signals):
    """Each trace as lines of text: every span under its parent, with its duration, its cost
    and its status. A cost no span recorded is unknown, never zero, and a span whose parent
    isn't here says so."""
    spans = [s for s in signals if s.get("kind") == "span"]
    by_trace = {}
    for s in spans:
        by_trace.setdefault(s["trace"]["traceId"], []).append(s)
    lines = []
    for trace_id, group in sorted(by_trace.items(), key=lambda kv: min(s["startAt"] for s in kv[1])):
        ids = {s["trace"]["spanId"] for s in group}
        children = {}
        for s in group:
            children.setdefault(s["trace"].get("parentSpanId"), []).append(s)
        roots = [s for s in group if s["trace"].get("parentSpanId") not in ids]
        lines.append(f"trace {trace_id}")

        def show(span, depth):
            attrs, corr = span.get("attributes", {}), span.get("correlation", {})
            usd = attrs.get("io.werkrbee.cost.usd")
            cost = f"${usd:.4f}" if isinstance(usd, (int, float)) else "cost unknown"
            what = " ".join(f"{k}={corr[k]}" for k in ("agent", "runId", "step", "turn", "taskId") if k in corr)
            note = "  (parent not seen)" if depth == 0 and span["trace"].get("parentSpanId") else ""
            status = span["status"] if span["status"] != "error" else f"error {attrs.get('error.type', '')}".strip()
            sampled = f"  sampled {span['sampling']['rate']}" if span.get("sampling") else ""
            lines.append(f"{'  ' * (depth + 1)}{span['name']}  {_seconds(span):.3f}s  {cost}  {status}"
                         f"{'  ' + what if what else ''}{sampled}{note}")
            for child in sorted(children.get(span["trace"]["spanId"], []), key=lambda c: c["startAt"]):
                show(child, depth + 1)
        for root in sorted(roots, key=lambda r: r["startAt"]):
            show(root, 0)
    return lines


# ---- The command -------------------------------------------------------------------------

def main(argv=None):
    p = argparse.ArgumentParser(description="Read a local signal directory, or import into one.")
    sub = p.add_subparsers(dest="command", required=True)
    for name in ("tree", "read", "health"):
        c = sub.add_parser(name)
        c.add_argument("directory")
        c.add_argument("--tenant", default="local")
    c = sub.add_parser("import")
    c.add_argument("file")
    c.add_argument("directory")
    c.add_argument("--tenant", default="local")
    c.add_argument("--adapter", required=True)
    c.add_argument("--policy")
    args = p.parse_args(argv)
    try:
        if args.command == "import":
            policy = load_policy(args.policy)
            pipeline = Pipeline([FileSink(args.directory, args.tenant, policy)], policy, args.tenant,
                                "observability-hive/import")
            kept = refused = 0
            for line in Path(args.file).read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    ok = pipeline.ingest(json.loads(line), args.adapter)
                except ValueError:
                    ok = False
                kept, refused = kept + ok, refused + (not ok)
            pipeline.flush()
            print(f"imported {kept}, refused {refused}")
            return 0 if not refused else 1
        if args.command == "health":
            print(json.dumps(health_reports(args.directory, args.tenant), indent=2, sort_keys=True))
            return 0
        signals, report = read(args.directory, args.tenant)
        if args.command == "read":
            for s in signals:
                print(encode(s))
        else:
            print("\n".join(tree(signals)) or "no spans")
        print(f"{report['read']} signals from {report['files']} file(s); {report['duplicate']} duplicate, "
              f"{report['invalid']} invalid", file=sys.stderr)
        return 0
    except (PolicyError, check_signals.CrossTenant) as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
