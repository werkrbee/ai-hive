#!/usr/bin/env python3
"""Each agent's ownership and lifecycle evidence, for one tenant (#377): who owns it, what
it is for, what it declares, what was observed of it, which lifecycle states its records
show, and what changed that needs a person's review.

It is a projection, computed each time it is read and never written: every value names the
record it came from, and a check or a gate never reads it. The agents are agents-hive's
listing (#143, roster.py), never listed again here. The evidence is what one tenant's scope
file declares: the review queue, results files, audit logs and local signal folder of that
tenant, and the adapters whose imported signals it approves. It changes nothing: it creates
no review item, assigns no owner and grants, deploys or retires nothing.

A state is shown only beside a record that shows it. Deployed needs a deployment record (a
`io.werkrbee.change.deployed` signal, or an audit log rollback), never a passport alone;
retired needs a `io.werkrbee.agent.retired` signal, never missing telemetry; approved needs
a passed trust evaluation that promotion accepts, never a trace. Sources that disagree are
both shown, as a conflict, and neither is picked.

Access is the files': this reads only what whoever runs it can read. On top of that it is
scoped. The tenant asked for must be the one the scope file declares, a signal of another
tenant refuses the read (CrossTenant), and a product's own passports wait on #65, so only
this repository's are read. Identifiers are the owners' opaque ones; the audit log's `by`,
a person, is never shown.

Standard library only.

Usage:
  python3 scripts/lifecycle.py list --scope FILE --tenant T [--stale-after DAYS] [--json]
  python3 scripts/lifecycle.py show AGENT --scope FILE --tenant T [--stale-after DAYS] [--json]

A scope file:
  {"tenant": "tenant-a", "product": "ai-hive", "agents": ["barry", "patricia"],
   "sources": {"queue": "queue", "results": ["results.jsonl"], "audit": ["audit.jsonl"],
               "signals": "signals"},
   "adapters": ["other-harness"]}
Paths are from the scope file's folder. agents defaults to every listed agent; a source not
given is not read, and the coverage says so. A scope may also give clients, the caller IDs
whose evidence a caller may read; health.py honours it, and this refuses it, since the audit
log names no caller.
"""
import argparse
import importlib.util
import json
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
AGENTS = REPO / "hives" / "agents-hive"
PRODUCT = "ai-hive"  # the one product whose passports this reads until #65
STALE_DAYS = 7
RECENT = 5  # decisions shown for one agent in text
DECISIONS = ("approval.answered", "escalation.answered", "drift.answered", "drift", "eval.ran", "eval.flagged",
             "rollback")
COMPARED = {"purpose": lambda p: p.get("contract"), "tools": lambda p: sorted(p.get("delegates") or []),
            "model": lambda p: (p.get("pins") or {}).get("model"),
            "policy": lambda p: [p.get("policy"), (p.get("pins") or {}).get("policy")],
            "permissions": lambda p: p.get("permissions")}


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


export = load(HERE / "export.py", "observability_export")
check_signals = export.check_signals
CrossTenant = check_signals.CrossTenant
check_audit = load(REPO / "hives" / "knowledge-hive" / "scripts" / "check_audit.py", "check_audit")


def roster():
    """agents-hive's listing (#143), loaded when it is needed."""
    return load(AGENTS / "scripts" / "roster.py", "roster")


class ScopeError(Exception):
    """A scope that can't be read, or a read it doesn't allow."""


def stamp(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def when(text):
    """A record's time as a UTC datetime, or None when it has none that reads."""
    try:
        t = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t.replace(tzinfo=timezone.utc) if t.tzinfo is None else t.astimezone(timezone.utc)


# ---- The scope and its sources ------------------------------------------------------------

def read_scope(path, tenant, listed):
    """The scope file at path, checked, for tenant. listed is every agent the listing has."""
    path = Path(path)
    try:
        scope = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        raise ScopeError(f"the scope file can't be read: {type(err).__name__}")
    if not isinstance(scope, dict) or not isinstance(scope.get("tenant"), str):
        raise ScopeError("a scope file is an object naming its tenant")
    export.folder(scope["tenant"])  # an opaque ID, or PolicyError
    if scope["tenant"] != tenant:
        raise ScopeError(f"denied: this scope is for another tenant, not {tenant}")
    if scope.get("product", PRODUCT) != PRODUCT:
        raise ScopeError(f"a product's own passports wait on #65; this reads {PRODUCT}'s only")
    agents = scope.get("agents", listed)
    if not isinstance(agents, list) or not all(isinstance(a, str) for a in agents):
        raise ScopeError("agents is a list of passport names")
    unknown = sorted(set(agents) - set(listed))
    if unknown:
        raise ScopeError(f"agents names {unknown[0]}, which has no passport in the listing")
    adapters = scope.get("adapters", [])
    if not isinstance(adapters, list) or not all(isinstance(a, str) and export.ADAPTER.fullmatch(a)
                                                 for a in adapters):
        raise ScopeError("adapters is a list of adapter names, such as other-harness")
    sources, base = scope.get("sources", {}), path.parent
    if not isinstance(sources, dict) or set(sources) - {"queue", "results", "audit", "signals"}:
        raise ScopeError("sources may give queue, results, audit and signals, nothing else")
    paths = {}
    for key in ("queue", "signals"):
        if key in sources:
            if not isinstance(sources[key], str):
                raise ScopeError(f"sources.{key} is one folder")
            paths[key] = base / sources[key]
    for key in ("results", "audit"):
        if key in sources:
            if not isinstance(sources[key], list) or not all(isinstance(v, str) for v in sources[key]):
                raise ScopeError(f"sources.{key} is a list of files")
            paths[key] = [base / v for v in sources[key]]
            missing = [v for v, p in zip(sources[key], paths[key]) if not p.is_file()]
            if missing:
                raise ScopeError(f"sources.{key}: no file at {missing[0]}")
    clients = scope.get("clients")
    if clients is not None and not (isinstance(clients, list) and clients
                                    and all(isinstance(c, str) and c for c in clients)):
        raise ScopeError("clients, when given, is a list of the caller IDs whose evidence may be read")
    return {"tenant": tenant, "product": PRODUCT, "agents": sorted(agents), "adapters": sorted(adapters),
            "sources": paths, "clients": clients}


def read_audit(paths):
    """The entries of each audit log whose chain verifies, and what was left unread. An
    entry after the first break in a chain is suspect, so it is counted, never read."""
    entries, report = [], {"logs": len(paths), "verified": 0, "unverified": 0, "problems": []}
    for n, path in enumerate(paths, 1):
        text = path.read_text(encoding="utf-8")
        problems, chain = check_audit.check_text(text, f"audit log {n}")
        for line in text.splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if isinstance(e, dict) and chain.get(e.get("seq")) == e.get("hash"):
                entries.append(dict(e, log=n))
                report["verified"] += 1
            else:
                report["unverified"] += 1
        report["problems"] += problems[:1]
    return entries, report


def read_signals(folder, tenant, adapters, now, stale_after):
    """One tenant's signals from its local folder: those from its own producers and from
    the adapters it approves. Another adapter's are counted and not read. A signal of
    another tenant refuses the read (CrossTenant)."""
    signals, report = export.read(folder, tenant)
    kept, imported, refused = [], {}, {}
    for s in signals:
        adapter = s["source"].get("adapter")
        if adapter is None:
            kept.append(s)
        elif adapter in adapters:
            kept.append(s)
            newest = imported.setdefault(adapter, {"signals": 0, "newest": None})
            newest["signals"] += 1
            newest["newest"] = max(filter(None, [newest["newest"], s["observedAt"]]))
        else:
            refused[adapter] = refused.get(adapter, 0) + 1
    for adapter in adapters:
        entry = imported.setdefault(adapter, {"signals": 0, "newest": None})
        t = when(entry["newest"])
        entry["state"] = "unknown" if t is None else "stale" if now - t > stale_after else "fresh"
    return kept, dict(report, imported=imported, unapproved=refused)


def committed(relpath):
    """When the file was first committed, by git, or None when git can't say."""
    try:
        out = subprocess.run(["git", "-C", str(REPO), "log", "--diff-filter=A", "--format=%cI", "--", relpath],
                             capture_output=True, text=True, timeout=10, check=True).stdout.split()
    except (OSError, subprocess.SubprocessError):
        return None
    t = when(out[-1]) if out else None
    return stamp(t) if t else None


def at_commit(commit, relpath):
    """The JSON file as it was at commit, by git, or None when it can't be read."""
    if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{7,40}", commit):
        return None
    try:
        out = subprocess.run(["git", "-C", str(REPO), "show", f"{commit}:{relpath}"],
                             capture_output=True, text=True, timeout=10, check=True).stdout
        return json.loads(out)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


class Repo:
    """What the projection reads from this repository: the listing, each passport and its
    contract, and a passport's history. A test gives its own."""

    def __init__(self, queue=None, results=(), now=None, audit=()):
        # No queue given is none read: never the engine's default queue, which the scope didn't
        # declare. The same goes for the audit log that backs its answers: the one beside it, or
        # the only one given.
        log = next((a for a in audit if queue and Path(a).parent == Path(queue).parent),
                   audit[0] if len(audit) == 1 else HERE / "no-audit")
        self.rows = {row["passport"]: row
                     for row in roster().roster(queue or HERE / "no-queue", results, now=now, audit=log)}

    def passport(self, name):
        try:
            return json.loads((AGENTS / "passports" / name / "passport.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def purpose(self, capability):
        try:
            path = AGENTS / "contracts" / str(capability) / "contract.json"
            return json.loads(path.read_text(encoding="utf-8")).get("description")
        except (OSError, ValueError):
            return None

    def card(self, name):
        return (AGENTS / "cards" / name / "card.json").is_file()

    def proposed_at(self, name):
        return committed(f"hives/agents-hive/passports/{name}/passport.json")

    def pins(self, p):
        try:
            return roster().te.pins_digest(p)
        except (KeyError, TypeError):
            return None

    def passport_at(self, name, commit):
        return at_commit(commit, f"hives/agents-hive/passports/{name}/passport.json")

    def suite_at(self, relpath, commit):
        return at_commit(commit, relpath)


# ---- The projection -----------------------------------------------------------------------

def audit_ref(e):
    return {"source": "audit", "log": e["log"], "seq": e["seq"], "hash": e["hash"]}


def signal_ref(s):
    ref = {"source": "signal", "name": s["name"], "producer": s["source"]["producer"], "at": s["observedAt"]}
    if s["source"].get("adapter"):
        ref["adapter"] = s["source"]["adapter"]
    return ref


def evidence(state, at, source, **more):
    return {"state": state, "at": at, "source": source, **more}


def flag(name, detail, refs=()):
    return {"flag": name, "detail": detail, "evidence": list(refs)}


def runs_of(entries):
    """Each run's agent, from the audit entries that name one."""
    return {e["runId"]: e["agent"]["passport"] for e in entries
            if isinstance(e.get("agent"), dict) and isinstance(e.get("runId"), str)
            and isinstance(e["agent"].get("passport"), str)}


def agent_of(e, runs):
    a = e.get("agent")
    if isinstance(a, dict) and isinstance(a.get("passport"), str):
        return a["passport"]
    return runs.get(e.get("runId"))


def project(scope, repo, entries, signals, now, stale_after, coverage):
    """The projection for scope's agents, from the repository's records and the evidence."""
    runs = runs_of(entries)
    by_agent = {}

    def seen(name):  # its own evidence, and the delegations that name it as the delegate
        return by_agent.setdefault(name, {"audit": [], "signals": [], "named": []})
    for e in entries:
        seen(agent_of(e, runs))["audit"].append(e)
        if e.get("kind") == "delegation" and isinstance((e.get("delegate") or {}).get("passport"), str):
            seen(e["delegate"]["passport"])["named"].append(e)
    for s in signals:
        seen((s.get("correlation") or {}).get("agent"))["signals"].append(s)
    agents = [one(name, repo, seen(name), coverage, now, stale_after) for name in scope["agents"]]
    unlisted = []
    for name in sorted(n for n in by_agent if n is not None and n not in scope["agents"]):
        found = by_agent[name]
        times = [e.get("at") for e in found["audit"] + found["named"]] + [s["observedAt"] for s in found["signals"]]
        why = ("listed, but not declared for this tenant" if name in repo.rows
               else "no passport in the listing, so no owner")
        unlisted.append({"agent": name, "why": why, "firstSeen": min(filter(None, times), default=None),
                         "lastSeen": max(filter(None, times), default=None),
                         "evidence": [audit_ref(e) for e in found["audit"] + found["named"]][:RECENT]
                         + [signal_ref(s) for s in found["signals"]][:RECENT]})
    return {"tenant": scope["tenant"], "product": scope["product"], "computedAt": stamp(now),
            "agents": agents, "unlisted": unlisted, "coverage": coverage}


def one(name, repo, seen, coverage, now, stale_after):
    """One agent's row."""
    row, p = repo.rows[name], repo.passport(name)
    states, flags, unknown = [], [], []
    owner = row.get("owner") if isinstance(row.get("owner"), str) and row["owner"].strip() else None
    if owner is None:
        flags.append(flag("ownerless", "the passport names no accountable owner",
                          [{"source": "passport", "agent": name}]))
    states.append(evidence("proposed", repo.proposed_at(name), {"source": "passport", "agent": name},
                           version=row.get("version")))
    evals = row.get("evaluations") or []
    if row.get("eval"):
        base = next((e for e in evals if e["id"] == row["eval"]["baseline"]["result"]), None)
        states.append(evidence("onboarded", base and base["at"], {"source": "results",
                                                                  "id": row["eval"]["baseline"]["result"]}))
    else:
        flags.append(flag("missing-eval", "no trust evaluation is recorded for it, so promotion refuses it",
                          [{"source": "trust_eval", "refusals": row["promotion"]["refusals"]}]))
    passed = [e for e in evals if e["outcome"] == "passed"]
    current = [e for e in passed if e["pins"] == row.get("pins")]
    if row["promotion"]["state"] == "passes" and current:
        states.append(evidence("approved", current[-1]["at"], {"source": "results", "id": current[-1]["id"]}))
    if row["promotion"]["state"] in ("held", "invalid"):
        states.append(evidence("blocked", stamp(now), {"source": "trust_eval", "computed": True},
                               refusals=row["promotion"]["refusals"]))
    for item in row.get("open") or []:
        states.append(evidence("review-due", item["createdAt"], {"source": "queue", "item": item["id"]},
                               overdue=item["overdue"]))

    deployed, retired = [], []
    for s in seen["signals"]:
        c = s.get("correlation") or {}
        if s["name"] == "io.werkrbee.change.deployed":
            deployed.append(evidence("deployed", s["observedAt"], signal_ref(s), version=c.get("agentVersion"),
                                     deployment=c.get("deployment"), change=c.get("change")))
        elif s["name"] == "io.werkrbee.agent.retired":
            retired.append(evidence("retired", s["observedAt"], signal_ref(s), version=c.get("agentVersion")))
    for e in seen["audit"]:
        if e.get("kind") == "rollback" and isinstance(e.get("agent"), dict) and "runId" not in e:
            deployed.append(evidence("deployed", e.get("at"), audit_ref(e), version=e["agent"].get("version"),
                                     rollback=e.get("record")))
    deployed.sort(key=lambda x: str(x["at"]))
    retired.sort(key=lambda x: str(x["at"]))
    if deployed:
        states.append(deployed[-1])
    else:
        unknown.append({"state": "deployed", "why": "no deployment record was read; a passport alone never shows it"})
    if retired:
        states.append(retired[-1])

    activity = sorted([(str(e.get("at")), audit_ref(e)) for e in seen["audit"]]
                      + [(s["observedAt"], signal_ref(s)) for s in seen["signals"]
                         if s["name"] != "io.werkrbee.agent.retired"], key=lambda x: x[0])
    if retired and activity and activity[-1][0] > str(retired[-1]["at"]):
        flags.append(flag("conflict", f"retired at {retired[-1]['at']}, but seen after it, at {activity[-1][0]}; "
                                      "both are shown and neither is picked",
                          [retired[-1]["source"], activity[-1][1]]))
    newer = sorted({v for v in [x.get("version") for x in deployed + retired]
                    + [(s.get("correlation") or {}).get("agentVersion") for s in seen["signals"]]
                    + [(e.get("agent") or {}).get("version") for e in seen["audit"] if agent_of(e, {}) == name]
                    if isinstance(v, int) and isinstance(row.get("version"), int) and v > row["version"]})
    if newer:
        flags.append(flag("conflict", f"evidence names version {newer[-1]}, but the listing has "
                                      f"version {row.get('version')}"))
    last = deployed[-1].get("version") if deployed else None
    if isinstance(last, int) and last < (row.get("version") or 0):
        flags.append(flag("version-differs", f"the listing has version {row.get('version')}; the last deployment "
                                              f"record is of version {deployed[-1]['version']}",
                          [deployed[-1]["source"]]))

    # Declared, then observed: an observation is evidence, never a grant or a proof.
    perms = p.get("permissions") or {}
    declared = set(perms.get("granted") or []) | set(perms.get("approval") or [])
    actions = {}
    for e in seen["audit"]:
        if e.get("kind") == "step.decided" and isinstance(e.get("action"), str):
            a = actions.setdefault(e["action"], {"allowed": 0, "paused": 0, "denied": 0, "lastAt": None})
            if e.get("decision") in a:
                a[e["decision"]] += 1
            a["lastAt"] = max(filter(None, [a["lastAt"], e.get("at")]))
            if e.get("decision") == "allowed" and (e["action"] not in declared
                                                   or e["action"] in (perms.get("never") or [])):
                flags.append(flag("undeclared-action", f"{e['action']} was allowed, but the passport doesn't "
                                                       "declare it", [audit_ref(e)]))
    delegations = {}
    for e in seen["audit"]:
        d = (e.get("delegate") or {}).get("passport") if e.get("kind") == "delegation" else None
        if isinstance(d, str):
            delegations[d] = delegations.get(d, 0) + 1
            if d not in (p.get("delegates") or []):
                flags.append(flag("unapproved-connection", f"delegated to {d}, which the passport doesn't name",
                                  [audit_ref(e)]))
    clients = sorted({(s.get("correlation") or {}).get("client") for s in seen["signals"]} - {None})

    approval = passed[-1] if passed else None
    if approval:
        then = repo.passport_at(name, approval.get("commit"))
        if then is None or repo.pins(then) != approval.get("pins"):
            # The commit an evaluation names is only the passport it evaluated when its pins match.
            unknown.append({"state": "changed", "why": f"the passport {approval['id']} evaluated can't be read: "
                                                      "its commit is unreadable or pins something else"})
        else:
            changed = [field for field, get in COMPARED.items() if get(then) != get(p)]
            if changed:
                flags.append(flag("changed-since-approval", f"{', '.join(changed)} changed since {approval['id']}; "
                                                            "a person reviews it before it is promoted",
                                  [{"source": "results", "id": approval["id"]}, {"source": "passport", "agent": name}]))

    times = [when(e.get("at")) for e in seen["audit"]] + [when(s["observedAt"]) for s in seen["signals"]]
    newest = max(filter(None, times), default=None)
    fresh = "unknown" if newest is None else "stale" if now - newest > stale_after else "fresh"
    if fresh == "stale":
        flags.append(flag("stale", f"its newest evidence is from {stamp(newest)}"))
    read = coverage.get("signals") if isinstance(coverage.get("signals"), dict) else {}
    for adapter, info in read.get("imported", {}).items():
        if info["state"] == "stale" and any(s["source"].get("adapter") == adapter for s in seen["signals"]):
            flags.append(flag("stale-import", f"the {adapter} import's newest signal is from {info['newest']}"))

    for f in flags:  # a person raises a review through the queue; this only points at what is open
        f["review"] = [i["id"] for i in row.get("open") or []]
    order = ["proposed", "onboarded", "approved", "deployed", "review-due", "blocked", "retired"]
    states.sort(key=lambda s: (order.index(s["state"]), str(s["at"])))
    return {
        "agent": name, "version": row.get("version"),
        "owner": {"reference": owner, "source": "passport"},
        "purpose": {"text": repo.purpose(row.get("capability")), "capability": row.get("capability"),
                    "source": "contract"},
        "pins": row.get("pins"), "sha256": row.get("sha256"),
        "promotion": row["promotion"]["state"], "open": len(row.get("open") or []),
        "declared": {"permissions": perms, "delegates": p.get("delegates") or [], "policy": p.get("policy"),
                     "model": (p.get("pins") or {}).get("model"), "card": repo.card(name)},
        "observed": {"actions": actions, "delegations": delegations, "clients": clients,
                     "deployments": sorted({d["deployment"] for d in deployed if d.get("deployment")})},
        "effective": "not verified: no source of verified effective access is read",
        "states": states, "unknown": unknown, "freshness": fresh, "flags": flags,
        "decisions": [{"kind": e["kind"], "at": e.get("at"), **audit_ref(e),
                       **{k: e[k] for k in ("item", "decision", "result", "via") if k in e}}
                      for e in seen["audit"] if e.get("kind") in DECISIONS],
    }


def build(scope_path, tenant, now=None, stale_days=STALE_DAYS, repo=None):
    """Read the scope and its sources, and project them."""
    now = now or datetime.now(timezone.utc)
    stale_after = timedelta(days=stale_days)
    scope, repo, entries, signals, coverage = gather(scope_path, tenant, now, stale_after, repo)
    out = project(scope, repo, entries, signals, now, stale_after, coverage)
    coverage["noRuntimeEvidence"] = [a["agent"] for a in out["agents"] if a["freshness"] == "unknown"]
    return out


def gather(scope_path, tenant, now, stale_after, repo=None):
    """The scope, the repository's records and the evidence it declares, with what was read."""
    listed = sorted(repo.rows) if repo else roster().personas()
    scope = read_scope(scope_path, tenant, listed)
    if scope["clients"] is not None:
        raise ScopeError("a scope limited to callers reads health.py only: the audit log names no caller, so this "
                         "view can't be limited to one")
    src = scope["sources"]
    repo = repo or Repo(src.get("queue"), src.get("results", []), now, src.get("audit", []))
    coverage = {"passports": len(scope["agents"]), "productFiles": "pending #65: only this repository's passports",
                "queue": "read" if "queue" in src else "not given",
                "results": len(src.get("results", [])),
                "discovery": "only agents in the listing or named in the evidence read are shown; "
                             "nothing here discovers agents elsewhere"}
    entries = []
    if "audit" in src:
        entries, coverage["audit"] = read_audit(src["audit"])
    else:
        coverage["audit"] = "not given"
    signals = []
    if "signals" in src:
        signals, coverage["signals"] = read_signals(src["signals"], tenant, scope["adapters"], now, stale_after)
    else:
        coverage["signals"] = "not given"
    return scope, repo, entries, signals, coverage


# ---- Text ---------------------------------------------------------------------------------

def table(out):
    head = ("agent", "version", "owner", "states", "freshness", "flags")
    lines = [head]
    for a in out["agents"]:
        names = list(dict.fromkeys(s["state"] for s in a["states"]))
        lines.append((a["agent"], f"v{a['version']}", a["owner"]["reference"] or "none", ", ".join(names),
                      a["freshness"], ", ".join(f["flag"] for f in a["flags"]) or "-"))
    widths = [max(len(line[i]) for line in lines) for i in range(len(head))]
    text = ["  ".join(c.ljust(w) for c, w in zip(line, widths)).rstrip() for line in lines]
    text += [f"unlisted  {u['agent']}: {u['why']}, last seen {u['lastSeen']}" for u in out["unlisted"]]
    return text + gaps(out["coverage"])


def gaps(c):
    lines = [f"coverage  {k} not given" for k in ("queue", "audit", "signals") if c.get(k) == "not given"]
    if isinstance(c.get("audit"), dict) and c["audit"]["unverified"]:
        lines.append(f"coverage  {c['audit']['unverified']} audit entries not read: {c['audit']['problems'][0]}")
    read = c["signals"] if isinstance(c.get("signals"), dict) else {}
    for adapter, info in read.get("imported", {}).items():
        n = info["signals"]
        lines.append(f"coverage  import {adapter}: {n} {'signal' if n == 1 else 'signals'}, {info['state']}")
    for adapter, n in read.get("unapproved", {}).items():
        lines.append(f"coverage  import {adapter}: {n} signals not read, not approved by the scope")
    if c.get("noRuntimeEvidence"):
        lines.append(f"coverage  no runtime evidence for {', '.join(c['noRuntimeEvidence'])}: unknown, never healthy")
    return lines + [f"coverage  {c['productFiles']}", f"coverage  {c['discovery']}"]


def where(ref):
    if ref["source"] == "audit":
        return f"audit log {ref['log']} entry {ref['seq']}"
    if ref["source"] == "signal":
        return f"{ref['name']} from {ref.get('adapter') or ref['producer']}"
    if ref["source"] == "queue":
        return f"review item {ref['item'][:len('sha256:') + 12]}"
    text = " ".join(str(v) for k, v in ref.items() if k != "computed")
    return text + (" (computed when read)" if ref.get("computed") else "")


def detail(a):
    lines = [f"{a['agent']} v{a['version']}  owner {a['owner']['reference'] or 'none'}  "
             f"capability {a['purpose']['capability']}",
             f"  purpose   {a['purpose']['text'] or 'unknown'}",
             f"  declared  {', '.join(a['declared']['permissions'].get('granted') or []) or 'nothing granted'}; "
             f"approval for {', '.join(a['declared']['permissions'].get('approval') or []) or 'nothing'}",
             f"  observed  " + (", ".join(f"{k} {v['allowed']} allowed, {v['paused']} paused, {v['denied']} denied"
                                         for k, v in sorted(a["observed"]["actions"].items())) or "no actions read"),
             f"  effective {a['effective']}"]
    for s in a["states"]:
        lines.append(f"  {s['state']:<9} {s['at'] or 'time unknown'}  {where(s['source'])}")
    for u in a["unknown"]:
        lines.append(f"  unknown   {u['state']}: {u['why']}")
    lines.append(f"  freshness {a['freshness']}")
    for f in a["flags"]:
        review = f"; open review {', '.join(i[:len('sha256:') + 12] for i in f['review'])}" if f["review"] else ""
        lines.append(f"  flag      {f['flag']}: {f['detail']}{review}")
    for d in a["decisions"][-RECENT:]:
        lines.append(f"  decision  {d['kind']} {d.get('decision', '')}  {d['at']}  "
                     f"audit log {d['log']} entry {d['seq']}")
    plain = roster().te.engine.plain
    return [plain(line) for line in lines]  # an open item's text is whatever its file says


def main(argv=None):
    ap = argparse.ArgumentParser(description="Each agent's ownership and lifecycle evidence, for one tenant. "
                                             "Read-only; computed when read.")
    sub = ap.add_subparsers(dest="command", required=True)
    commands = [sub.add_parser("list", help="One line per agent"), sub.add_parser("show", help="One agent in full")]
    commands[1].add_argument("agent")
    for c in commands:
        c.add_argument("--scope", required=True, help="The tenant's scope file")
        c.add_argument("--tenant", required=True, help="The opaque tenant to read for")
        c.add_argument("--stale-after", type=float, default=STALE_DAYS, metavar="DAYS",
                       help=f"Evidence older than this reads stale (default {STALE_DAYS})")
        c.add_argument("--json", action="store_true", help="Print JSON")
    args = ap.parse_args(argv)
    try:
        out = build(args.scope, args.tenant, stale_days=args.stale_after)
    except (ScopeError, CrossTenant, export.PolicyError) as err:
        sys.exit(str(err))
    if args.command == "show":
        found = [a for a in out["agents"] if a["agent"] == args.agent]
        if not found:
            sys.exit(f"{args.agent} isn't one of this tenant's agents")
        print(json.dumps(found[0], indent=2) if args.json else "\n".join(detail(found[0])))
        return 0
    print(json.dumps(out, indent=2) if args.json else "\n".join(table(out)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
