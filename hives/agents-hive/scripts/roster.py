#!/usr/bin/env python3
"""Every agent in one view: its owner, the version it runs, its pins, its baseline, whether
its promotion would pass, what it spent this month against its ceiling and what is waiting
on a person (#143).

It reads the passports in passports/, the results files their baselines are recorded in,
the workflows-hive review queue's files and the audit log beside it, and any usage ledgers
it is given. It changes nothing, not even the queue: an approval past its expiry is shown
as overdue rather than expired, which only the engine does. It needs no credentials beyond
reading those files.

Whether promotion would pass is trust_eval.py's own rule, read from the same files, so it
answers as `trust_eval.py promotion` would. A hosted agent's spend is in the ledger on its
deployment's file share, which this doesn't reach; give a copy with --ledger. A ledger
entry names the passport it was spent under (#390), and every entry given is counted once:
for the listed passport it names; when it names none, for the agent whose own ledger it is
in (--ledger PERSONA=PATH, as each hosted server keeps its own); otherwise as
unattributed, never guessed. So a ledger several agents share, given as --ledger PATH, is
split by passport. A file may be given once. An agent's spend is unknown, never zero,
unless its own ledger is given or an entry for that month names it; so is a ceiling not
given, since a monthly ceiling is a deployment's setting, not the passport's, whose budget
is per run. Reading a product's pinned copy of its passports waits on #65.

Standard library only.

Usage:
  python3 scripts/roster.py list [--queue-dir DIR] [--audit PATH] [--results PATH ...]
                                 [--ledger [PERSONA=]PATH ...] [--ceiling PERSONA=USD ...]
                                 [--month YYYY-MM] [--json]
  python3 scripts/roster.py show PERSONA [same options]
"""
import argparse
import importlib.util
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

HIVE = Path(__file__).resolve().parent.parent
RECENT = 5  # evaluations shown for one agent


def load(path, name):
    """A script loaded by path, so it never shadows or is shadowed by another module."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


te = load(HIVE / "scripts" / "trust_eval.py", "trust_eval")
vp = te.vp
DEFAULT_QUEUE = te.engine.DEFAULT_STATE_DIR.parent / "queue"


class RosterError(Exception):
    """An option the roster can't read."""


def personas():
    return sorted(p.parent.name for p in (HIVE / "passports").glob("*/passport.json"))


def queue(path):
    """The review queue's items as they are on disk, oldest first. Unlike the engine's
    listing this never settles an item, so it writes nothing. A file that can't be read, or
    isn't an object with a source, id, kind, status and createdAt, is skipped."""
    items = []
    for f in sorted(Path(path).expanduser().glob("*.json")) if Path(path).expanduser().is_dir() else []:
        try:
            item = te.engine.Engine.read_item(f)
        except (OSError, ValueError, RecursionError):
            continue
        if isinstance(item, dict) and isinstance(item.get("source"), dict) \
                and all(isinstance(item.get(k), str) for k in ("id", "kind", "status", "createdAt")):
            items.append(item)
    return sorted(items, key=lambda i: str(i.get("createdAt")))


def spend(sources, month):
    """What the ledgers record for month (YYYY-MM): their dollars, and how many of their
    entries had none or were estimated rather than metered. sources are (path, keep) pairs,
    keep saying which entries count. Its dollars are None when there are entries for the
    month and none of them is priced: unknown, not zero."""
    found = {"usd": 0.0, "entries": 0, "unpriced": 0, "estimated": 0}
    for path, keep in sources:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict) and str(entry.get("at", "")).startswith(month) and keep(entry):
                count(found, entry)
    found["usd"] = None if found["entries"] and found["unpriced"] == found["entries"] else round(found["usd"], 6)
    return found


def count(found, entry):
    found["entries"] += 1
    usd = entry.get("usd")
    if isinstance(usd, (int, float)) and not isinstance(usd, bool):
        found["usd"] += usd
    else:
        found["unpriced"] += 1
    found["estimated"] += entry.get("basis") == "estimated"


def named(entry):
    """The passport a ledger entry names, or None when it names none (older entries)."""
    return entry.get("passport") if isinstance(entry.get("passport"), str) else None


def given(own, shared):
    """Every ledger given, with the agent it is the own ledger of, or None when shared."""
    return [(path, persona) for persona, path in own.items()] + [(path, None) for path in shared]


def ledgers_of(persona, own, shared):
    """The (path, keep) sources of one agent's spend: in every ledger, the entries that
    name it, and in its own, those that name no passport too."""
    return [(path, lambda e, owner=owner: named(e) == persona or (named(e) is None and owner == persona))
            for path, owner in given(own, shared)]


def unattributed(own, shared, month):
    """What the ledgers spent in month that is no listed agent's: entries in a shared ledger
    that name no passport, and entries anywhere that name one not listed. None with no
    ledger given."""
    if not own and not shared:
        return None
    known = set(personas())
    return {"month": month, **spend([(path, lambda e, owner=owner: named(e) not in known
                                      and not (named(e) is None and owner is not None))
                                     for path, owner in given(own, shared)], month),
            "read": [str(path) for path, _ in given(own, shared)]}


def pairs(values, what, convert):
    """PERSONA=VALUE options as a dict, each naming a passport there is, once."""
    known, found = set(personas()), {}
    for value in values:
        persona, sep, rest = value.partition("=")
        if not sep or persona not in known:
            raise RosterError(f"--{what} {value!r}: give PERSONA={what.upper()} for one of {', '.join(sorted(known))}")
        if persona in found:
            raise RosterError(f"--{what} {value!r}: {persona} is given more than once")
        try:
            found[persona] = convert(rest)
        except ValueError:
            raise RosterError(f"--{what} {value!r}: {rest!r} isn't a {what}")
    return found


def usd(text):
    value = float(text)
    if value < 0:
        raise ValueError(text)
    return value


def evaluations(persona, results):
    """The persona's recorded trust evaluations, oldest first, from the given results files."""
    found = []
    for path in results:
        if Path(path).is_file():
            found += [e for e in vp.read_results(Path(path)).values()
                      if (e.get("eval") or {}).get("passport") == persona]
    return sorted(found, key=lambda e: str(e.get("at")))


def refused_by(persona):
    """Why promotion refuses a passport it can't evaluate, invalid or with no eval, in
    trust_eval.py's own words."""
    try:
        te.passport(persona)
    except te.EvalError as err:
        return [str(err)]
    return []


def entry(persona, items, results, ledgers, shared, ceilings, month, now, audit, approvers):
    """One agent's row: everything the listing shows, from its passport and the files given."""
    path = HIVE / "passports" / persona / "passport.json"
    problems = vp.check(path)
    try:
        p = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        p = {}
    row = {"passport": persona, "version": p.get("version"), "owner": p.get("owner"),
           "capability": (p.get("contract") or {}).get("capability"), "valid": not problems,
           "problems": problems, "budget": p.get("budget")}
    try:
        row["pins"] = te.pins_digest(p)
        row["sha256"] = vp.digest(p)
    except (KeyError, TypeError):
        row["pins"] = row["sha256"] = None
    if problems:
        row["eval"], row["promotion"] = None, {"state": "invalid", "refusals": refused_by(persona)}
    elif "eval" not in p:
        row["eval"], row["promotion"] = None, {"state": "no eval", "refusals": refused_by(persona)}
    else:
        base = p["eval"]["baseline"]
        row["eval"] = {"suite": p["eval"]["suite"], "threshold": p["eval"]["threshold"],
                       "baseline": {"met": base["met"], "of": base["of"], "result": base["result"].split("#", 1)[1]}}
        refused = te.refusals(p, items, results, audit=audit, both=True, keys=approvers)
        row["promotion"] = {"state": "held" if refused else "passes", "refusals": refused}
        row["evaluations"] = [{"id": e["id"], "at": e.get("at"), "outcome": e.get("outcome"),
                               "pins": e["eval"].get("pins"), "commit": e["eval"].get("commit"),
                               "findings": e["eval"].get("findings") or [],
                               "runs": [{"met": r.get("met"), "of": r.get("of")} for r in e["eval"].get("runs") or []
                                        if isinstance(r, dict)]}
                              for e in evaluations(persona, [te.results_file(p), *results])]
    row["spend"] = {"month": month, "usd": None, "ceiling": ceilings.get(persona)}
    sources = ledgers_of(persona, ledgers, shared)
    if sources:
        found = spend(sources, month)
        if persona not in ledgers and not found["entries"]:
            found["usd"] = None  # no ledger of its own, and no entry that month names it: unknown, not zero
        # ledger is the agent's own; read is every ledger its entries were looked for in
        row["spend"].update(found, ledger=str(ledgers[persona]) if persona in ledgers else None,
                            read=[str(path) for path, _ in sources])
    row["open"] = [{"id": i["id"], "kind": i.get("kind"), "createdAt": i.get("createdAt"),
                    "expiresAt": i.get("expiresAt"), "finding": i["source"].get("finding"),
                    "runId": i["source"].get("runId"),
                    "overdue": bool(i.get("expiresAt")) and str(i["expiresAt"]) < now}
                   for i in items if i.get("status") == "open"
                   and ((i["agent"].get("passport") if isinstance(i.get("agent"), dict) else None) == persona or i["source"].get("passport") == persona)]
    return row


def roster(queue_dir=DEFAULT_QUEUE, results=(), ledgers=None, ceilings=None, month=None, now=None, shared=(),
           audit=None, approvers=None):
    """Every agent's row. ledgers are each agent's own, by persona, and shared the ledgers
    several agents share. now is a UTC datetime, by default the present; month defaults to
    its. audit is the log that backs the queue's answers, by default the one beside it, and
    approvers the keys they are signed with, by default the hive's."""
    audit = Path(audit or Path(queue_dir).parent / "audit.jsonl").expanduser()
    now = now or datetime.now(timezone.utc)
    month = month or now.strftime("%Y-%m")
    items = queue(queue_dir)
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    return [entry(persona, items, list(results), ledgers or {}, list(shared), ceilings or {}, month, stamp, audit,
                  approvers or te.engine.signed_answers.KEYS_FILE)
            for persona in personas()]


def money(s):
    notes = [f"{s[k]} {k}" for k in ("unpriced", "estimated") if s.get(k)]
    text = "unknown" if s["usd"] is None else f"${s['usd']:.2f}"
    if s["usd"] is not None:
        text += f" of ${s['ceiling']:.2f}" if s["ceiling"] is not None else ", no ceiling given"
    return text + (f" ({', '.join(notes)})" if notes else "")


def remainder(rest):
    """The line for what the ledgers spent that is no listed agent's."""
    usd = "unknown" if rest["usd"] is None else f"${rest['usd']:.2f}"
    n = rest["entries"]
    return f"unattributed: {usd} in {rest['month']}, {n} {'entry' if n == 1 else 'entries'}"


def short(digest):
    return digest[:len("sha256:") + 12] + "…" if digest else "-"


def table(rows):
    head = ("agent", "version", "owner", "pins", "baseline", "promotion", "spend", "open")
    lines = [head]
    for r in rows:
        base = r["eval"]["baseline"] if r["eval"] else None
        lines.append((r["passport"], f"v{r['version']}", str(r["owner"]), short(r["pins"]),
                      f"{base['met']} of {base['of']}" if base else "-", r["promotion"]["state"],
                      f"{money(r['spend'])} in {r['spend']['month']}", str(len(r["open"]))))
    widths = [max(len(line[i]) for line in lines) for i in range(len(head))]
    return ["  ".join(cell.ljust(w) for cell, w in zip(line, widths)).rstrip() for line in lines]


def detail(r):
    lines = [f"{r['passport']} v{r['version']}  owner {r['owner']}  capability {r['capability']}",
             f"  passport  {'sha256:' + r['sha256'] if r['sha256'] else '-'}", f"  pins      {r['pins'] or '-'}"]
    if r["budget"]:
        lines.append("  budget    per run " + ", ".join(f"{k} {v}" for k, v in sorted(r["budget"].items())))
    for problem in r["problems"]:
        lines.append(f"  invalid   {problem}")
    if r["eval"]:
        b = r["eval"]["baseline"]
        lines.append(f"  baseline  {b['met']} of {b['of']} ({b['result']}), threshold {r['eval']['threshold']}")
    lines.append(f"  promotion {r['promotion']['state']}")
    lines += [f"    {why}" for why in r["promotion"]["refusals"]]
    for e in (r.get("evaluations") or [])[-RECENT:]:
        scores = " then ".join(f"{run['met']} of {run['of']}" for run in e["runs"]) or "no runs"
        mark = "" if e["pins"] == r["pins"] else ", other pins"
        found = f", found {', '.join(e['findings'])}" if e["findings"] else ""
        lines.append(f"  eval      {e['id']}  {e['outcome']}  {scores}{found}{mark}")
    s = r["spend"]
    counted = f", {s['entries']} entries" if "entries" in s else ""
    lines.append(f"  spend     {money(s)} in {s['month']}{counted}")
    for i in r["open"]:
        what = i["finding"] or i["kind"]
        due = f", overdue since {i['expiresAt']}" if i["overdue"] else ""
        lines.append(f"  open      {i['id'][:len('sha256:') + 12]}  {what}  since {i['createdAt']}{due}")
    if not r["open"]:
        lines.append("  open      nothing waits on a person")
    return [te.engine.plain(line) for line in lines]  # an open item's text is whatever its file says


def main(argv=None):
    ap = argparse.ArgumentParser(description="Every agent's owner, version, pins, baseline, promotion, spend "
                                             "and open review items. Read-only.")
    sub = ap.add_subparsers(dest="command", required=True)
    commands = [sub.add_parser("list", help="One line per agent"),
                sub.add_parser("show", help="One agent in full")]
    commands[1].add_argument("persona")
    for c in commands:
        c.add_argument("--queue-dir", default=str(DEFAULT_QUEUE), help="The workflows-hive review queue")
        c.add_argument("--approvers", metavar="PATH",
                       help="The keys people sign answers with (default: this hive's approvers file)")
        c.add_argument("--audit", metavar="PATH",
                       help="The audit log that backs its answers (default: audit.jsonl beside the queue)")
        c.add_argument("--results", action="append", default=[], metavar="PATH",
                       help="Another results.jsonl whose evaluations count with the repo's; drift in either holds until "
                            "this queue has its answer")
        c.add_argument("--ledger", action="append", default=[], metavar="[PERSONA=]PATH",
                       help="One agent's usage ledger, or with no PERSONA one several agents share")
        c.add_argument("--ceiling", action="append", default=[], metavar="PERSONA=USD",
                       help="One agent's monthly ceiling, in USD")
        c.add_argument("--month", help="The month to sum spend for, YYYY-MM (default: this one, UTC)")
        c.add_argument("--json", action="store_true", help="Print JSON")
    args = ap.parse_args(argv)
    try:
        if args.month and not (len(args.month) == 7 and datetime.strptime(args.month, "%Y-%m")):
            raise ValueError
    except ValueError:
        sys.exit(f"--month {args.month!r}: give YYYY-MM")
    try:
        ledgers = pairs([v for v in args.ledger if "=" in v], "ledger", Path)
        shared = [Path(v) for v in args.ledger if "=" not in v]
        missing = [str(path) for path in [*ledgers.values(), *shared] if not path.is_file()]
        paths = [path.resolve() for path in [*ledgers.values(), *shared]]
        twice = sorted({path for path in paths if paths.count(path) > 1})
        if twice:
            raise RosterError(f"--ledger {twice[0]} is given more than once; give each ledger once")
        if missing:
            raise RosterError(f"no ledger at {missing[0]}")
        ceilings = pairs(args.ceiling, "ceiling", usd)
        if args.command == "show" and args.persona not in personas():
            raise RosterError(f"no passport at passports/{args.persona}/passport.json")
    except RosterError as err:
        sys.exit(str(err))
    rows = roster(args.queue_dir, args.results, ledgers, ceilings, args.month, shared=shared, audit=args.audit,
                  approvers=args.approvers)
    if args.command == "show":
        [row] = [r for r in rows if r["passport"] == args.persona]
        print(json.dumps(row, indent=2) if args.json else "\n".join(detail(row)))
        return 0
    rest = unattributed(ledgers, shared, rows[0]["spend"]["month"])
    if args.json:
        print(json.dumps({"agents": rows, "unattributed": rest}, indent=2))
    else:
        print("\n".join(table(rows) + ([remainder(rest)] if rest else [])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
