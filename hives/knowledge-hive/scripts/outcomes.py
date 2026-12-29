#!/usr/bin/env python3
"""Cost per accepted outcome (#142): what each agent and capability spent over a period,
how much of that work was accepted, and what one accepted outcome cost, from a usage
ledger, results files and the review queue.

A ledger entry is tied to the work it paid for by its join key, and each kind of work has
its own rule for acceptance (DESIGN.md, "Accepted outcomes and their cost"):

  eval  an entry's evaluation names a results.jsonl eval; each case its last run met is
        an accepted outcome, of the cases the suite has
  run   an entry's runId names a workflows-hive run; it is accepted when a result that
        passed names the run as evidence and no approval of the run in the queue was
        denied or expired. While a queue file can't be read, a run that would be accepted
        is awaiting instead, since that file may hold a denial of it
  task  an entry's taskId names an A2A task with no run, such as a hosted review; it is
        accepted when a result that passed names the task as evidence (for a review, the
        verdict stood), and not when one failed (a person overturned it)

An entry with evaluation is eval work whatever else it names, and one with a runId is run
work. Work whose outcome no record gives yet is awaiting one, and its spend is shown
apart, never counted as accepted or as waste. An entry with no join key is unattributed,
and shown. Cost per accepted outcome is the spend on work whose outcome is known, of
either kind, divided by the accepted outcomes; with none accepted it has no value.

Spend is the ledger's, in US dollars, as each entry recorded it (metered or estimated),
and an entry with no usd is unpriced and counted, never read as free: with some entries
unpriced, cost per accepted outcome is a lower bound and says so. An evaluation's own
recorded usd isn't added, so nothing is counted twice. Work that several agents spent on,
such as a run with a delegate, is counted for each, and the totals count it once. The
period bounds the spend; an outcome is read whenever it was recorded.

It reads its files and writes nothing. Standard library only.

Usage:
  python3 scripts/outcomes.py --ledger ledger.jsonl --results results.jsonl [--queue DIR]
                              [--month 2026-11 | --from 2026-11-01 --to 2026-11-30] [--json]
"""
import argparse
import json
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_audit  # noqa: E402

KINDS = ("eval", "run", "task")
# What the source of each kind of item the review queue knows must hold, and what a run's ID
# looks like: ITEM_SOURCE and RUN_ID in workflows-hive's run.py.
ITEM_SOURCE = {"approval": ("runId", "step"), "escalation": ("runId", "ask"), "drift": ("passport", "version"),
               "team": ("team", "version", "config", "use", "tenant"), "quality": ("quality", "version", "config", "use"),
               "package": ("package", "version", "config", "use", "scope", "audience")}
RUN_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
UNIT = {"eval": "evaluation", "run": "run", "task": "task"}  # a piece of work
OUTCOME = {"eval": "case", "run": "run", "task": "task"}  # one outcome of it


class ReportError(Exception):
    """An option or file the report can't read."""


def when(text):
    """A timezone-aware datetime from an ISO 8601 string, or None."""
    if not isinstance(text, str):
        return None
    try:
        t = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else None


def number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0


def lines(paths):
    """Each object in the JSON Lines files, and how many lines couldn't be read."""
    found, unread = [], 0
    for path in paths:
        try:
            text = Path(path).read_text(encoding="utf-8")
        except OSError as err:
            raise ReportError(f"{path} can't be read ({err.strerror or err})")
        for line in text.splitlines():
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                unread += 1
                continue
            if isinstance(obj, dict):
                found.append(obj)
            else:
                unread += 1
    return found, unread


def queue(path):
    """The review queue's items as they are on disk, read only and never settled (as
    agents-hive's roster.py reads it), and how many files may hold an approval that can't be
    read: which run it is of can't be told. An item whose source isn't its kind's is one, since
    it may be an approval whose kind was changed. A folder that can't be listed stops the report,
    as a ledger that can't be read does: what it holds would be missed."""
    items, unread = [], 0
    if not path:
        return items, unread
    folder = Path(os.path.expanduser(path))
    try:
        names = sorted(name for name in os.listdir(folder) if name.endswith(".json"))
    except OSError as err:
        raise ReportError(f"the queue folder {path} can't be listed ({err.strerror or err}); without --queue, "
                          "a run's approvals aren't read, and the report says so")
    for f in (folder / name for name in names):
        try:
            item = json.loads(check_audit.read_regular(f))
        except (OSError, ValueError, RecursionError):
            unread += 1
            continue
        item = item if isinstance(item, dict) else {}
        kind, source = item.get("kind"), item.get("source")
        needs = ITEM_SOURCE.get(kind) if isinstance(kind, str) else None
        sound = needs and isinstance(source, dict) and all(k in source for k in needs)
        if sound and "runId" in needs:
            sound = isinstance(source["runId"], str) and RUN_ID.fullmatch(source["runId"])
        whole = isinstance(item.get("status"), str)
        if not sound or (kind == "approval" and not whole):
            unread += 1
        elif whole:
            items.append(item)
    return items, unread


def key(e):
    """The work an entry paid for, as (kind, id), or None when it names none."""
    for kind, field in (("eval", "evaluation"), ("run", "runId"), ("task", "taskId")):
        if isinstance(e.get(field), str) and e[field]:
            return kind, e[field]
    return None


# ---- Outcomes ------------------------------------------------------------------------------

def outcomes(results, items):
    """What the results and the queue say each piece of work came to. When two results
    name the same run or task and neither supersedes the other, the later one stands."""
    superseded = {r.get("supersedes") for r in results if isinstance(r.get("supersedes"), str)}
    named = {"run": {}, "task": {}}
    evals = {}
    for r in results:
        if r.get("id") in superseded or r.get("outcome") not in ("passed", "failed", "partial"):
            continue
        for ev in r.get("evidence") or []:
            if isinstance(ev, dict) and ev.get("kind") in ("run", "task"):
                ref = ev.get("runId" if ev["kind"] == "run" else "taskId")
                if isinstance(ref, str):
                    named[ev["kind"]][ref] = {"outcome": r["outcome"], "result": r.get("id")}
        runs = (r.get("eval") or {}).get("runs") if isinstance(r.get("eval"), dict) else None
        if r.get("kind") == "eval" and isinstance(runs, list) and runs and isinstance(runs[-1], dict):
            last = runs[-1]
            if all(isinstance(last.get(k), int) and not isinstance(last.get(k), bool) and last[k] >= 0
                   for k in ("met", "of")):
                evals[r.get("id")] = {"met": last["met"], "of": last["of"], "result": r.get("id")}
    approvals = {}
    for i in items:
        if i.get("kind") == "approval" and isinstance(i["source"].get("runId"), str):
            answer = i.get("answer") if isinstance(i.get("answer"), dict) else {}
            approvals.setdefault(i["source"]["runId"], []).append(
                "open" if i["status"] == "open" else "expired" if i["status"] == "expired"
                else answer["decision"] if answer.get("decision") in ("approved", "denied", "cancelled") else "unreadable")
    return named, evals, approvals


def judge(kind, ref, named, evals, approvals, unread=0):
    """(outcomes known, accepted, why) for one piece of work; known is 0 while it awaits one.
    unread is how many queue files couldn't be read (queue)."""
    if kind == "eval":
        e = evals.get(ref)
        if e is None:
            return 0, 0, "its evaluation isn't in the results read"
        return e["of"], e["met"], f"{e['met']} of {e['of']} cases met"
    found = named[kind].get(ref)
    asked = approvals.get(ref, []) if kind == "run" else []
    if "open" in asked:
        return 0, 0, "an approval of it is still open"
    if kind == "run" and ({"denied", "expired"} & set(asked)):
        return 1, 0, "an approval of it was denied or expired"
    if "unreadable" in asked:  # it may be a denial
        return 0, 0, "an approval of it has an answer that can't be read"
    if found is None:
        return 0, 0, "no result names it yet"
    if found["outcome"] == "passed" and kind == "run" and unread:
        return 0, 0, "a queue file that can't be read may hold a denial of it"
    if found["outcome"] == "passed":
        return 1, 1, "a result that passed names it" + (" (the verdict stood)" if kind == "task" else "")
    return 1, 0, f"a result that {found['outcome']} names it" + (" (overturned)" if kind == "task" else "")


# ---- The report ----------------------------------------------------------------------------

def bucket():
    return {"usd": 0.0, "entries": 0, "unpriced": 0, "estimated": 0, "tokens": 0}


def add(b, e):
    b["entries"] += 1
    if number(e.get("usd")):
        b["usd"] += e["usd"]
    else:
        b["unpriced"] += 1
    b["estimated"] += e.get("basis") == "estimated"
    if isinstance(e.get("tokens"), int) and not isinstance(e.get("tokens"), bool):
        b["tokens"] += e["tokens"]


def done(b):
    """A bucket with its dollars rounded, or None when every entry in it is unpriced."""
    return dict(b, usd=None if b["entries"] and b["unpriced"] == b["entries"] else round(b["usd"], 6))


def summary(units, judged):
    """Spend, outcomes and cost per accepted outcome over some units of one kind."""
    known, waiting = bucket(), bucket()
    outcomes_known = accepted = 0
    for ref, entries in units.items():
        n, ok, _ = judged[ref]
        for e in entries:
            add(known if n else waiting, e)
        outcomes_known += n
        accepted += ok
    k = done(known)
    per = round(k["usd"] / accepted, 6) if accepted and k["usd"] is not None else None
    return {"units": len(units), "awaiting": sum(1 for ref in units if not judged[ref][0]),
            "outcomes": outcomes_known, "accepted": accepted, "spend": k, "awaitingSpend": done(waiting),
            "perAccepted": per, "perAcceptedAtLeast": per is not None and k["unpriced"] > 0}


def report(ledgers, results, queue_dir=None, start=None, end=None):
    entries, unread_ledger = lines(ledgers)
    found, unread_results = lines(results)
    items, unread_items = queue(queue_dir)
    named, evals, approvals = outcomes(found, items)
    kept, undated = [], 0
    for e in entries:
        t = when(e.get("at"))
        if t is None:
            undated += 1
        elif (start is None or t >= start) and (end is None or t < end):
            kept.append(e)
    groups, totals, judged = {}, {k: {} for k in KINDS}, {k: {} for k in KINDS}
    for e in kept:
        g = groups.setdefault((e.get("passport") if isinstance(e.get("passport"), str) else None,
                               e.get("capability") if isinstance(e.get("capability"), str) else None),
                              {"units": {k: {} for k in KINDS}, "unattributed": bucket()})
        k = key(e)
        if k is None:
            add(g["unattributed"], e)
            continue
        g["units"][k[0]].setdefault(k[1], []).append(e)
        totals[k[0]].setdefault(k[1], []).append(e)
        if k[1] not in judged[k[0]]:
            judged[k[0]][k[1]] = judge(k[0], k[1], named, evals, approvals, unread_items)
    seen = {}
    for g in groups.values():
        for kind in KINDS:
            for ref in g["units"][kind]:
                seen[(kind, ref)] = seen.get((kind, ref), 0) + 1
    rows = []
    for (agent, capability), g in sorted(groups.items(), key=lambda x: (str(x[0][0]), str(x[0][1]))):
        rows.append({"agent": agent, "capability": capability,
                     "work": {kind: summary(g["units"][kind], judged[kind]) for kind in KINDS if g["units"][kind]},
                     "unattributed": done(g["unattributed"]),
                     "shared": sum(1 for kind in KINDS for ref in g["units"][kind] if seen[(kind, ref)] > 1)})
    unattributed = bucket()
    for e in kept:
        if key(e) is None:
            add(unattributed, e)
    return {"from": start.strftime("%Y-%m-%dT%H:%M:%SZ") if start else None,
            "to": end.strftime("%Y-%m-%dT%H:%M:%SZ") if end else None, "currency": "USD", "rows": rows,
            "totals": {kind: summary(totals[kind], judged[kind]) for kind in KINDS if totals[kind]},
            "unattributed": done(unattributed),
            "work": [{"kind": kind, "id": ref, "outcomes": n, "accepted": ok, "why": why}
                     for kind in KINDS for ref, (n, ok, why) in sorted(judged[kind].items())],
            "coverage": {"ledgers": len(ledgers), "results": len(results),
                         "queue": "read" if queue_dir else "not given",
                         "unreadQueueFiles": unread_items,
                         "unreadLines": unread_ledger + unread_results, "undatedEntries": undated,
                         "note": "spend is the ledger's; an outcome is read only from the results and queue given"}}


# ---- Text ----------------------------------------------------------------------------------

def plural(n, word, many=None):
    return f"{n} {word if n == 1 else many or word + 's'}"


def money(b):
    if b["usd"] is None:
        return "unknown"
    notes = [f"{b[k]} {k}" for k in ("unpriced", "estimated") if b[k]]
    return f"${b['usd']:.4f}" + (f" ({', '.join(notes)})" if notes else "")


def per_accepted(s):
    """The figure, or None; with some spend unpriced it is a lower bound and says so."""
    if s["perAccepted"] is None:
        return None
    return ("at least " if s["perAcceptedAtLeast"] else "") + f"${s['perAccepted']:.4f}"


def table(out):
    head = ("agent", "capability", "work", "units", "accepted", "spend", "per accepted", "awaiting")
    lines_ = [head]
    for r in out["rows"]:
        for kind, s in r["work"].items():
            lines_.append((r["agent"] or "-", r["capability"] or "-", kind, plural(s["units"], UNIT[kind]),
                           f"{s['accepted']} of {plural(s['outcomes'], OUTCOME[kind])}", money(s["spend"]),
                           per_accepted(s) or "-",
                           f"{s['awaiting']}, {money(s['awaitingSpend'])}" if s["awaiting"] else "-"))
    widths = [max(len(line[i]) for line in lines_) for i in range(len(head))]
    text = ["  ".join(c.ljust(w) for c, w in zip(line, widths)).rstrip() for line in lines_]
    for r in out["rows"]:
        if r["unattributed"]["entries"]:
            text.append(f"unattributed  {r['agent'] or '-'}/{r['capability'] or '-'}: "
                        f"{money(r['unattributed'])} in "
                        f"{plural(r['unattributed']['entries'], 'entry', 'entries')} naming no work")
        if r["shared"]:
            text.append(f"shared  {r['agent'] or '-'}: {plural(r['shared'], 'piece', 'pieces')} of work other agents "
                        "also spent on, counted for each")
    for kind, s in out["totals"].items():
        per = ("no accepted outcome" if s["perAccepted"] is None
               else f"{per_accepted(s)} per accepted {OUTCOME[kind]}")
        waiting = f"; {s['awaiting']} awaiting an outcome, {money(s['awaitingSpend'])}" if s["awaiting"] else ""
        text.append(f"total  {kind}: {plural(s['units'], UNIT[kind])}, {s['accepted']} of "
                    f"{plural(s['outcomes'], OUTCOME[kind])} accepted, {money(s['spend'])} on those with an outcome, "
                    f"{per}{waiting}")
    if out["unattributed"]["entries"]:
        text.append(f"total  unattributed: {money(out['unattributed'])}")
    c = out["coverage"]
    if c["queue"] == "not given":
        text.append("coverage  queue not given: a run's open or denied approvals aren't read")
    if c["unreadQueueFiles"]:
        text.append(f"coverage  {plural(c['unreadQueueFiles'], 'queue file')} can't be read, so no run counts as "
                    "accepted: workflows-hive's review_queue.py list --all names what to fix")
    if c["unreadLines"] or c["undatedEntries"]:
        text.append(f"coverage  {c['unreadLines']} lines unread, {c['undatedEntries']} ledger entries undated")
    return text + [f"note  {c['note']}"]


def period(args, today):
    """The [start, end) the report covers, from --month or --from and --to (whole UTC days)."""
    def day(text, what):
        try:
            return datetime.combine(date.fromisoformat(text), datetime.min.time(), timezone.utc)
        except ValueError:
            raise ReportError(f"--{what} {text!r} isn't a date like 2026-11-30")
    if args.month and (args.start or args.end):
        raise ReportError("give --month, or --from and --to, not both")
    if args.start or args.end:
        start = day(args.start, "from") if args.start else None
        end = day(args.end, "to") + timedelta(days=1) if args.end else None
        return start, end
    month = args.month or today.strftime("%Y-%m")
    start = day(f"{month}-01", "month")
    return start, (start + timedelta(days=32)).replace(day=1)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Spend, accepted outcomes and cost per accepted outcome, per agent "
                                             "and capability. Read-only.")
    ap.add_argument("--ledger", action="append", required=True, metavar="PATH", help="A ledger.jsonl; repeat for more")
    ap.add_argument("--results", action="append", default=[], metavar="PATH", help="A results.jsonl; repeat for more")
    ap.add_argument("--queue", metavar="DIR", help="The workflows-hive review queue, for a run's approvals")
    ap.add_argument("--month", help="The month to report, YYYY-MM (default: this month, in UTC)")
    ap.add_argument("--from", dest="start", help="The first day to report, YYYY-MM-DD")
    ap.add_argument("--to", dest="end", help="The last day to report, YYYY-MM-DD")
    ap.add_argument("--json", action="store_true", help="Print JSON")
    args = ap.parse_args(argv)
    try:
        start, end = period(args, datetime.now(timezone.utc))
        out = report(args.ledger, args.results, args.queue, start, end)
    except ReportError as err:
        sys.exit(str(err))
    print(json.dumps(out, indent=2) if args.json else "\n".join(table(out)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
