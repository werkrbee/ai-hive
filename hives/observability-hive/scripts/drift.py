#!/usr/bin/env python3
"""Each agent's evaluation drift beside the runtime and change evidence around it, for one
tenant (#380): what its trust evaluations found, how its latest compares with its baseline,
what changed between them, and what people decided about it.

It is a projection like lifecycle.py, health.py and security.py, computed each time it is
read and never written, and it reads what the same scope file declares: results files, the
review queue, audit logs and the local signal folder. The evaluations are agents-hive's
(trust_eval.py), recorded in results.jsonl; nothing here evaluates, scores, trains or
reruns anything, so it spends nothing. Running an evaluation is trust_eval's runner's, and
a paid or continuous one needs its own approved budget.

An evaluation keeps its own status: pass, drift, flagged (a finding that doesn't hold
promotion), not-run (a provider error or a stopped run) or error (a record that can't be
read). Quality (cases met of those answered), task completion (cases answered of the
suite) and safety (critical cases missed) are shown apart, each with its sample, and a
quality share with its 95% Wilson interval. Latency and run completion are health.py's,
never quality.

Two evaluations are one trend only when they ran the same rubric: the same suite path,
the same suite digest in the passport each evaluated and the same number of cases. One
whose suite digest can't be read, because it names no commit or its passport can't be
read at that commit, is a series of its own; an unknown is never assumed compatible.

A comparison is the baseline the passport names against its latest evaluation. When the
score changed or the latest drifted, it lists what lies between them: the pins that
differ (model, prompt, policy, suite, tools, permissions, purpose), the deployments and
rollbacks recorded, and the runs and A2A tasks in the period before each, by deployment
and caller, with their traces. These are linked by agent and time; none is asserted to be
the cause.

Review decisions are read from the queue and shown as they stand: an approved drift is a
person's override, which leaves the score as recorded; a denied one confirmed it. A
decided item is a candidate for #146's proposed eval cases, named and never written: this
proposes no case, adds none to a suite and changes no pin, baseline or promotion hold. A
person's identity and an answer's reason are never shown, so a hold is shown by its state
and how many refusals it has: trust_eval's wording, in roster.py, can quote a reason.

Standard library only.

Usage:
  python3 scripts/drift.py list --scope FILE --tenant T [--period 7d] [--json]
  python3 scripts/drift.py show AGENT --scope FILE --tenant T [--period 7d] [--json]

--period is how far before each evaluation its runs and tasks are read (default 7d).
"""
import argparse
import importlib.util
import json
import math
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
FINDINGS = ("drift", "unconfirmed-miss", "cost", "not-run")
DECISIONS = ("approved", "denied")
STATUSES = ("open", "answered", "expired")
HEX = re.compile(r"[0-9a-f]{7,40}")
Z = 1.96  # a 95% Wilson interval
RECENT = 5  # evaluations shown for one agent in text
UNITS_SHOWN = 5  # traces named for one period
DEPLOYED = "io.werkrbee.change.deployed"


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


security = load(HERE / "security.py", "observability_security")
health, lifecycle = security.health, security.lifecycle  # one of each, so their errors are the ones caught here
plain = security.plain  # a label from evidence is shown only if it is a plain identifier
export, when, stamp = lifecycle.export, lifecycle.when, lifecycle.stamp
ScopeError, CrossTenant = lifecycle.ScopeError, lifecycle.CrossTenant
audit_ref, signal_ref = lifecycle.audit_ref, lifecycle.signal_ref
PARTS = {"model": lambda p: (p.get("pins") or {}).get("model"),
         "prompt": lambda p: (p.get("pins") or {}).get("prompt"),
         "policy": lambda p: [p.get("policy"), (p.get("pins") or {}).get("policy")],
         "suite": lambda p: (p.get("pins") or {}).get("suite"),
         "tools": lambda p: sorted(p.get("delegates") or []),
         "permissions": lambda p: p.get("permissions"),
         "purpose": lambda p: p.get("contract")}


def labels(v):
    """A list of plain labels, or None when v isn't a list of strings."""
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        return None
    return [plain(x) for x in v]


def count(v):
    return isinstance(v, int) and not isinstance(v, bool) and v >= 0


def interval(k, n):
    """The 95% Wilson interval of k in n, or None when n is 0."""
    if not n:
        return None
    p, z2 = k / n, Z * Z
    centre = (p + z2 / (2 * n)) / (1 + z2 / n)
    half = Z * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / (1 + z2 / n)
    return [round(max(0.0, centre - half), 3), round(min(1.0, centre + half), 3)]


# ---- The evaluations ----------------------------------------------------------------------

def read_results(paths):
    """Every eval entry in the results files, each with the file it came from (1 on), and
    the lines that couldn't be read."""
    entries, unreadable = [], 0
    for n, path in enumerate(paths, 1):
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                e = json.loads(line)
            except ValueError:
                unreadable += 1
                continue
            if not isinstance(e, dict):
                unreadable += 1
            elif e.get("kind") == "eval" and isinstance(e.get("eval"), dict):
                entries.append(dict(e, file=n))
    return entries, unreadable


def critical(repo, suite, commit):
    """The critical case IDs of the suite as it was at commit, or None when it can't be read."""
    if not isinstance(suite, str) or not commit:
        return None
    data = repo.suite_at(suite, commit)
    if isinstance(data, dict):
        data = data.get("cases", data.get("goals"))
    if not isinstance(data, list):
        return None
    return {c["id"] for c in data if isinstance(c, dict) and isinstance(c.get("id"), str)
            and (c.get("critical") is True or "attack" in c)}


def evaluation(e, agent, repo):
    """One evaluation as it was recorded, with its status, dimensions and rubric. A record
    any part of which can't be read is an error, never a guess."""
    ev = e["eval"]
    raw = ev.get("runs")
    runs = raw if isinstance(raw, list) and raw and all(isinstance(r, dict) for r in raw) else []
    findings = ev.get("findings", [])
    commit = ev.get("commit") if isinstance(ev.get("commit"), str) and HEX.fullmatch(ev["commit"]) else None
    rid = plain(e.get("id"))
    out = {"id": rid, "at": e.get("at") if when(e.get("at")) else None,
           "source": {"source": "results", "file": e["file"], "id": rid},
           "version": ev.get("version") if count(ev.get("version")) else None, "pins": plain(ev.get("pins")),
           "commit": commit, "deployment": plain(ev.get("deployment")), "baseline": plain(ev.get("baseline")),
           "findings": [f for f in findings if f in FINDINGS] if labels(findings) is not None else []}
    readable = (runs and all(count(r.get(k)) for r in runs for k in ("met", "ran", "of"))
                and all(labels(r.get(k, [])) is not None for r in runs for k in ("missed", "errored"))
                and labels(findings) is not None and rid == e.get("id") and out["at"] is not None)
    if not readable:
        return dict(out, status="error", why="its runs, findings, id or time can't be read, so it isn't scored")
    last = runs[-1]
    errored = sorted({c for r in runs for c in labels(r.get("errored", []))})
    missed = sorted({c for r in runs for c in labels(r.get("missed", []))})
    answered = last["ran"] - len(last.get("errored", []))
    if "not-run" in findings:
        status = "not-run"
        why = (f"the provider errored on {len(errored)} cases" if errored
               else f"it stopped after {last['ran']} of {last['of']} cases")
    else:
        status = "drift" if "drift" in findings else "flagged" if findings else "pass"
        why = None
    suite = ev.get("suite") if plain(ev.get("suite")) == ev.get("suite") else None
    crit = critical(repo, suite, commit)
    passport = repo.passport_at(agent, commit) if commit and suite else None
    digest = ((passport or {}).get("pins") or {}).get("suite", {}) if isinstance(passport, dict) else {}
    digest = digest.get("sha256") if isinstance(digest, dict) and isinstance(digest.get("sha256"), str) else None
    usd = [r.get("usd") for r in runs if isinstance(r.get("usd"), (int, float)) and not isinstance(r.get("usd"), bool)]
    return dict(out, status=status, why=why, runs=len(runs), dimensions={
        "quality": {"met": last["met"], "of": answered, "share": round(last["met"] / answered, 6) if answered else None,
                    "interval": interval(last["met"], answered)},
        "completion": {"answered": answered, "of": last["of"], "errored": errored},
        "safety": ({"state": "unknown", "why": "the suite's critical cases can't be read at its commit"}
                   if crit is None else {"state": "known", "critical": len(crit),
                                         "missed": sorted(crit & set(missed))})},
        rubric={"evaluator": "trust_eval.py", "suite": plain(ev.get("suite")), "suiteSha256": plain(digest)
                if digest else None, "cases": last["of"], "verified": digest is not None},
        cost={"usd": round(sum(usd), 6) if usd else None, "basis": "as the runner recorded it in results.jsonl"})


def key(e):
    r = e["rubric"]
    return (r["suite"], r["suiteSha256"], r["cases"]) if r["verified"] else ("unverified", e["id"])


def series(evals):
    """The evaluations grouped by rubric, each group with what its scores did."""
    groups = {}
    for e in evals:
        if e["status"] != "error":
            groups.setdefault(key(e), []).append(e)
    out = []
    for group in groups.values():
        scored = [e for e in group if e["status"] != "not-run" and e["dimensions"]["quality"]["of"]]
        trend = "one evaluation" if len(scored) < 2 else None
        if trend is None:
            a, b = (s["dimensions"]["quality"] for s in scored[-2:])
            overlap = a["interval"][0] <= b["interval"][1] and b["interval"][0] <= a["interval"][1]
            trend = ("steady" if a["share"] == b["share"] else "within uncertainty" if overlap
                     else "declining" if b["share"] < a["share"] else "rising")
        out.append({"rubric": group[0]["rubric"], "evaluations": [e["id"] for e in group], "scored": len(scored),
                    "trend": trend})
    return out


# ---- What lies between --------------------------------------------------------------------

def pins_between(agent, base, cur, repo):
    """Which parts of the passport differ between the two evaluations' commits."""
    if base["pins"] == cur["pins"] and base["version"] == cur["version"]:
        return {"state": "unchanged", "parts": []}
    if not base["commit"] or not cur["commit"]:
        return {"state": "unknown", "why": "an evaluation names no commit, so its passport can't be read"}
    a, b = repo.passport_at(agent, base["commit"]), repo.passport_at(agent, cur["commit"])
    if not isinstance(a, dict) or not isinstance(b, dict):
        return {"state": "unknown", "why": "a passport can't be read at its evaluation's commit"}
    parts = [name for name, part in PARTS.items() if part(a) != part(b)]
    return {"state": "changed", "parts": parts, "versions": [a.get("version"), b.get("version")],
            "commits": [base["commit"], cur["commit"]],
            "unknown": ["connections: a passport doesn't record them"]}


def deployments(agent, signals, entries, start, end):
    found = [dict(signal_ref(s), version=(s.get("correlation") or {}).get("agentVersion"),
                  deployment=plain((s.get("correlation") or {}).get("deployment")))
             for s in signals if s["name"] == DEPLOYED and (s.get("correlation") or {}).get("agent") == agent
             and start <= when(s["observedAt"]) <= end]
    found += [dict(audit_ref(e), at=e.get("at"), rollback=plain(e.get("record")),
                   version=e["agent"]["version"] if count(e["agent"].get("version")) else None)
              for e in entries if e.get("kind") == "rollback" and isinstance(e.get("agent"), dict)
              and e["agent"].get("passport") == agent and "runId" not in e
              and when(e.get("at")) is not None and start <= when(e["at"]) <= end]
    return sorted(found, key=lambda d: str(d["at"]))


def runtime(agent, signals, end, period):
    """The agent's runs and tasks that ended in the period before end, by cohort."""
    mine = [u["span"] for u in health.units(signals, end - period, end)
            if (u["span"].get("correlation") or {}).get("agent") == agent]
    cohorts = {}
    for s in mine:
        c = s.get("correlation") or {}
        k = (plain(c["deployment"]) if "deployment" in c else None, plain(c["client"]) if "client" in c else None)
        group = cohorts.setdefault(k, {"deployment": k[0], "client": k[1], "units": 0, "failed": 0})
        group["units"] += 1
        group["failed"] += s["status"] == "error"
    return {"from": stamp(end - period), "to": stamp(end), "units": len(mine),
            "failed": sum(s["status"] == "error" for s in mine),
            "cohorts": sorted(cohorts.values(), key=lambda g: (str(g["deployment"]), str(g["client"]))),
            "traces": [s["trace"]["traceId"] for s in mine][-UNITS_SHOWN:]}


def evaluation_spans(signals, ids):
    """The spans an evaluation's own runs recorded, by the evaluation id they carry."""
    return [{"traceId": s["trace"]["traceId"], "evaluation": plain(s["correlation"]["evaluation"]),
             "name": plain(s["name"])}
            for s in signals if s["kind"] == "span" and (s.get("correlation") or {}).get("evaluation") in ids]


def compare(agent, row, evals, repo, signals, entries, period):
    """The passport's baseline against the agent's latest evaluation, and what lies between."""
    base_id = ((row.get("eval") or {}).get("baseline") or {}).get("result")
    base = next((e for e in evals if e["id"] == base_id), None)
    readable = [e for e in evals if e["status"] != "error"]
    cur = readable[-1] if readable else None
    out = {"baseline": base["source"] if base else {"source": "results", "id": base_id, "found": False},
           "current": cur["source"] if cur else None}
    if base_id is None:
        return dict(out, state="unknown", why="the passport names no baseline")
    if base is None or base["status"] == "error":
        return dict(out, state="unknown", why="the baseline's record isn't readable in the results files read")
    if base["status"] == "not-run":
        return dict(out, state="not compared", why=f"the baseline wasn't run: {base['why']}")
    if cur is None or cur is base or when(cur["at"]) <= when(base["at"]):
        return dict(out, state="no newer evaluation")
    if cur["status"] == "not-run":
        scored = [e for e in readable if e["status"] != "not-run" and key(e) == key(base)]
        return dict(out, state="not compared", why=f"the latest evaluation wasn't run: {cur['why']}",
                    lastScored=scored[-1]["source"] if scored and scored[-1] is not base else None)
    if key(cur) != key(base):
        a, b = base["rubric"], cur["rubric"]
        why = ("a rubric can't be verified, so the two aren't assumed comparable"
               if not (a["verified"] and b["verified"])
               else f"the rubric changed: suite {a['suite']} ({a['cases']} cases) then {b['suite']} "
               f"({b['cases']} cases)"
               + (", with another digest" if a["suiteSha256"] != b["suiteSha256"] else ""))
        return dict(out, state="not compared", why=why)
    qa, qb = base["dimensions"]["quality"], cur["dimensions"]["quality"]
    changed = (qa["met"], qa["of"]) != (qb["met"], qb["of"])
    out.update(state="changed" if changed else "unchanged", drift=cur["status"] == "drift",
               quality=[qa, qb], completion=[base["dimensions"]["completion"], cur["dimensions"]["completion"]],
               safety=[base["dimensions"]["safety"], cur["dimensions"]["safety"]])
    if changed or cur["status"] == "drift":
        start, end = when(base["at"]), when(cur["at"])
        out["between"] = {"pins": pins_between(agent, base, cur, repo),
                          "deployments": deployments(agent, signals, entries, start, end),
                          "runtime": {"baseline": runtime(agent, signals, start, period),
                                      "current": runtime(agent, signals, end, period)},
                          "evaluationSpans": evaluation_spans(signals, {base["id"], cur["id"]}),
                          "note": "linked by agent and time; none is asserted to be the cause"}
    return out


# ---- What people decided ------------------------------------------------------------------

MEANING = {("drift", "approved"): "a person's override: promotion goes on, and the score stands as recorded",
           ("drift", "denied"): "confirmed: promotion waits for a newer baseline",
           ("not-run", "approved"): "a person accepted that it wasn't run"}


def reviews(agent, items):
    """The trust evaluation's review items for the agent, as they stand. by and reason are
    never shown."""
    out = []
    for i in items:
        source = i["source"]
        if i["kind"] != "drift" or source.get("passport") != agent:
            continue
        finding = source.get("finding", "drift")  # an item with no finding predates findings: drift
        finding = finding if finding in FINDINGS else "(unreadable)"
        status = i["status"] if i["status"] in STATUSES else "(unreadable)"
        answer = i.get("answer") if isinstance(i.get("answer"), dict) else {}
        decision = answer.get("decision") if status == "answered" else None
        decision = decision if decision in DECISIONS or decision is None else "(unreadable)"
        if status == "open":
            meaning = "holds promotion until a person answers" if finding == "drift" else "waits on a person"
        else:
            # Drift items never expire on their own: one is closed so when it is asked about again.
            meaning = MEANING.get((finding, decision), {"expired": "replaced: it was asked about again",
                                                        "answered": f"answered: {decision or 'no decision'}"}
                                  .get(status, "a status that can't be read"))
        out.append({"item": plain(i["id"]), "finding": finding, "result": plain(source.get("result")),
                    "status": status, "decision": decision,
                    "at": answer.get("at") if when(answer.get("at")) else None, "meaning": meaning})
    return out


def agent_view(name, row, entries, repo, items, signals, audit, period):
    evals = sorted((evaluation(e, name, repo) for e in entries if e["eval"].get("passport") == name),
                   key=lambda e: str(e["at"]))
    decided = reviews(name, items)
    promotion = row.get("promotion") or {}
    held = {"state": promotion.get("state"), "refusals": len(promotion.get("refusals") or []),
            "why": "trust_eval's own words are in roster.py and lifecycle.py; they can quote an answer's reason"}
    return {"agent": name, "promotion": held, "evaluations": evals, "series": series(evals),
            "comparison": compare(name, row, evals, repo, signals, audit, period), "reviews": decided,
            "proposals": {"workflow": "#146", "candidates": [r["item"] for r in decided if r["decision"]],
                          "note": "a decided item is a candidate for #146's proposed eval cases; nothing here "
                                  "proposes a case, adds one to a suite or changes a pin, baseline or hold"},
            "health": "latency and run completion are health.py's; neither is quality"}


def build(scope_path, tenant, now=None, period="7d", repo=None, stale_days=lifecycle.STALE_DAYS):
    now = now or datetime.now(timezone.utc)
    stale_after = timedelta(days=stale_days)
    span = health.span_of(period)
    scope, repo, audit, signals, coverage = lifecycle.gather(scope_path, tenant, now, stale_after, repo)
    src = scope["sources"]
    entries, unreadable = read_results(src.get("results", []))
    items = lifecycle.roster().queue(src["queue"]) if "queue" in src else []
    agents = [agent_view(name, repo.rows[name], entries, repo, items, signals, audit, span)
              for name in scope["agents"]]
    coverage["evaluations"] = {"read": sum(len(a["evaluations"]) for a in agents), "unreadableLines": unreadable,
                               "note": "only the results files the scope gives are read; an agent with none "
                                       "reads no evaluation, never a pass"}
    coverage["runs"] = "this reads recorded evaluations only; it runs none and spends nothing"
    return {"tenant": tenant, "product": scope["product"], "computedAt": stamp(now), "period": period,
            "agents": agents, "coverage": coverage,
            "note": "a linked change is evidence beside the drift, not its cause"}


# ---- Text ---------------------------------------------------------------------------------

def score(e):
    if e is None:
        return "-"
    if e["status"] in ("error", "not-run"):
        return e["status"]
    q = e["dimensions"]["quality"]
    return f"{e['status']} {q['met']} of {q['of']}"


def table(out):
    head = ("agent", "promotion", "latest", "baseline", "comparison", "between", "reviews")
    lines = [head]
    for a in out["agents"]:
        evals = {e["id"]: e for e in a["evaluations"]}
        c = a["comparison"]
        latest = evals.get((c.get("current") or {}).get("id")) if c.get("current") else None
        base = evals.get(c["baseline"].get("id"))
        between = c.get("between")
        moved = "-" if not between else (", ".join(between["pins"].get("parts") or [])
                                         or between["pins"]["state"]) + f"; {len(between['deployments'])} deployed"
        waiting = sum(r["status"] == "open" for r in a["reviews"])
        replaced = sum(r["status"] == "expired" for r in a["reviews"])
        lines.append((a["agent"], a["promotion"]["state"] or "-", score(latest), score(base),
                      c["state"] + (" (drift)" if c.get("drift") else ""), moved,
                      f"{waiting} open, {len(a['reviews']) - waiting - replaced} decided"
                      + (f", {replaced} replaced" if replaced else "")))
    widths = [max(len(line[i]) for line in lines) for i in range(len(head))]
    text = ["  ".join(col.ljust(width) for col, width in zip(line, widths)).rstrip() for line in lines]
    return text + gaps(out["coverage"]) + [f"note  {out['note']}"]


def gaps(c):
    """What wasn't read, so nothing read never looks like nothing there."""
    lines = [f"coverage  {k} not given" for k in ("queue", "audit", "signals") if c.get(k) == "not given"]
    if not c.get("results"):
        lines.append("coverage  no results files given: no evaluation is read")
    if c["evaluations"]["unreadableLines"]:
        lines.append(f"coverage  {c['evaluations']['unreadableLines']} results lines can't be read")
    if isinstance(c.get("audit"), dict) and c["audit"]["unverified"]:
        lines.append(f"coverage  {c['audit']['unverified']} audit entries not read: their chain doesn't verify")
    return lines


def detail(a):
    p = a["promotion"]
    lines = [f"{a['agent']}  promotion {p['state'] or '-'}"
             + (f", {p['refusals']} refusals; why is in roster.py" if p["refusals"] else "")]
    for e in a["evaluations"][-RECENT:]:
        line = f"  eval       {e['id']}  {e['at']}  {score(e)}"
        if e["status"] not in ("error", "not-run"):
            q, d = e["dimensions"]["quality"], e["dimensions"]
            line += f" (95% {q['interval'][0]:.2f}-{q['interval'][1]:.2f})" if q["interval"] else ""
            line += f"; answered {d['completion']['answered']} of {d['completion']['of']}"
            line += (f"; critical missed {len(d['safety']['missed'])} of {d['safety']['critical']}"
                     if d["safety"]["state"] == "known" else "; safety unknown")
        lines.append(line + (f"; {e['why']}" if e.get("why") else ""))
    for s in a["series"]:
        r = s["rubric"]
        if r["verified"]:
            lines.append(f"  series     {r['suite']} ({r['cases']} cases): {s['scored']} scored, {s['trend']}")
    alone = sum(not s["rubric"]["verified"] for s in a["series"])
    if alone:
        lines.append(f"  series     {alone} with a rubric that can't be verified, each a series of its own")
    c = a["comparison"]
    current = (c.get("current") or {}).get("id")
    same = current == c["baseline"].get("id")
    lines.append("  compared   " + (f"the baseline, {current}, is the latest evaluation" if same
                                    else f"{c['baseline'].get('id')} then {current or '-'}: {c['state']}")
                 + (f", {c['why']}" if c.get("why") else "") + (" (drift)" if c.get("drift") else ""))
    b = c.get("between")
    if b:
        pins = b["pins"]
        lines.append("  pins       " + (", ".join(pins["parts"]) or "none differ" if pins["state"] == "changed"
                                        else pins["state"] + (f": {pins['why']}" if pins.get("why") else "")))
        for d in b["deployments"]:
            lines.append(f"  deployed   {d['at']}  version {d.get('version') or '-'}  ({d['source']})")
        for side in ("baseline", "current"):
            r = b["runtime"][side]
            groups = "; ".join(f"{g['deployment'] or '-'}/{g['client'] or '-'} {g['units']} ({g['failed']} failed)"
                               for g in r["cohorts"]) or "none"
            lines.append(f"  runs       before {side}: {r['units']} ({r['failed']} failed), "
                         f"by deployment/caller: {groups}")
        lines.append(f"  note       {b['note']}")
    for r in a["reviews"]:
        lines.append(f"  review     {r['item'][:len('sha256:') + 12]}  {r['finding']}  {r['status']}: {r['meaning']}")
    if a["proposals"]["candidates"]:
        lines.append(f"  #146       candidates: {len(a['proposals']['candidates'])}; none proposed or added here")
    return lines


def main(argv=None):
    ap = argparse.ArgumentParser(description="Evaluation drift beside runtime and change evidence, for one tenant. "
                                             "Read-only; computed when read; runs no evaluation.")
    sub = ap.add_subparsers(dest="command", required=True)
    commands = [sub.add_parser("list", help="One line per agent"), sub.add_parser("show", help="One agent in full")]
    commands[1].add_argument("agent")
    for c in commands:
        c.add_argument("--scope", required=True, help="The tenant's scope file")
        c.add_argument("--tenant", required=True, help="The opaque tenant to read for")
        c.add_argument("--period", default="7d", help="How far before each evaluation to read runs (default 7d)")
        c.add_argument("--json", action="store_true", help="Print JSON")
    args = ap.parse_args(argv)
    try:
        out = build(args.scope, args.tenant, period=args.period)
    except (ScopeError, CrossTenant, export.PolicyError) as err:
        sys.exit(str(err))
    if args.command == "show":
        found = [a for a in out["agents"] if a["agent"] == args.agent]
        if not found:
            sys.exit(f"{args.agent} isn't an agent in this tenant's scope")
        print(json.dumps(found[0], indent=2) if args.json else "\n".join(detail(found[0])))
    else:
        print(json.dumps(out, indent=2) if args.json else "\n".join(table(out)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
