#!/usr/bin/env python3
"""Each agent's health, performance and quality, and its service level objectives, for one
tenant (#378): how often its work completes, how long it takes and where that time goes,
how it fails, what its evaluations say, and whether an objective's error budget is burning.

It is a projection like lifecycle.py, computed each time it is read and never written but
for the report a person asks for, and it reads what the same scope file declares: the
tenant's local signal folder and its results files. A unit of work is an agent's run
(io.werkrbee.run) or A2A task (io.werkrbee.task). Its time is split by what was happening,
from the spans and events in its trace, each moment going to the first of: waiting on a
person, a delegate's work, a model call, a tool or step, the queue before its first child
span, and the agent's own runtime. A failure is a source's (a model or tool span that
failed beneath it), a delegate's, or the agent's own; this attribution is a heuristic read
from the trace, not a root cause. An hour with no units has no evidence, because telemetry
was missing or nothing ran, and is never an outage; an agent with no evidence is unknown,
never healthy. Hours are counted back from the end of the window, so a window that isn't
whole hours starts with a shorter hour.

Quality is read from trust evaluations in results.jsonl only: a fast reply or a 2xx is
never quality, and an agent with no evaluation reads unknown. A trend is a fact about the
scores, never a cause.

An objective comes from a reviewed SLO file. Its burn rate needs as many units in the alert
window as the alert's minimumEvidence, or the objective's when the alert gives none; with
fewer it reads unknown and no alert is proposed. An alert is a proposal printed with its key;
nothing is sent, since sending needs a notification's own authorization. A proposal's key
is the same for every read in its rate-limit window, so reading again never makes another.

Percentiles are nearest-rank: the value at rank ceil(p/100 x n) of the sorted durations.

Standard library only.

Usage:
  python3 scripts/health.py list --scope FILE --tenant T [--slos FILE] [--window 7d] [--json]
  python3 scripts/health.py show AGENT --scope FILE --tenant T [--slos FILE] [--window 7d] [--json]
  python3 scripts/health.py report --scope FILE --tenant T --out FILE.html [--slos FILE] [--window 7d]

An SLO file:
  {"slos": [{"id": "barry-completion", "agent": "barry", "owner": "@team-a",
             "indicator": "completion", "objective": 0.99, "window": "7d",
             "minimumEvidence": 20, "runbook": "https://example.org/runbooks/barry",
             "alert": {"window": "1h", "burnRate": 14.4, "every": "6h", "minimumEvidence": 5},
             "maintenance": [{"from": "2030-03-01T00:00:00Z", "to": "2030-03-01T02:00:00Z"}]}]}
indicator is completion (a unit that completes) or latency (one that takes no more than
"threshold" seconds, not counting time waiting on a person).
"""
import argparse
import html
import importlib.util
import json
import math
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
UNITS = ("io.werkrbee.run", "io.werkrbee.task")
PARTS = ("human", "delegated", "model", "tool", "queue", "runtime")  # first that applies wins
HOUR = timedelta(hours=1)
SLOWEST = 3  # drill-down IDs shown for the slowest and failed units


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


lifecycle = load(HERE / "lifecycle.py", "observability_lifecycle")
export, when, stamp = lifecycle.export, lifecycle.when, lifecycle.stamp
ScopeError, CrossTenant = lifecycle.ScopeError, lifecycle.CrossTenant


def span_of(text):
    """A duration like 7d, 6h or 30m."""
    m = re.fullmatch(r"(\d+)([dhm])", str(text))
    if not m or int(m.group(1)) == 0:
        raise ScopeError(f"{text!r} isn't a duration: give 7d, 6h or 30m")
    unit = {"d": "days", "h": "hours", "m": "minutes"}[m.group(2)]
    return timedelta(**{unit: int(m.group(1))})


def percentile(values, p):
    """Nearest rank: the value at rank ceil(p/100 x n) of the sorted values; None for none."""
    values = sorted(values)
    return values[max(1, math.ceil(p / 100 * len(values))) - 1] if values else None


def rate(good, of):
    return {"value": round(good / of, 6) if of else None, "good": good, "of": of}


# ---- Units of work ------------------------------------------------------------------------

def kind_of(s):
    name = s["name"].split(" ", 1)[0]
    return "model" if name == "chat" else "tool" if name in ("execute_tool", "io.werkrbee.step") else name


def units(signals, start, end):
    """Each unit of work that ended in [start, end), with its trace's descendants and the
    human waits in its run."""
    spans = [s for s in signals if s["kind"] == "span"]
    children = {}
    for s in spans:
        children.setdefault((s["trace"]["traceId"], s["trace"].get("parentSpanId")), []).append(s)
    decided, answered = {}, {}
    for s in signals:
        if s["kind"] == "event":
            c = s.get("correlation") or {}
            if s["name"] == "io.werkrbee.step.decided" and s["attributes"].get("io.werkrbee.decision") == "paused":
                decided[c.get("approval")] = s
            elif s["name"] == "io.werkrbee.approval.answered":
                answered[c.get("approval")] = s
    out = []
    for s in spans:
        t = when(s["endAt"])
        if s["name"] not in UNITS or not (start <= t < end):
            continue
        below, todo = [], [s]
        while todo:
            for child in children.get((s["trace"]["traceId"], todo.pop()["trace"]["spanId"]), []):
                below.append(child)
                todo.append(child)
        run = (s.get("correlation") or {}).get("runId")
        waits = [(when(d["observedAt"]), when(answered[k]["observedAt"]) if k in answered else None)
                 for k, d in decided.items() if run and (d.get("correlation") or {}).get("runId") == run]
        out.append({"span": s, "below": below, "waits": waits})
    return out


def breakdown(u):
    """Where a unit's time went: each moment goes to the first part that was happening."""
    s = u["span"]
    start, end = when(s["startAt"]), when(s["endAt"])
    agent = (s.get("correlation") or {}).get("agent")
    intervals = {part: [] for part in PARTS}
    own = []  # the agent's own model and tool calls, not the steps that hold them
    for a, b in u["waits"]:
        intervals["human"].append((a, b or end))
    for c in u["below"]:
        a, b = when(c["startAt"]), when(c["endAt"])
        other = (c.get("correlation") or {}).get("agent") not in (None, agent)
        part = "delegated" if other else kind_of(c)
        if part in intervals:
            intervals[part].append((a, b))
        if not other and (part == "model" or c["name"].startswith("execute_tool")):
            own.append((a, b))
    first = min((when(c["startAt"]) for c in u["below"]), default=None)
    if first and first > start:
        intervals["queue"].append((start, first))
    edges = sorted({start, end} | {t for part in intervals.values() for a, b in part for t in (a, b)
                                   if start < t < end})
    seconds = dict.fromkeys(PARTS, 0.0)
    overlap = 0.0
    for a, b in zip(edges, edges[1:]):
        active = [p for p in PARTS[:-1] if any(x <= a and b <= y for x, y in intervals[p])]
        seconds[active[0] if active else "runtime"] += (b - a).total_seconds()
        if "delegated" in active and any(x <= a and b <= y for x, y in own):
            overlap += (b - a).total_seconds()
    return {k: round(v, 6) for k, v in seconds.items()}, round(overlap, 6)


def failure(u):
    """Whose failure an errored unit is: a source's, a delegate's, or the agent's own."""
    s = u["span"]
    agent = (s.get("correlation") or {}).get("agent")
    for c in u["below"]:
        if c["status"] == "error":
            if (c.get("correlation") or {}).get("agent") not in (None, agent):
                return "delegate", c["attributes"].get("error.type")
            if kind_of(c) == "model" or c["name"].startswith("execute_tool"):
                return "source", c["attributes"].get("error.type")
    return "agent", s["attributes"].get("error.type")


def retries(signals, run_ids):
    """Steps run more than once: their spans in a run, by step."""
    seen = {}
    for s in signals:
        c = s.get("correlation") or {}
        if s["kind"] == "span" and s["name"] == "io.werkrbee.step" and c.get("runId") in run_ids:
            seen[(c["runId"], c.get("step"))] = seen.get((c["runId"], c.get("step")), 0) + 1
    return {"steps": len(seen), "retried": sum(n > 1 for n in seen.values()),
            "attempts": sum(seen.values())}


# ---- One agent ----------------------------------------------------------------------------

def measure(agent, signals, start, end, now, stale_after, exclude=()):
    """An agent's health and performance over [start, end), leaving out units that ended in
    any (from, to) of exclude."""
    mine = [u for u in units(signals, start, end) if (u["span"].get("correlation") or {}).get("agent") == agent
            and not any(a <= when(u["span"]["endAt"]) < b for a, b in exclude)]
    done = [u for u in mine if u["span"]["status"] == "ok"]
    failed = [u for u in mine if u["span"]["status"] == "error"]
    classes = {"agent": 0, "source": 0, "delegate": 0}
    for u in failed:
        classes[failure(u)[0]] += 1
    durations = [(when(u["span"]["endAt"]) - when(u["span"]["startAt"])).total_seconds() for u in mine]
    parts = [breakdown(u) for u in mine]
    working = [d - p["human"] for d, (p, _) in zip(durations, parts)]
    hours, up, down = math.ceil((end - start) / HOUR), 0, 0
    for h in range(hours):  # back from end, so a partial hour is the first, never dropped
        b = end - h * HOUR
        a = max(start, b - HOUR)
        ended = [u for u in mine if a <= when(u["span"]["endAt"]) < b]
        if ended:
            up, down = (up + 1, down) if any(u["span"]["status"] == "ok" for u in ended) else (up, down + 1)
    evidence = [when(s["observedAt"]) for s in signals if (s.get("correlation") or {}).get("agent") == agent]
    newest = max(evidence, default=None)
    hours_seen = (end - start).total_seconds() / 3600
    waiting = [{"since": stamp(a), "runId": (u["span"].get("correlation") or {}).get("runId")}
               for u in mine for a, b in u["waits"] if b is None]
    slowest = sorted(zip(durations, mine), key=lambda x: -x[0])[:SLOWEST]
    return {
        "units": len(mine),
        "completion": rate(len(done), len(mine)),
        "errors": dict(rate(len(failed), len(mine)), **classes),
        "availability": dict(rate(up, up + down), gaps=hours - up - down, hours=hours),
        "latency": {"p50": percentile(durations, 50), "p95": percentile(durations, 95),
                    "workingP50": percentile(working, 50), "workingP95": percentile(working, 95)},
        "throughput": {"perHour": round(len(mine) / hours_seen, 6) if hours_seen else None},
        "time": {part: round(sum(p[part] for p, _ in parts), 6) for part in PARTS},
        "delegatedOverlap": round(sum(o for _, o in parts), 6),
        "retries": retries(signals, {(u["span"].get("correlation") or {}).get("runId") for u in mine} - {None}),
        "freshness": "unknown" if newest is None else "stale" if now - newest > stale_after else "fresh",
        "newest": stamp(newest) if newest else None,
        "waiting": waiting,
        "drill": {"slowest": [ids(u) for _, u in slowest], "failed": [dict(ids(u), why=failure(u)[0],
                                                                             error=failure(u)[1])
                                                                        for u in failed[:SLOWEST]]},
        "_durations": durations, "_working": working, "_units": mine,
    }


def ids(u):
    s = u["span"]
    c = s.get("correlation") or {}
    return {"traceId": s["trace"]["traceId"], **{k: c[k] for k in ("runId", "taskId") if k in c},
            "seconds": (when(s["endAt"]) - when(s["startAt"])).total_seconds()}


def quality(row):
    """What the agent's trust evaluations say, from results.jsonl only."""
    evals = [e for e in row.get("evaluations") or [] if e.get("runs") and isinstance(e["runs"][-1].get("of"), int)
             and isinstance(e["runs"][-1].get("met"), int)]
    if not evals:
        return {"state": "unknown", "why": "no trust evaluation is recorded", "evaluations": 0}
    scores = [{"id": e["id"], "at": e["at"], "met": e["runs"][-1]["met"], "of": e["runs"][-1]["of"],
               "pins": e["pins"], "outcome": e["outcome"]} for e in evals]
    last = scores[-1]
    share = [s["met"] / s["of"] for s in scores if s["of"]]
    trend = ("declining" if len(share) >= 2 and share[-1] < share[-2]
             else "rising" if len(share) >= 2 and share[-1] > share[-2] else "steady" if len(share) >= 2
             else "one evaluation")
    return {"state": "known", "evaluator": "trust_eval.py", "suite": (row.get("eval") or {}).get("suite"),
            "pins": last["pins"], "currentPins": last["pins"] == row.get("pins"), "sample": last["of"],
            "latest": last, "baseline": (row.get("eval") or {}).get("baseline"), "trend": trend,
            "scores": scores[-5:], "evaluations": len(scores),
            "note": "a trend is what the scores did, not why"}


# ---- Objectives ---------------------------------------------------------------------------

def number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def read_slos(path, agents):
    """The SLO file, checked: every field present and in range, or the whole file refused."""
    try:
        slos = json.loads(Path(path).read_text(encoding="utf-8")).get("slos")
    except (OSError, ValueError, AttributeError) as err:
        raise ScopeError(f"the SLO file can't be read: {type(err).__name__}")
    if not isinstance(slos, list):
        raise ScopeError("an SLO file is an object with a list of slos")
    seen = set()
    for n, o in enumerate(slos, 1):
        where = f"slo {n}"
        if not isinstance(o, dict) or not isinstance(o.get("id"), str) or not o["id"]:
            raise ScopeError(f"{where}: give an id")
        if o["id"] in seen:
            raise ScopeError(f"{where}: {o['id']} is given twice")
        seen.add(o["id"])
        if o.get("agent") not in agents:
            raise ScopeError(f"{where}: agent must be one of this tenant's agents")
        for key in ("owner", "runbook"):
            if not isinstance(o.get(key), str) or not o[key].strip():
                raise ScopeError(f"{where}: {key} is required")
        if o.get("indicator") not in ("completion", "latency"):
            raise ScopeError(f"{where}: indicator is completion or latency")
        if o["indicator"] == "latency" and not (number(o.get("threshold")) and o["threshold"] > 0):
            raise ScopeError(f"{where}: a latency objective gives a threshold in seconds")
        if not (number(o.get("objective")) and 0 < o["objective"] < 1):
            raise ScopeError(f"{where}: objective is a share between 0 and 1, such as 0.99")
        if not (number(o.get("minimumEvidence")) and isinstance(o["minimumEvidence"], int)
                and o["minimumEvidence"] >= 1):
            raise ScopeError(f"{where}: minimumEvidence is a whole number of units, at least 1")
        alert = o.get("alert")
        if not isinstance(alert, dict) or not (number(alert.get("burnRate")) and alert["burnRate"] > 0):
            raise ScopeError(f"{where}: alert gives a window, a burnRate above 0 and every")
        if "minimumEvidence" in alert and not (number(alert["minimumEvidence"])
                                               and isinstance(alert["minimumEvidence"], int)
                                               and alert["minimumEvidence"] >= 1):
            raise ScopeError(f"{where}: alert minimumEvidence is a whole number of units, at least 1")
        for value in (o.get("window"), alert.get("window"), alert.get("every")):
            span_of(value)
        windows = o.get("maintenance", [])
        if not isinstance(windows, list):
            raise ScopeError(f"{where}: maintenance is a list of windows")
        for m in windows:
            if not (isinstance(m, dict) and when(m.get("from")) and when(m.get("to"))
                    and when(m["from"]) < when(m["to"])):
                raise ScopeError(f"{where}: each maintenance window gives from and to, from first")
    return slos


def good(o, m):
    """How many of the units m measured meet the objective o."""
    if o["indicator"] == "completion":
        return sum(u["span"]["status"] == "ok" for u in m["_units"])
    return sum(w <= o["threshold"] for w in m["_working"])


def objective(o, signals, now, stale_after):
    """An objective's state over its window, and an alert proposal when its budget burns."""
    maintenance = [(when(x["from"]), when(x["to"])) for x in o.get("maintenance", [])]
    window, alert_window = span_of(o["window"]), span_of(o["alert"]["window"])
    whole = measure(o["agent"], signals, now - window, now, now, stale_after, maintenance)
    recent = measure(o["agent"], signals, now - alert_window, now, now, stale_after, maintenance)
    budget = 1 - o["objective"]
    out = {"id": o["id"], "agent": o["agent"], "owner": o["owner"], "runbook": o["runbook"],
           "indicator": o["indicator"], "objective": o["objective"], "window": o["window"],
           "units": whole["units"], "maintenance": any(a <= now < b for a, b in maintenance),
           "freshness": whole["freshness"], "proposal": None}
    if o["indicator"] == "latency":
        out["threshold"] = o["threshold"]
    if whole["freshness"] != "fresh":
        out.update(state="unknown", why=f"its evidence is {whole['freshness']}")
        return out
    if whole["units"] < o["minimumEvidence"]:
        out.update(state="unknown", why=f"{whole['units']} units, fewer than the {o['minimumEvidence']} it needs")
        return out
    sli = good(o, whole) / whole["units"]
    floor = o["alert"].get("minimumEvidence", o["minimumEvidence"])
    burn = ((1 - good(o, recent) / recent["units"]) / budget) if recent["units"] >= floor else None
    spent = (1 - sli) / budget
    out.update(sli=round(sli, 6), budgetSpent=round(spent, 6), burnRate=None if burn is None else round(burn, 6),
               state="met" if sli >= o["objective"] else "missed")
    if burn is None:
        out["burnWhy"] = (f"{recent['units']} units over {o['alert']['window']}, fewer than the {floor} "
                          "a burn rate needs")
    if burn is not None and burn >= o["alert"]["burnRate"] and not out["maintenance"]:
        every = span_of(o["alert"]["every"])
        slot = int(now.timestamp() // every.total_seconds())
        out["proposal"] = {"key": f"{o['id']}:{slot}", "burnRate": round(burn, 6),
                           "over": o["alert"]["window"], "runbook": o["runbook"], "owner": o["owner"],
                           "sent": False,
                           "note": "a proposal only; sending one needs a notification's own authorization"}
    return out


# ---- The projection -----------------------------------------------------------------------

def build(scope_path, tenant, now=None, window="7d", slos=None, repo=None, stale_days=lifecycle.STALE_DAYS):
    now = now or datetime.now(timezone.utc)
    stale_after = timedelta(days=stale_days)
    listed = sorted(repo.rows) if repo else lifecycle.roster().personas()
    scope = lifecycle.read_scope(scope_path, tenant, listed)
    src = scope["sources"]
    repo = repo or lifecycle.Repo(None, src.get("results", []), now)
    coverage = {"signals": "not given", "results": len(src.get("results", [])),
                "note": "an hour with no units has no evidence: telemetry was missing or nothing ran; "
                        "never an outage"}
    signals = []
    if "signals" in src:
        signals, coverage["signals"] = lifecycle.read_signals(src["signals"], tenant, scope["adapters"], now,
                                                               stale_after)
    if scope.get("clients") is not None:  # a caller reads its own tasks' traces, never another's
        traces = {s["trace"]["traceId"] for s in signals if s["kind"] == "span"
                  and (s.get("correlation") or {}).get("client") in scope["clients"]}
        runs = {(s.get("correlation") or {}).get("runId") for s in signals if s["kind"] == "span"
                and s["trace"]["traceId"] in traces} - {None}
        signals = [s for s in signals if (s.get("trace") or {}).get("traceId") in traces
                   or (s["kind"] == "event" and not s.get("trace")  # a wait in one of their runs
                       and (s.get("correlation") or {}).get("runId") in runs)]
        coverage["clients"] = scope["clients"]
        if isinstance(coverage["signals"], dict):  # the folder's counts cover every caller
            coverage["signals"] = {"read": len(signals), "note": "only these callers' signals are counted"}
    coverage["reported"] = {}
    for s in signals:
        if s["kind"] == "metric" and s["name"] == "io.werkrbee.coverage":
            coverage["reported"][s["attributes"].get("io.werkrbee.signal.kind", "all")] = s["value"]
    start = now - span_of(window)
    agents = []
    for name in scope["agents"]:
        m = measure(name, signals, start, now, now, stale_after)
        agents.append({"agent": name, "window": window, **{k: v for k, v in m.items() if not k.startswith("_")},
                       "quality": quality(repo.rows[name])})
    checked = read_slos(slos, scope["agents"]) if slos else []
    return {"tenant": tenant, "product": scope["product"], "computedAt": stamp(now), "window": window,
            "from": stamp(start), "agents": agents,
            "slos": [objective(o, signals, now, stale_after) for o in checked], "coverage": coverage,
            "method": {"percentile": "nearest rank", "time": list(PARTS),
                       "availability": "hours with a completed unit, of hours with any unit"}}


# ---- Text and the report ------------------------------------------------------------------

def pct(r):
    return "unknown" if r["value"] is None else f"{r['value'] * 100:.1f}% of {r['of']}"


def secs(v):
    return "unknown" if v is None else f"{v:.2f}s"


def table(out):
    head = ("agent", "units", "completion", "errors", "availability", "p50", "p95", "quality", "freshness")
    lines = [head]
    for a in out["agents"]:
        q = a["quality"]
        ql = "unknown" if q["state"] == "unknown" else f"{q['latest']['met']}/{q['latest']['of']} {q['trend']}"
        lines.append((a["agent"], str(a["units"]), pct(a["completion"]), pct(a["errors"]), pct(a["availability"]),
                      secs(a["latency"]["p50"]), secs(a["latency"]["p95"]), ql, a["freshness"]))
    widths = [max(len(line[i]) for line in lines) for i in range(len(head))]
    text = ["  ".join(c.ljust(w) for c, w in zip(line, widths)).rstrip() for line in lines]
    for o in out["slos"]:
        text.append(slo_line(o))
    return text + [f"coverage  {out['coverage']['note']}"]


def slo_line(o):
    if o["state"] == "unknown":
        return f"slo  {o['id']}: unknown, {o['why']}"
    line = f"slo  {o['id']}: {o['state']}, {o['sli'] * 100:.2f}% against {o['objective'] * 100:.2f}% over {o['window']}"
    if o.get("burnWhy"):
        line += f"; burn rate unknown, {o['burnWhy']}"
    if o["proposal"]:
        p = o["proposal"]
        line += f"; alert proposed ({p['key']}), burning {p['burnRate']:.1f}x over {p['over']}, runbook {p['runbook']}"
    return line + ("; in maintenance" if o["maintenance"] else "")


def detail(a):
    t = a["time"]
    lines = [f"{a['agent']}  {a['units']} units over {a['window']}  freshness {a['freshness']}",
             f"  completion   {pct(a['completion'])}",
             f"  errors       {pct(a['errors'])}: {a['errors']['agent']} agent, {a['errors']['source']} source, "
             f"{a['errors']['delegate']} delegate",
             f"  availability {pct(a['availability'])} hours; {a['availability']['gaps']} hours with no evidence",
             f"  latency      p50 {secs(a['latency']['p50'])}, p95 {secs(a['latency']['p95'])}; without waiting "
             f"on a person p50 {secs(a['latency']['workingP50'])}, p95 {secs(a['latency']['workingP95'])}",
             "  time         " + ", ".join(f"{part} {t[part]:.1f}s" for part in PARTS)
             + f"; delegated overlap {a['delegatedOverlap']:.1f}s",
             f"  retries      {a['retries']['retried']} of {a['retries']['steps']} steps"]
    for w in a["waiting"]:
        lines.append(f"  waiting      on a person since {w['since']}, run {w['runId']}")
    for d in a["drill"]["failed"]:
        lines.append(f"  failed       {d.get('runId') or d.get('taskId')}  {d['why']} {d['error'] or ''}  "
                     f"trace {d['traceId']}")
    for d in a["drill"]["slowest"]:
        lines.append(f"  slow         {d.get('runId') or d.get('taskId')}  {d['seconds']:.2f}s  trace {d['traceId']}")
    q = a["quality"]
    if q["state"] == "unknown":
        lines.append(f"  quality      unknown: {q['why']}")
    else:
        lines.append(f"  quality      {q['latest']['met']} of {q['latest']['of']} in {q['latest']['id']}, {q['trend']}"
                     f"{'' if q['currentPins'] else ', on other pins'}; {q['note']}")
    return lines


def report(out):
    """The same numbers as an HTML page: semantic tables with captions and header scopes, text
    for every state, no meaning carried by color alone, and no script."""
    e = html.escape
    rows = []
    for a in out["agents"]:
        q = a["quality"]
        ql = "unknown" if q["state"] == "unknown" else f"{q['latest']['met']} of {q['latest']['of']}, {q['trend']}"
        rows.append("<tr>" + f'<th scope="row"><a href="#{e(a["agent"])}">{e(a["agent"])}</a></th>'
                    + "".join(f"<td>{e(v)}</td>" for v in (
                        str(a["units"]), pct(a["completion"]), pct(a["errors"]), pct(a["availability"]),
                        secs(a["latency"]["p50"]), secs(a["latency"]["p95"]), ql, a["freshness"])) + "</tr>")
    heads = ("Agent", "Units", "Completion", "Errors", "Availability", "p50", "p95", "Quality", "Freshness")
    parts = [f"<section aria-labelledby=\"{e(a['agent'])}\"><h3 id=\"{e(a['agent'])}\">{e(a['agent'])}</h3><ul>"
             + "".join(f"<li>{e(line.strip())}</li>" for line in detail(a)[1:]) + "</ul></section>"
             for a in out["agents"]]
    slos = "".join(f"<li>{e(slo_line(o))}</li>" for o in out["slos"]) or "<li>No objectives were given.</li>"
    return f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Health, performance and quality: {e(out['tenant'])}</title>
<style>body{{font-family:system-ui,sans-serif;max-width:72rem;margin:2rem auto;padding:0 1rem;line-height:1.5}}
table{{border-collapse:collapse}}th,td{{border:1px solid #555;padding:.25rem .5rem;text-align:left}}
:focus{{outline:3px solid #1a4d8f}}</style></head>
<body><main>
<h1>Health, performance and quality</h1>
<p>Tenant {e(out['tenant'])}, {e(out['from'])} to {e(out['computedAt'])}. Computed when read from the
tenant's signals and results; a projection, not a record. {e(out['coverage']['note'])}.</p>
<table><caption>Each agent over {e(out['window'])}</caption>
<thead><tr>{''.join(f'<th scope="col">{h}</th>' for h in heads)}</tr></thead>
<tbody>{''.join(rows)}</tbody></table>
<h2>Objectives</h2><ul>{slos}</ul>
<h2>Agents</h2>{''.join(parts)}
<p>Percentiles are nearest rank. Quality is read from trust evaluations only; a trend is what the
scores did, not why. Alert proposals are not sent.</p>
</main></body></html>
"""


def main(argv=None):
    ap = argparse.ArgumentParser(description="Each agent's health, performance, quality and objectives, for one "
                                             "tenant. Read-only; computed when read.")
    sub = ap.add_subparsers(dest="command", required=True)
    commands = [sub.add_parser("list", help="One line per agent"), sub.add_parser("show", help="One agent in full"),
                sub.add_parser("report", help="Write the same numbers as an accessible HTML page")]
    commands[1].add_argument("agent")
    commands[2].add_argument("--out", required=True, help="The HTML file to write")
    for c in commands:
        c.add_argument("--scope", required=True, help="The tenant's scope file")
        c.add_argument("--tenant", required=True, help="The opaque tenant to read for")
        c.add_argument("--slos", help="A reviewed SLO file")
        c.add_argument("--window", default="7d", help="How far back to read: 7d, 24h or 90m (default 7d)")
        if c is not commands[2]:
            c.add_argument("--json", action="store_true", help="Print JSON")
    args = ap.parse_args(argv)
    try:
        out = build(args.scope, args.tenant, window=args.window, slos=args.slos)
    except (ScopeError, CrossTenant, export.PolicyError) as err:
        sys.exit(str(err))
    if args.command == "report":
        Path(args.out).write_text(report(out), encoding="utf-8")
        print(f"wrote {args.out}")
    elif args.command == "show":
        found = [a for a in out["agents"] if a["agent"] == args.agent]
        if not found:
            sys.exit(f"{args.agent} isn't one of this tenant's agents")
        print(json.dumps(found[0], indent=2) if args.json else "\n".join(detail(found[0])))
    else:
        print(json.dumps(out, indent=2) if args.json else "\n".join(table(out)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
