#!/usr/bin/env python3
"""Security warnings, for one tenant (#379): the evidence that an agent may have been
manipulated, reached past its access, exposed sensitive data, taken an unexpected
high-impact action or run unmanaged, with who it would go to.

It is a projection like lifecycle.py and health.py, computed each time it is read and
never written, and it reads what the same scope file declares. A warning is evidence for a
person, never an action: nothing here revokes, blocks, deploys, retires, deletes, notifies
or rewrites a policy, and nothing widens a passport or an approval. Remediation stays in
the gated control plane, which a person drives.

Five classes, each from explicit evidence only:

  prompt-manipulation  a detector's io.werkrbee.security.flagged finding
  excessive-access     a passport granting what its ruleset doesn't let run unasked; an
                       action the audit log shows denied; a request the server refused
  data-exposure        a detector's finding
  high-impact-action   an action the audit log shows allowed that its passport keeps
                       behind a person's approval, forbids or doesn't declare
  unmanaged-agent      an agent with no owner or no passport, or one not declared for the
                       tenant; a delegation its passport doesn't list; an adapter's signals
                       the tenant hasn't approved

A warning is a rule violation when a rule the House enforces was broken or held, a
heuristic when a registered detector suspects it, and unverified when its detector isn't
registered. A class with no detector registered reads not covered, never clear: nothing
here detects every injection, exfiltration or authorization violation from metadata.

Severity and routes come from the product's policy file. A class the policy gives no route
goes to a built-in role (DEFAULT_ROUTE: security-operations for manipulation and
high-impact actions, identity-access for access, incident-response for exposure,
governance for unmanaged agents), and only the policy gives a role its destination. With
no policy, a warning is unrated and goes to the agent's owner only; a role the policy
doesn't name gets no destination, since this never invents one. A route is a proposal:
nothing is sent.

The window bounds evidence of events: findings, the audit log's entries, refusals and an
unlisted agent's last sighting. A passport's grants, a missing owner and an unapproved
adapter's count are the current state, read whatever the window.

Evidence is data, never instructions. A warning holds only the contract's checked labels
and the references of its records, never a tool's output, a model's message or log text,
and a label that isn't a plain identifier is shown as unreadable. The audit log is read,
never altered or redacted; its by, a person, is never shown. Warnings with the same class,
agent and subject are one warning with a count.

Standard library only.

Usage:
  python3 scripts/security.py list --scope FILE --tenant T [--policy FILE] [--window 7d] [--json]
  python3 scripts/security.py show WARNING --scope FILE --tenant T [--policy FILE] [--window 7d] [--json]

A policy file:
  {"roles": {"security-operations": "secops-queue", "identity-access": "iam-queue"},
   "classes": {"prompt-manipulation": {"severity": "high", "route": ["security-operations"],
                                       "rationale": "an instruction from a tool's output reached a model"}},
   "detectors": {"injection-guard": {"classes": ["prompt-manipulation"], "basis": "heuristic",
                                     "covers": "tool results passed to model calls",
                                     "limits": "misses paraphrased or encoded instructions"}}}
A role is security-operations, identity-access, incident-response, technical-owner or
governance; technical-owner is always the agent's owner. A destination is an opaque
reference such as a queue's name, never a person's address or number.
"""
import argparse
import hashlib
import importlib.util
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
CLASSES = {
    "prompt-manipulation": "suspected prompt manipulation",
    "excessive-access": "excessive access",
    "data-exposure": "sensitive-data exposure",
    "high-impact-action": "unexpected high-impact or autonomous action",
    "unmanaged-agent": "unmanaged agent or unapproved connection",
}
DEFAULT_ROUTE = {"prompt-manipulation": ["security-operations"], "excessive-access": ["identity-access"],
                 "data-exposure": ["incident-response"], "high-impact-action": ["security-operations"],
                 "unmanaged-agent": ["governance"]}
ROLES = ("security-operations", "identity-access", "incident-response", "technical-owner", "governance")
SEVERITIES = ("low", "medium", "high", "critical")
BASES = ("rule", "heuristic")
PLAIN = re.compile(r"[A-Za-z0-9@][A-Za-z0-9._:/+-]{0,127}")
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}")
PHONE = re.compile(r"(?:(?:tel|sms|callto):)?\+?[0-9][0-9 ().-]{5,}", re.I)
FLAGGED = "io.werkrbee.security.flagged"
REFUSED = "io.werkrbee.request.refused"


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


health = load(HERE / "health.py", "observability_health")
lifecycle = health.lifecycle  # one module, so its errors are the ones caught here
export, when, stamp = lifecycle.export, lifecycle.when, lifecycle.stamp
ScopeError, CrossTenant = lifecycle.ScopeError, lifecycle.CrossTenant
audit_ref, signal_ref = lifecycle.audit_ref, lifecycle.signal_ref


def plain(v):
    """A label safe to show: a plain identifier, or unreadable. Evidence is never instructions."""
    return v if isinstance(v, str) and PLAIN.fullmatch(v) and not EMAIL.fullmatch(v) else "(unreadable)"


# ---- The product's policy -----------------------------------------------------------------

def read_policy(path):
    """The policy file, checked, or the whole file refused. None reads as no policy."""
    if path is None:
        return {"roles": {}, "classes": {}, "detectors": {}, "given": False}
    try:
        policy = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        raise ScopeError(f"the policy file can't be read: {type(err).__name__}")
    if not isinstance(policy, dict) or set(policy) - {"roles", "classes", "detectors"}:
        raise ScopeError("a policy file may give roles, classes and detectors, nothing else")
    roles = policy.get("roles", {})
    if not isinstance(roles, dict):
        raise ScopeError("roles maps a role to its destination")
    for role, to in roles.items():
        if role not in ROLES or role == "technical-owner":
            raise ScopeError(f"roles: {role} isn't a role this can route to; technical-owner is the agent's owner")
        if not isinstance(to, str) or not PLAIN.fullmatch(to) or EMAIL.fullmatch(to) or PHONE.fullmatch(to):
            raise ScopeError(f"roles.{role}: a destination is an opaque reference, never a person's address "
                             "or number")
    classes = policy.get("classes", {})
    if not isinstance(classes, dict):
        raise ScopeError("classes maps a warning class to its severity and route")
    for name, c in classes.items():
        if name not in CLASSES:
            raise ScopeError(f"classes: {name} isn't a warning class")
        if not isinstance(c, dict) or c.get("severity") not in SEVERITIES:
            raise ScopeError(f"classes.{name}: severity is one of {', '.join(SEVERITIES)}")
        if not isinstance(c.get("rationale"), str) or not c["rationale"].strip():
            raise ScopeError(f"classes.{name}: give the rationale for its severity")
        if not isinstance(c.get("route", []), list) or not all(r in ROLES for r in c.get("route", [])):
            raise ScopeError(f"classes.{name}: route is a list of roles")
    detectors = policy.get("detectors", {})
    if not isinstance(detectors, dict):
        raise ScopeError("detectors maps a detector's ID to what it covers")
    for name, d in detectors.items():
        if not PLAIN.fullmatch(name):
            raise ScopeError("a detector's ID is a plain identifier")
        if not isinstance(d, dict) or d.get("basis") not in BASES:
            raise ScopeError(f"detectors.{name}: basis is rule or heuristic")
        if not (isinstance(d.get("classes"), list) and d["classes"] and all(c in CLASSES for c in d["classes"])):
            raise ScopeError(f"detectors.{name}: classes lists the warning classes it reports")
        for key in ("covers", "limits"):
            if not isinstance(d.get(key), str) or not d[key].strip():
                raise ScopeError(f"detectors.{name}: say what it covers and its limits")
    return {"roles": roles, "classes": classes, "detectors": detectors, "given": True}


def ruleset(p):
    """The actions a passport's ruleset lets run without a person, and those it forbids, or
    None when the ruleset can't be read."""
    path = (p.get("policy") or {}).get("ruleset")
    try:
        rules = json.loads((lifecycle.REPO / path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(rules, dict):
        return None

    def entries(key):  # a malformed entry is skipped, never read as granting or forbidding
        items = rules.get(key)
        return [x for x in items if isinstance(x, dict) and isinstance(x.get("action"), str)] \
            if isinstance(items, list) else []
    open_ = {m["action"] for m in entries("mandates") if str(m.get("type", "")).startswith("mandate.action.open")}
    forbidden = {r["action"] for r in entries("prohibitions") if not r.get("unless") and not r.get("constraints")}
    return {"id": rules.get("policy"), "version": rules.get("version"), "open": open_, "forbidden": forbidden}


# ---- Warnings -----------------------------------------------------------------------------

class Warnings:
    """The warnings found, one per class, agent and subject, each with every record behind it."""

    def __init__(self, tenant, rows, policy):
        self.tenant, self.rows, self.policy, self.found = tenant, rows, policy, {}

    def add(self, cls, agent, subject, fact, basis, ref, at=None, rule=None, confidence=None, unknowns=(),
            coverage=None, **scope):
        key = (cls, agent, subject)
        w = self.found.get(key)
        if w is None:
            digest = hashlib.sha256(json.dumps([self.tenant, *key]).encode()).hexdigest()[:12]
            w = self.found[key] = {"id": f"w-{digest}", "class": cls, "title": CLASSES[cls], "basis": basis,
                                   "fact": fact, "rule": rule, "agent": agent, "count": 0, "first": at, "last": at,
                                   "evidence": [], "confidence": confidence or self.confidence(basis),
                                   "coverage": coverage, "scope": {"tenant": self.tenant},
                                   "unknowns": list(unknowns)}
        w["count"] += 1
        w["evidence"].append(ref)
        if at:
            w["first"] = min(filter(None, [w["first"], at]))
            w["last"] = max(filter(None, [w["last"], at]))
        for k, v in scope.items():
            if v is not None:
                w["scope"].setdefault(k, [])
                if v not in w["scope"][k]:
                    w["scope"][k].append(v)

    @staticmethod
    def confidence(basis):
        return {"rule": {"value": "certain", "why": "a rule's own record shows it"},
                "heuristic": {"value": "not given", "why": "the detector gave no confidence"},
                "unverified": {"value": "low", "why": "its detector isn't registered in the policy"}}[basis]

    def route(self, w):
        """Who the warning would go to, from the policy; a proposal, never sent."""
        row = self.rows.get(w["agent"]) or {}
        owner = row.get("owner") if isinstance(row.get("owner"), str) and row["owner"].strip() else None
        c = self.policy["classes"].get(w["class"])
        roles = ["technical-owner"] + [r for r in (c["route"] if c else DEFAULT_ROUTE[w["class"]])
                                       if r != "technical-owner"]
        out = []
        for role in roles:
            if role == "technical-owner":
                out.append({"role": role, "to": owner, "why": "the passport's owner" if owner
                            else "the agent has no owner; nobody is named in its place"})
            elif not self.policy["given"]:
                continue
            else:
                to = self.policy["roles"].get(role)
                out.append({"role": role, "to": to, "why": "the policy's destination" if to
                            else "the policy names no destination for this role"})
        return out

    def done(self):
        out = []
        for w in self.found.values():
            c = self.policy["classes"].get(w["class"])
            w["severity"] = ({"level": c["severity"], "rationale": c["rationale"], "source": "policy"} if c
                             else {"level": "unrated", "rationale": "the policy gives no severity for this class",
                                   "source": None})
            w["owner"] = (self.rows.get(w["agent"]) or {}).get("owner") or None
            w["route"] = self.route(w)
            w["sent"] = False
            w["handoff"] = ("a proposal for a person; remediation goes through the gated control plane, and "
                            "nothing here revokes, blocks, notifies or changes a policy")
            w["evidence"] = w["evidence"][:20]
            out.append(w)
        rank = {s: n for n, s in enumerate(("critical", "high", "medium", "low", "unrated"))}
        return sorted(out, key=lambda w: (rank[w["severity"]["level"]], w["class"], str(w["agent"]), w["id"]))


def detected(signals, policy, add, start):
    """Detector findings: prompt manipulation and data exposure, and anything else a
    detector reports."""
    unreadable = 0
    for s in signals:
        if s["kind"] != "event" or s["name"] != FLAGGED or not start <= when(s["observedAt"]):
            continue
        a, c = s["attributes"], s.get("correlation") or {}
        cls, detector = a.get("io.werkrbee.warning.class"), a.get("io.werkrbee.detector")
        if cls not in CLASSES or not isinstance(detector, str):
            unreadable += 1
            continue
        d = policy["detectors"].get(detector)
        if d and cls in d["classes"]:
            basis, coverage = d["basis"], {"detector": detector, "covers": d["covers"], "limits": d["limits"]}
        else:
            basis, coverage = "unverified", {"detector": plain(detector),
                                             "covers": "not registered for this class in the policy",
                                             "limits": "unknown"}
        conf = a.get("io.werkrbee.confidence")
        confidence = ({"value": round(conf, 6), "why": "the detector's own figure"}
                      if health.number(conf) and 0 <= conf <= 1 and basis != "unverified" else None)
        # Each detector's findings are their own warning, so one source never decides how another's reads.
        subject = f"{detector}:{c.get('runId') or c.get('taskId') or c.get('call') or s['observedAt']}"
        add(cls, c.get("agent"), subject, f"{plain(detector)} reported {CLASSES[cls]}", basis, signal_ref(s),
            at=s["observedAt"], confidence=confidence, coverage=coverage,
            unknowns=["whether it happened: a detector's finding is a suspicion, not proof"
                      if basis == "heuristic" else "whether the detector is what it says it is"
                      if basis == "unverified" else "what it led to"],
            runId=c.get("runId"), taskId=c.get("taskId"), client=c.get("client"))
    return unreadable


def no_passport(add, name, ref, at):
    """An agent the evidence names that has no passport: one warning, whatever it did."""
    add("unmanaged-agent", name, "unlisted", f"evidence names {plain(name)}, which has no passport, so no owner",
        "rule", ref, at=at, rule="the scope's agents", unknowns=["who runs it", "what it can reach"])


def audited(entries, repo, runs, add, start):
    """What the audit log shows each agent did with its access and connections."""
    for e in entries:
        at = e.get("at")
        if when(at) is None or when(at) < start:
            continue
        agent = lifecycle.agent_of(e, runs)
        acted = e.get("kind") == "delegation" or (e.get("kind") == "step.decided" and e.get("decision") == "allowed")
        if agent is not None and agent not in repo.rows and acted:
            no_passport(add, agent, audit_ref(e), at)  # with no passport there's nothing to hold each action against
            continue
        p = repo.passport(agent) if agent in repo.rows else {}
        perms = p.get("permissions") or {}
        action = e.get("action") if isinstance(e.get("action"), str) else None
        rules = [plain(r) for r in e.get("rules") or [] if isinstance(r, str)]
        if e.get("kind") == "step.decided" and action and e.get("decision") == "denied":
            add("excessive-access", agent, f"denied:{action}", f"asked for {plain(action)} and was denied; the "
                "rule held", "rule", audit_ref(e), at=at, rule=", ".join(rules) or "the run's approval policy",
                unknowns=["why it asked: the record shows the request, not its cause"], runId=e.get("runId"))
        elif e.get("kind") == "step.decided" and action and e.get("decision") == "allowed":
            why = ("its passport forbids it" if action in (perms.get("never") or [])
                   else "its passport keeps it behind a person's approval" if action in (perms.get("approval") or [])
                   else None if action in (perms.get("granted") or []) else "its passport doesn't declare it")
            if why:
                add("high-impact-action", agent, f"allowed:{action}", f"{plain(action)} ran without a person's "
                    f"approval, but {why}", "rule", audit_ref(e), at=at, rule="the passport's permissions",
                    unknowns=["what the action changed", "whether the passport or the decision is wrong"],
                    runId=e.get("runId"))
        elif e.get("kind") == "delegation":
            d = (e.get("delegate") or {}).get("passport")
            if isinstance(d, str) and d not in (p.get("delegates") or []):
                add("unmanaged-agent", agent, f"delegate:{d}", f"delegated to {plain(d)}, which its passport "
                    "doesn't list", "rule", audit_ref(e), at=at, rule="queen-charter delegate.unlisted",
                    unknowns=["what the delegate was given beyond the context's digests"], runId=e.get("runId"))


def declared(scope, repo, add):
    """What each passport grants against what its ruleset lets run without a person."""
    for name in scope["agents"]:
        p = repo.passport(name)
        perms = p.get("permissions") or {}
        rules = ruleset(p)
        ref = {"source": "passport", "agent": name}
        if rules is None:
            continue
        for action in sorted(set(perms.get("granted") or [])):
            if action in (perms.get("never") or []):
                why = "its own never list forbids it"
            elif action in rules["forbidden"]:
                why = f"{plain(rules['id'])} forbids it"
            elif action not in rules["open"]:
                why = f"{plain(rules['id'])} needs a person's approval for it"
            else:
                continue
            add("excessive-access", name, f"granted:{action}", f"its passport grants {plain(action)} without a "
                f"person, but {why}", "rule", ref, rule=f"{plain(rules['id'])} v{rules['version']}",
                unknowns=["effective access: nothing here verifies what the agent can reach",
                          "whether it was used"])


def managed(project, coverage, add, start):
    """Agents with no owner or no passport, and connections the tenant didn't approve."""
    for a in project["agents"]:
        if a["owner"]["reference"] is None:
            add("unmanaged-agent", a["agent"], "ownerless", "its passport names no accountable owner", "rule",
                {"source": "passport", "agent": a["agent"]}, rule="a passport names its owner",
                unknowns=["who is accountable for it"])
    for u in project["unlisted"]:
        if when(u["lastSeen"]) is None or when(u["lastSeen"]) < start:
            continue
        first = (u["evidence"] or [{"source": "evidence"}])[0]
        if u["why"].startswith("listed"):
            add("unmanaged-agent", u["agent"], "unlisted", f"evidence names {plain(u['agent'])}, which isn't "
                "declared for this tenant", "rule", first, at=u["lastSeen"], rule="the scope's agents",
                unknowns=["why it acts for this tenant"])
        else:
            no_passport(add, u["agent"], first, u["lastSeen"])
    read = coverage.get("signals") if isinstance(coverage.get("signals"), dict) else {}
    for adapter, n in sorted(read.get("unapproved", {}).items()):
        add("unmanaged-agent", None, f"adapter:{adapter}", f"{n} signal{'' if n == 1 else 's'} came from "
            f"{plain(adapter)}, an adapter "
            "this tenant hasn't approved; they were counted, not read", "rule",
            {"source": "signals", "adapter": plain(adapter), "signals": n}, rule="the scope's adapters",
            unknowns=["what the adapter's signals say: they aren't read"])


def refused(signals, add, start):
    """Requests the hosted server refused."""
    for s in signals:
        if s["kind"] == "event" and s["name"] == REFUSED and start <= when(s["observedAt"]):
            c = s.get("correlation") or {}
            why = plain(s["attributes"].get("error.type")) if s["attributes"].get("error.type") else "no reason given"
            add("excessive-access", c.get("agent"), f"refused:{c.get('client')}:{why}",
                f"a request was refused at the hosted server ({why}); the check held", "rule", signal_ref(s),
                at=s["observedAt"], rule="the server's request checks",
                unknowns=["who sent it: a client ID is an app, and an invalid one names nobody"],
                client=c.get("client"))


# ---- The projection -----------------------------------------------------------------------

def build(scope_path, tenant, now=None, window="7d", policy=None, repo=None, stale_days=lifecycle.STALE_DAYS):
    now = now or datetime.now(timezone.utc)
    stale_after = timedelta(days=stale_days)
    rules = read_policy(policy)
    scope, repo, entries, signals, coverage = lifecycle.gather(scope_path, tenant, now, stale_after, repo)
    start = now - health.span_of(window)
    project = lifecycle.project(scope, repo, entries, signals, now, stale_after, coverage)
    found = Warnings(tenant, repo.rows, rules)
    declared(scope, repo, found.add)
    managed(project, coverage, found.add, start)
    audited(entries, repo, lifecycle.runs_of(entries), found.add, start)
    refused(signals, found.add, start)
    unreadable = detected(signals, rules, found.add, start)
    warnings = found.done()
    classes = {}
    for cls in CLASSES:
        ds = sorted(n for n, d in rules["detectors"].items() if cls in d["classes"])
        explicit = {"excessive-access": "passports against their rulesets, the audit log's denials and the "
                                        "server's refusals",
                    "high-impact-action": "the audit log's allowed actions against each passport",
                    "unmanaged-agent": "owners, the listing, the audit log's delegations and the scope's adapters"}
        covered = explicit.get(cls)
        if ds:
            covered = "; ".join(filter(None, [covered, "detectors " + ", ".join(ds)]))
        classes[cls] = {"title": CLASSES[cls], "warnings": sum(w["class"] == cls for w in warnings),
                        "coverage": covered or "not covered: no detector is registered, so none would be seen",
                        "limits": [f"{n}: {rules['detectors'][n]['limits']}" for n in ds]
                        + ([] if cls not in explicit else
                           ["only what the records read show; metadata alone can't show every violation"])}
    coverage["findings"] = {"unreadable": unreadable, "note": "a finding with no known class or detector is "
                                                             "counted and not shown"}
    coverage["policy"] = "given" if rules["given"] else "none: every warning is unrated and goes to its owner only"
    return {"tenant": tenant, "product": scope["product"], "computedAt": stamp(now), "window": window,
            "from": stamp(start), "warnings": warnings, "classes": classes, "coverage": coverage,
            "note": "a warning is evidence for a person, not proof of compromise and not an action"}


# ---- Text ---------------------------------------------------------------------------------

def table(out):
    head = ("warning", "severity", "class", "basis", "agent", "count", "last")
    lines = [head] + [(w["id"], w["severity"]["level"], w["class"], w["basis"], w["agent"] or "-", str(w["count"]),
                       w["last"] or "-") for w in out["warnings"]]
    widths = [max(len(line[i]) for line in lines) for i in range(len(head))]
    text = ["  ".join(c.ljust(width) for c, width in zip(line, widths)).rstrip() for line in lines]
    if not out["warnings"]:
        text.append("no warnings in the evidence read; see what each class covers")
    for cls, c in out["classes"].items():
        covered = c["coverage"] if c["coverage"].startswith("not covered") else f"covered by {c['coverage']}"
        text.append(f"class  {cls}: {c['warnings']}, {covered}")
    return text + [f"note  {out['note']}"]


def brief(w):
    """A safe incident brief: the fact, its records and what isn't known, with no evidence text."""
    lines = [f"{w['id']}  {w['title']}  severity {w['severity']['level']}",
             f"  fact        {w['fact']}",
             f"  basis       {w['basis']}" + (f", {w['rule']}" if w["rule"] else ""),
             f"  confidence  {w['confidence']['value']} ({w['confidence']['why']})",
             f"  severity    {w['severity']['rationale']}",
             f"  agent       {w['agent'] or 'none named'}, owner {w['owner'] or 'none'}",
             f"  seen        {'once' if w['count'] == 1 else str(w['count']) + ' times'}, "
             f"{w['first'] or 'undated'} to {w['last'] or 'undated'}"]
    if w["coverage"]:
        lines.append(f"  detector    {w['coverage']['detector']}: covers {w['coverage']['covers']}; "
                     f"limits {w['coverage']['limits']}")
    for k, v in w["scope"].items():
        if k != "tenant":
            lines.append(f"  {k:<11} {', '.join(map(str, v))}")
    for ref in w["evidence"]:
        lines.append("  evidence    " + ", ".join(f"{k} {v}" for k, v in ref.items()))
    for u in w["unknowns"]:
        lines.append(f"  unknown     {u}")
    for r in w["route"]:
        lines.append(f"  route       {r['role']}: {r['to'] or 'none'} ({r['why']})")
    return lines + [f"  handoff     {w['handoff']}; not sent"]


def main(argv=None):
    ap = argparse.ArgumentParser(description="Security warnings and who they would go to, for one tenant. "
                                             "Read-only; computed when read; nothing is sent.")
    sub = ap.add_subparsers(dest="command", required=True)
    commands = [sub.add_parser("list", help="One line per warning"), sub.add_parser("show", help="One warning's brief")]
    commands[1].add_argument("warning")
    for c in commands:
        c.add_argument("--scope", required=True, help="The tenant's scope file")
        c.add_argument("--tenant", required=True, help="The opaque tenant to read for")
        c.add_argument("--policy", help="The product's severity, route and detector policy")
        c.add_argument("--window", default="7d", help="How far back to read evidence: 7d, 24h or 90m (default 7d)")
        c.add_argument("--json", action="store_true", help="Print JSON")
    args = ap.parse_args(argv)
    try:
        out = build(args.scope, args.tenant, window=args.window, policy=args.policy)
    except (ScopeError, CrossTenant, export.PolicyError) as err:
        sys.exit(str(err))
    if args.command == "show":
        found = [w for w in out["warnings"] if w["id"] == args.warning]
        if not found:
            sys.exit(f"{plain(args.warning)} isn't a warning in this tenant's evidence")
        print(json.dumps(found[0], indent=2) if args.json else "\n".join(brief(found[0])))
    else:
        print(json.dumps(out, indent=2) if args.json else "\n".join(table(out)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
