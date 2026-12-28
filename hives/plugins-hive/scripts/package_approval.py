#!/usr/bin/env python3
"""Approve a specific package for specific people, and say what holds its use back.

An approval names one of two things. An install approval (--harness) covers what install.py
writes for one harness: the digest of each component, the harness's entry in harnesses.json,
the access the package needs, and the native report, which says for each component whether
the files the install writes carry it with its control enforced as written (install_plan.py's
native()). It qualifies only when every component is carried there: a control that is narrowed,
lost or unconfirmed holds it (DESIGN.md, #528). A package approval (--target) covers the exact
contents an export for one target would carry (each component's digest and category from
export_pack.py), the target's profile, the pinned schemas and the access the package needs,
and is for distributing that package; install.py doesn't ask it. Either names one use,
one scope (personal, project or organization, as install_plan.py means them) and one
audience, an opaque ID such as a project or group. A changed skill, reference, linked file,
dependency, server setting, target profile, scope or audience is a different configuration
or a different request, so no earlier approval carries over to it, whatever the version
says. There is no exception path that keeps an old approval: a person approves the changed
configuration, saying why, through the same queue.

  - request asks a person to approve, through workflows-hive's review queue, presenting the
    owner, the target and its qualification, the components, the access, what enforces the
    audience, the evidence and the review.
  - status rechecks the actual contents and says what holds the use back, or that it is
    approved, and lists the seven states (discoverable, approved, assigned, installed,
    enabled, connected, authorized) apart. It exits 1 while anything holds the use back.
    install.py asks the same question (install_holds) before it writes at a shared scope.
    A person's answer counts only when the hash-chained audit log backs it with a matching
    package.answered entry; the queue item alone isn't evidence. A request the log doesn't
    name holds the use, whatever it was answered: anyone who can write the queue folder
    could have put it there.
  - record writes the release record to packs/<pack>/results.jsonl, in knowledge-hive's
    results format, once a person has approved and nothing else holds the use back. Its
    publisher.commit is null when the working tree has changes git hasn't committed, so the
    record never names a commit the contents didn't come from.
  - revoke records that a person revoked a release: a new record superseding it, then an
    audit entry naming that record's digest. New use is held from then on, for good: a
    revoked configuration can't be approved again, and request warns before asking. The
    way back is a new configuration, such as the pack with its version bumped. Nothing
    installed is removed, nothing connected is disconnected, and shared MCP servers another
    package uses are untouched.

Approval grants nothing: no account, data, tool permission or authority to act. The
approval policy still decides every consequential action, at run time, in its own hive.

Usage:
  python3 scripts/package_approval.py request PACK (--harness H | --target T) --use TEXT --scope S --audience ID --owner ID --review TEXT
  python3 scripts/package_approval.py status PACK (--harness H | --target T) --use TEXT --scope S --audience ID [--dir PROJECT]
  python3 scripts/package_approval.py record PACK (--harness H | --target T) --use TEXT --scope S --audience ID --owner ID
  python3 scripts/package_approval.py revoke PACK --release ID --reason TEXT [--by ID]
  python3 scripts/package_approval.py [--audit PATH] check     every pack's release records, in CI;
                                                               with --audit, against the audit log and
                                                               its approval anchor too
"""
import argparse
import hashlib
import importlib.util
import json
import os
import shlex
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
HIVE = HERE.parent
HIVES = HIVE.parent
sys.path.insert(0, str(HERE))
import check_pack  # noqa: E402
import export_pack  # noqa: E402
import install_plan  # noqa: E402

PACKS = HIVE / "packs"
SCOPES = ("personal", "project", "organization")
# A revocation is permanent: the way back is a new configuration, reviewed afresh.
FOR_GOOD = ("a revoked configuration can't be approved again; change the pack (bumping its version to one "
            "not used before is enough) and ask for a fresh approval of the new configuration")
RECOVERY = "When the audit log fails its check"  # the owner's guide's section on what a person does
STATES = ("discoverable", "approved", "assigned", "installed", "enabled", "connected", "authorized")


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def engine_module():
    return load(HIVES / "workflows-hive" / "scripts" / "run.py", "workflows_engine")


ck = load(HIVES / "knowledge-hive" / "scripts" / "check_knowledge.py", "check_knowledge")
canonical = ck.check_audit.canonical


def digest(obj):
    return "sha256:" + hashlib.sha256(canonical(obj)).hexdigest()


def pack_path(name, packs=PACKS):
    return Path(packs) / name / "pack.json"


def results_file(name, packs=PACKS):
    return Path(packs) / name / "results.jsonl"


# What an approval covers.

def content(path, target, hives=HIVES, targets=export_pack.TARGETS):
    """The configuration an approval covers, from the actual contents: (config, details).
    details holds the export report, the components, the dependency closure and the access."""
    report = export_pack.export(path, target, None, hives, targets)
    if not report["components"]:
        return None, {"report": report}
    comps = [{"kind": c["kind"], "name": c["name"], "digest": c["digest"], "category": c["category"]}
             for c in report["components"]]
    access = []
    for c in report["components"]:
        if c["kind"] == "mcp" and c["category"] == "portable core":
            entry, _ = export_pack.mcp_entry(c["name"], Path(hives))
            access.append({"server": c["name"], "transport": entry["type"], "command": entry["command"],
                           "env": sorted(entry.get("env", {}))})
    closure = [f"{c['kind']}:{c['name']}" + (f" (brought by {c['needed_by']})" if c["needed_by"] else "")
               for c in report["components"]]
    profile = Path(targets) / f"{target}.json"
    cfg = digest({"pack": hashlib.sha256(Path(path).read_bytes()).hexdigest(), "target": target,
                  "profile": hashlib.sha256(profile.read_bytes()).hexdigest(),
                  "schemas": {n: f["sha256"] for n, f in export_pack.PIN["files"].items()},
                  "components": comps, "access": access})
    return cfg, {"report": report, "components": comps, "closure": closure, "access": access}


def native_content(path, harness, scope, hives=HIVES):
    """The configuration an install approval for one harness covers, from the actual contents
    and the native install's report: (config, details), as content() gives them. Each
    component's category is its state on the harness (install_plan.native); the install is
    qualified when every one is carried. Organization scope is planned as project scope here:
    scope_support says it can't be honored."""
    with tempfile.TemporaryDirectory() as tmp:
        root, home = Path(tmp) / "project", Path(tmp) / "home"
        root.mkdir()
        home.mkdir()
        p = install_plan.plan(path, "project" if scope == "organization" else scope, root, hives, home,
                              harnesses=[harness])
        rows = install_plan.native(p, hives)
    reg = json.loads((Path(hives).parent / "harnesses.json").read_text())
    entry = next((h for h in reg["harnesses"] if h["id"] == harness), None)
    problems = [u for u in p["unsupported"] if u.startswith("harness ")]
    if entry is None:
        problems.insert(0, f"harness {harness} isn't in harnesses.json")
    if problems or not p["components"]:
        return None, {"report": {"problems": problems or [f"harness {harness}: the pack installs nothing there"]}}
    worst = {}
    for r in rows:  # a component's state is its worst on the harness
        key = (r["kind"], r["name"])
        if key not in worst or r["state"] != "carried":
            worst[key] = r["state"]
    comps = [{"kind": c["kind"], "name": c["name"], "digest": c["digest"],
              "category": worst.get((c["kind"], c["name"]), "not installed")} for c in p["components"]]
    access = []
    for c in p["components"]:
        if c["kind"] == "mcp":
            spec = json.loads(install_plan.sources("mcp", c["name"], Path(hives)).read_text())
            cfg = spec.get("config", {})
            access.append({"server": c["name"], "transport": spec.get("transport"), "command": cfg.get("command"),
                           "env": sorted(cfg.get("env", {}))})
    closure = [f"{c['kind']}:{c['name']}" + (f" (brought by {c['needed_by']})" if c["needed_by"] else "")
               for c in p["components"]]
    cfg = digest({"install": harness, "pack": hashlib.sha256(Path(path).read_bytes()).hexdigest(),
                  "registry": digest(entry), "components": comps, "native": rows, "access": access})
    # Every component must have a state, and every state be carried: one the install can't place
    # (no entry in the report) isn't carried either.
    report = {"qualified": bool(rows) and all(c["category"] == "carried" for c in comps), "native": rows,
              "problems": [], "static": [], "components": comps}
    return cfg, {"report": report, "components": comps, "closure": closure, "access": access}


def configuration(path, target, harness, scope, hives=HIVES, targets=export_pack.TARGETS):
    """content() for a package approval, native_content() for an install approval."""
    if harness:
        return native_content(path, harness, scope, hives)
    return content(path, target, hives, targets)


def unqualified(report, where):
    """Why the configuration isn't qualified for where, or None."""
    if report["qualified"]:
        return None
    if "native" in report and isinstance(report["native"], list):
        groups = {}  # the same state and reason, said once for every component it holds
        for r in report["native"]:
            if r["state"] != "carried":
                why = r["why"].rsplit(" (in ", 1)[0]
                groups.setdefault((r["kind"], r["state"], why), []).append(r["name"])
        short = []
        for (kind, state, why), names in groups.items():
            listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
            noun = install_plan.SINGULAR[kind] + ("" if len(names) == 1 else "s")
            short.append(f"{noun} {listed} {'is' if len(names) == 1 else 'are'} {state}: {why}")
        return f"it isn't qualified for {where}: every control must be enforced there as written, and " + \
            "; ".join(short)
    lost = [f"{c['kind']} {c['name']}" for c in report["components"] if c["category"] == "required/unsupported"]
    why = (f"required components don't carry ({', '.join(lost)})" if lost else "") + \
          ("; " if lost and report["static"] else "") + \
          (f"static validation fails ({report['static'][0]})" if report["static"] else "")
    return f"it isn't qualified for {where}: {why}"


def scope_support(path, scope, hives=HIVES, harness=None):
    """(unsupported, enforcement) for installing the pack at scope, from install_plan.py's
    plan against an empty project and home: what no harness can honor (or, given one,
    what harness can't), and what enforces the audience there."""
    with tempfile.TemporaryDirectory() as tmp:
        root, home = Path(tmp) / "project", Path(tmp) / "home"
        root.mkdir()
        home.mkdir()
        p = install_plan.plan(path, scope, root, hives, home, harnesses=[harness] if harness else None)
        return p["unsupported"], install_plan.audience(p)[1]


def release_records(name, packs=PACKS):
    """The pack's release records, in order."""
    path = results_file(name, packs)
    out = []
    if path.is_file():
        for line in path.read_text().splitlines():
            if line.strip():
                r = json.loads(line)
                if r.get("kind") == "release" and isinstance(r.get("package"), dict):
                    out.append(r)
    return out


def matching(records, cfg, use, scope, audience):
    return [r for r in records if r["package"].get("config") == cfg and r["package"].get("use") == use
            and r["package"].get("scope") == scope and r["package"].get("audience") == audience]


def asked(items, name, cfg, use, scope, audience):
    return [i for i in items if i["kind"] == "package" and i["source"].get("package") == name
            and i["source"].get("config") == cfg and i["source"].get("use") == use
            and i["source"].get("scope") == scope and i["source"].get("audience") == audience]


def requested(entries, cfg):
    """{item ID: seq} for each queue item the audit log's package.requested entries name for
    the configuration cfg (check_audit.requested)."""
    return ck.check_audit.requested(entries, "package", cfg)


def in_request_order(mine, entries, cfg):
    """mine, the requests for one package, configuration, use, scope and audience, oldest
    first by the audit log, so the last is the latest (check_audit.in_request_order). With
    no readable log (entries is None) they keep createdAt order, and an approval is held
    anyway (see answer_logged)."""
    return ck.check_audit.in_request_order(mine, entries, "package", cfg)


def chained(audit):
    """The entries in the unbroken part of the audit log's hash chain, why there are none,
    and the problems check_audit.py finds in the log: (entries, None, problems), or
    (None, why, []) when there is no readable log. An entry past the first break doesn't
    count, and a log with problems holds every use (see held). A log that no longer reaches
    its approval anchor, the last package, team or quality entry written, is one: entries cut off its end
    could hold a later denial or revocation."""
    entries, problems = ck.check_audit.chained_entries(audit)
    if entries is None:
        return None, f"there's no readable audit log at {Path(audit)}", []
    return entries, None, problems


def intact(item):
    """Whether a queue item still gives its own ID (check_audit.intact)."""
    return ck.check_audit.intact(item)


def queue_tampered(name, cfg, items, entries):
    """What says the queue no longer matches what was written: an item of this package edited
    since, or an item the audit log names for this configuration missing from the queue
    (check_audit.tampered)."""
    return ck.check_audit.tampered(items, entries, "package", cfg,
                                   lambda i: (i.get("source") or {}).get("package") == name)


def revocations_logged(name, cfg, entries, records, packs=PACKS):
    """What the audit log says about revocations that the release records no longer show: a
    package.revoked entry for this configuration whose record is missing from
    packs/<pack>/results.jsonl or no longer has the digest the entry names, or whose record
    is among records (this use, scope and audience) though a later record follows it. The log is the
    record of who revoked; the file is a copy someone can edit."""
    if entries is None:
        return []
    by_digest = {digest(r): r for r in release_records(name, packs) if "revoked" in r["package"]}
    out = []
    for e in entries:
        if e.get("kind") != "package.revoked" or e.get("package") != cfg:
            continue
        r = by_digest.get(e.get("record"))
        if r is None:
            out.append(f"the audit log records that {e.get('by')} revoked this configuration (entry {e.get('seq')}), "
                       f"but no revocation record in packs/{name}/results.jsonl has the digest it names, so the "
                       f"record was removed or edited; {FOR_GOOD}")
        elif r in records and r != records[-1]:
            rev = r["package"]["revoked"]
            out.append(f"its release was revoked on {rev['at']} by {rev['by']} ({rev['reason']}), and the audit "
                       f"log still records it, whatever later records say; {FOR_GOOD}")
    return out


def answer_logged(entries, why, item):
    """Why the audit log doesn't back a person's answer to the queue item, or None when it
    does: a package.answered entry, in the part of the chain that is unbroken, naming the
    item and its configuration with the same decision, person and channel."""
    if entries is None:
        return f"{why}, so who answered {item['id']} can't be confirmed"
    if ck.check_audit.answer_logged(entries, "package", item):
        return None
    return (f"its approval {item['id']} has no matching package.answered entry in the unbroken part of "
            f"the audit log; the queue item alone isn't evidence a person answered")


def held(name, target, use, scope, audience, items, hives=HIVES, targets=export_pack.TARGETS, packs=PACKS,
         need_record=True, *, audit, chain=None, harness=None):
    """What holds the package's use back, rechecked from the actual contents, or [] when it
    is approved. Missing, stale or revoked evidence holds it; nothing here opens it. audit is
    the audit log that must back the person's answer; chain is what chained(audit) returned,
    when the caller has read it already and must act on the same reading. With harness, it is
    an install approval for that harness and target is None."""
    path = pack_path(name, packs)
    if not path.is_file():
        return [f"no pack {name} under packs/"]
    errs = check_pack.check(path, hives)
    if errs:
        return [f"the pack is invalid: {e}" for e in errs]
    if scope not in SCOPES:
        return [f"scope must be one of {', '.join(SCOPES)}"]
    out = []
    where = harness or target
    cfg, d = configuration(path, target, harness, scope, hives, targets)
    report = d["report"]
    if cfg is None:
        return list(report["problems"]) if harness else [f"target {target}: {p}" for p in report["problems"]]
    why = unqualified(report, where)
    if why:
        out.append(why)
    unsupported, _ = scope_support(path, scope, hives, harness)
    out += [f"{scope} scope can't be honored: {u}" for u in unsupported]
    entries, why, problems = chain if chain is not None else chained(audit)
    if problems:  # a revocation removed, edited or cut off would otherwise read as none
        more = f", and {len(problems) - 1} more" if len(problems) > 1 else ""
        out.append(f"the audit log fails its check ({problems[0]}{more}); new use is held until a person "
                   f"looks at it with knowledge-hive's check_audit.py, as plugins-hive's README says under "
                   f"\"{RECOVERY}\"")
    items, unusable = ck.check_audit.usable(items)
    out += unusable + queue_tampered(name, cfg, items, entries)
    mine = ck.check_audit.current(asked(items, name, cfg, use, scope, audience), entries, "package", cfg)
    if entries is not None and not problems:  # otherwise an approval is held already, and why is said
        out += ck.check_audit.unordered(mine, entries, problems, "package", cfg, audit)
    mine = in_request_order(mine, entries, cfg)
    latest = mine[-1] if mine else None
    answer = (latest or {}).get("answer") or {}
    if latest is None:
        out.append(f"no person has approved {name} for {use!r} for {scope} {audience} on this configuration "
                   f"({cfg}); ask with package_approval.py request")
        others = [i for i in items if i["kind"] == "package" and i["source"].get("package") == name
                  and i["source"].get("config") != cfg and (i.get("answer") or {}).get("decision") == "approved"]
        if others:
            out.append(f"an approval exists for other contents ({others[-1]['source']['version']}, "
                       f"{str(others[-1].get('id'))[:19]}…); something changed since, so it doesn't carry over, "
                       "whatever the version says")
    elif latest["status"] == "open":
        out.append(f"its approval {latest['id']} is waiting for a person")
    elif answer.get("decision") != "approved":
        out.append(f"its approval {latest['id']} was {answer.get('decision', latest['status'])}"
                   + (f" ({answer['reason']})" if answer.get("reason") else ""))
    else:
        unbacked = answer_logged(entries, why, latest)
        if unbacked:
            out.append(unbacked)
    records = matching(release_records(name, packs), cfg, use, scope, audience)
    out += revocations_logged(name, cfg, entries, records, packs)
    if records and "revoked" in records[-1]["package"]:
        rev = records[-1]["package"]["revoked"]
        out.append(f"its release was revoked on {rev['at']} by {rev['by']} ({rev['reason']}); {FOR_GOOD}")
    elif need_record and not out and not records:
        out.append("a person approved it, but no release record is written yet; run package_approval.py record")
    return out


def states(name, target, use, scope, audience, items, root=None, hives=HIVES, targets=export_pack.TARGETS,
           packs=PACKS, *, audit, harness=None):
    """The seven states, kept apart: what this repository can say about each, and which owner
    decides the rest."""
    path = pack_path(name, packs)
    reasons = held(name, target, use, scope, audience, items, hives, targets, packs, audit=audit, harness=harness)
    rec = None
    if root is not None:
        rec = install_plan.record_path(scope if scope != "organization" else "project", Path(root), Path.home()) \
            / f"{name}.json"
    return [
        ("discoverable", f"yes: packs/{name}/pack.json" if path.is_file() else "no"),
        ("approved", "yes, on these exact contents" if not reasons else "no: " + "; ".join(reasons)),
        ("assigned", f"not recorded here: the approval names {scope} {audience}; who in it receives the "
                     "package is the host's assignment"),
        ("installed", ("yes: " + str(rec) if rec and rec.is_file() else "no install record in " + str(root))
         if root is not None else "not checked: pass --dir to look for install_plan.py's record"),
        ("enabled", "not decided here: each harness enables or disables what is installed"),
        ("connected", "not decided here: each MCP server connects with its own configuration and credentials"),
        ("authorized", "never by this approval: the approval policy decides each action at run time"),
    ]


# Asking, recording and revoking.

def check_audience(audience):
    """Refuse an audience that isn't an opaque ID, before anything is written. A release
    record is committed to the repository, so a group name, team name or email address there
    would stay in git history; the mapping from the ID to real people stays with whoever
    assigns access."""
    if not ck.check_audit.opaque(audience):
        raise ValueError("the audience must be an opaque ID such as proj_web, never a name or an email: "
                         "release records are committed to git, and the mapping from the ID to real people "
                         "stays with whoever assigns access")


def revoked(name, cfg, use, scope, audience, packs=PACKS):
    """The revocation that holds this configuration for this use, scope and audience, or
    None. A revocation is permanent: no later approval of the same contents undoes it."""
    records = matching(release_records(name, packs), cfg, use, scope, audience)
    return records[-1]["package"]["revoked"] if records and "revoked" in records[-1]["package"] else None


def request(e, name, target, use, scope, audience, owner, review, hives=HIVES, targets=export_pack.TARGETS,
            packs=PACKS, warn=None, *, harness=None):
    """Put the package's use in the review queue for a person to approve. Returns the item.
    If the configuration was revoked, approving it again can't release it: warn is called
    with a warning before anything is queued (by default it prints to stderr), and the item
    presents the revocation, so the person who answers sees it too."""
    check_audience(audience)
    path = pack_path(name, packs)
    pack = json.loads(path.read_text())
    cfg, d = configuration(path, target, harness, scope, hives, targets)
    if cfg is None:
        raise ValueError("; ".join(d["report"]["problems"]))
    rev = revoked(name, cfg, use, scope, audience, packs)
    if rev:
        (warn or (lambda m: print(m, file=sys.stderr)))(
            f"warning: this configuration's release was revoked on {rev['at']} by {rev['by']} "
            f"({rev['reason']}); {FOR_GOOD}")
    unsupported, enforcement = scope_support(path, scope, hives, harness)
    present = {
        "owner": owner, **({"harness": harness} if harness else {"target": target}),
        "qualified": d["report"]["qualified"],
        "static": d["report"]["static"], "components": d["components"], "closure": d["closure"],
        "access": d["access"], "unsupported": unsupported, "enforcement": enforcement,
        "native": d["report"]["native"], "review": review,
        "grants": "nothing: no account, data, tool permission or authority to act"}
    if rev:
        present["revoked"] = {"at": rev["at"], "by": rev["by"], "reason": rev["reason"], "note": FOR_GOOD}
    return e.package_request(pack, cfg, use, scope, audience, present)


def next_id(records_path, day, name):
    used = set()
    if records_path.is_file():
        used = {json.loads(line).get("id") for line in records_path.read_text().splitlines() if line.strip()}
    base = f"{day}-{name}-release"
    n, rid = 1, base
    while rid in used:
        n += 1
        rid = f"{base}-{n}"
    return rid


def append(records_path, entry):
    records_path.parent.mkdir(parents=True, exist_ok=True)
    with open(records_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False, separators=(", ", ": ")) + "\n")


def source_commit(hives):
    """The commit the sources came from, or None when there is none to name: not a git
    checkout, or a working tree with changes, tracked or not, that git hasn't committed."""
    def git(*args):
        return export_pack.subprocess.run(["git", "-C", str(hives), *args], capture_output=True, text=True,
                                          check=True).stdout
    try:
        if git("status", "--porcelain").strip():
            return None
        return git("rev-parse", "HEAD").strip() or None
    except (OSError, export_pack.subprocess.CalledProcessError):
        return None


def record(name, target, use, scope, audience, owner, items, at=None, hives=HIVES, targets=export_pack.TARGETS,
           packs=PACKS, *, audit, harness=None):
    """Write the release record once a person approved and nothing else holds the use back.
    Returns the entry."""
    check_audience(audience)
    chain = chained(audit)  # read once, so the item recorded is the one held() checked
    reasons = held(name, target, use, scope, audience, items, hives, targets, packs, need_record=False, audit=audit,
                   chain=chain, harness=harness)
    if reasons:
        raise ValueError("held: " + "; ".join(reasons))
    path = pack_path(name, packs)
    pack = json.loads(path.read_text())
    cfg, d = configuration(path, target, harness, scope, hives, targets)
    where = harness or target
    item = in_request_order(asked(items, name, cfg, use, scope, audience), chain[0], cfg)[-1]
    _, enforcement = scope_support(path, scope, hives, harness)
    at = at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    commit = source_commit(hives)
    rpath = results_file(name, packs)
    entry = {"id": next_id(rpath, at[:10], name), "at": at, "kind": "release",
             "subject": f"{name} {pack['version']} for {where}",
             "outcome": "passed",
             "summary": f"{name} {pack['version']} approved for {use!r} for {scope} {audience} on {where}, "
                        f"on these exact contents{', installed natively' if harness else ''}; it grants no access",
             "evidence": [{"kind": "note", "text": f"review queue item {item['id']}, approved by "
                                                   f"{item['answer']['by']} via {item['answer']['via']}"},
                          {"kind": "note", "text": f"review: {item['present'].get('review', 'not given')}"},
                          {"kind": "command", "command":
                              f"python3 hives/plugins-hive/scripts/install.py {name} --scope {scope}"
                              + (" --dir PROJECT" if scope != "personal" else "")
                              + f" --harness {harness} --use {shlex.quote(use)} --audience {audience} --dry-run"
                              if harness else
                              f"python3 hives/plugins-hive/scripts/export_pack.py {name} --target {target}"}],
             "package": {"package": name, "version": pack["version"], "config": cfg,
                         **({"harness": harness} if harness else {"target": target}),
                         "scope": scope, "audience": audience, "use": use, "owner": owner,
                         "publisher": {"source": "werkrbee/ai-hive", "commit": commit},
                         "components": d["components"], "closure": d["closure"], "access": d["access"],
                         "enforcement": enforcement, "item": item["id"]}}
    append(rpath, entry)
    return entry


def queue_items(queue):
    """Every item in the review queue at queue, oldest first, read without the engine: a
    package item has no run to settle, and nothing here writes. A file that isn't an item
    stops it with ValueError, since skipping it could hide a later answer."""
    found = []
    for path in sorted(Path(queue).expanduser().glob("*.json")):
        try:
            item = json.loads(ck.check_audit.read_regular(path))
        except (OSError, ValueError, RecursionError) as err:
            raise ValueError(f"queue item {path} can't be read ({err}); nothing is decided until it can") from err
        if (problem := ck.check_audit.misnamed(item, path)) is not None:
            raise ValueError(f"queue item {path} isn't an item ({problem}); nothing is decided until it is")
        if not (isinstance(item.get("source"), dict)
                and all(k in item for k in ("kind", "status")) and isinstance(item.get("createdAt"), str)):
            raise ValueError(f"queue item {path} isn't an item; nothing is decided until it is")
        found.append(item)
    return sorted(found, key=lambda i: i["createdAt"])


def install_holds(name, harness, use, scope, audience, queue, audit, hives=HIVES, packs=PACKS):
    """What holds a shared-scope install for one harness back: the same answer status
    --harness gives, from the queue and audit log at those paths. install.py refuses to write
    while this isn't empty."""
    return held(name, None, use, scope, audience, queue_items(queue), hives, packs=packs, audit=audit,
                harness=harness)


LIMITATIONS = ("copies already installed keep working until their owner removes them, work already "
               "under way isn't stopped, and MCP servers other packages use stay connected")


def revoke(e, name, release_id, reason, by, at=None, packs=PACKS):
    """Record that a person revoked a release: a new record that supersedes it, then an audit
    entry naming that record's digest. Returns the new entry.

    The record goes first, so a failure between the two writes leaves a revocation without
    its audit entry, which holds new use and which check reports, and never an audit entry
    naming a record that doesn't exist."""
    rpath = results_file(name, packs)
    found = [r for r in release_records(name, packs) if r["id"] == release_id]
    if not found:
        raise ValueError(f"no release record {release_id} in packs/{name}/results.jsonl")
    old = found[0]
    if "revoked" in old["package"]:
        raise ValueError(f"{release_id} is itself a revocation")
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("a revocation needs a reason")
    engine = type(e).package_revoke.__globals__  # the engine's own module, with its run marks
    engine["outside_runs"]()  # its refusals come before anything is written
    by = engine["actor_id"](by or e.actor)
    at = at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    pkg = dict(old["package"], revoked={"by": by, "at": at, "reason": reason, "limitations": LIMITATIONS})
    entry = {"id": next_id(rpath, at[:10], name), "at": at, "kind": "release",
             "subject": old["subject"], "outcome": "failed", "supersedes": release_id,
             "summary": f"{old['subject']} revoked for {pkg['use']!r} for {pkg['scope']} {pkg['audience']}: "
                        "new use is held",
             "evidence": [{"kind": "note", "text": f"revoked by {by}: {reason}"}],
             "package": pkg}
    append(rpath, entry)
    try:
        e.package_revoke(pkg["config"], digest(entry), by)
    except engine["EngineError"] as err:
        raise ValueError(f"{entry['id']} is recorded and new use is held, but its audit entry wasn't written "
                         f"({err}); package_approval.py --audit PATH check reports it") from err
    return entry


def revocations(packs=PACKS):
    """Every pack's revocation records: (relative path, record) pairs."""
    out = []
    for path in sorted(Path(packs).glob("*/results.jsonl")):
        for r in release_records(path.parent.name, packs):
            if "revoked" in r["package"]:
                out.append((path.parent.relative_to(Path(packs).parent) / "results.jsonl", r))
    return out


def check_revocations(audit, packs=PACKS):
    """A revocation record and its package.revoked audit entry, each without the other. The
    audit log is taken to cover these packs only: an entry for packs kept elsewhere shows up
    as matching no record."""
    errs, logged = [], {}
    for n, line in enumerate(Path(audit).read_text().splitlines(), 1):
        if line.strip():
            try:
                a = json.loads(line)
            except json.JSONDecodeError:
                errs.append(f"{Path(audit).name} line {n}: not a JSON object")
                continue
            if isinstance(a, dict) and a.get("kind") == "package.revoked":
                logged.setdefault(a.get("record"), []).append((n, a))
    recorded = set()
    for rel, r in revocations(packs):
        d = digest(r)
        recorded.add(d)
        if not any(a.get("package") == r["package"]["config"] for _, a in logged.get(d, [])):
            errs.append(f"{rel}: revocation {r['id']} has no package.revoked entry in {Path(audit).name}; "
                        "new use is held, but who revoked it isn't in the audit log")
    for d, entries in logged.items():
        if d not in recorded:
            for n, _ in entries:
                errs.append(f"{Path(audit).name} line {n}: package.revoked names record {d}, "
                            "which matches no revocation record under packs/")
    return errs


def check(packs=PACKS, audit=None):
    """Every pack's release records against knowledge-hive's results format and, given an
    audit log, the log against check_audit.py, its approval anchor included, and every
    revocation against its package.revoked entry: (errors, files)."""
    errs, files = [], sorted(Path(packs).glob("*/results.jsonl"))
    for path in files:
        rel = path.relative_to(Path(packs).parent)
        ck.check_results(path, lambda m, rel=rel: errs.append(m.replace("results.jsonl", str(rel), 1)))
    if audit is not None:
        errs += ck.check_audit.check(audit)
        errs += check_revocations(audit, packs)
    return errs, len(files)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Approve a specific package for specific people.")
    run = engine_module()
    ap.add_argument("--state-dir", default=str(run.DEFAULT_STATE_DIR), help="Where run records live")
    ap.add_argument("--queue-dir", help="Where queue items live (default: queue/ beside --state-dir)")
    ap.add_argument("--audit", metavar="PATH", help="The audit log (default: audit.jsonl beside --state-dir)")
    sub = ap.add_subparsers(dest="command", required=True)
    for name in ("request", "status", "record"):
        p = sub.add_parser(name)
        p.add_argument("pack")
        where = p.add_mutually_exclusive_group(required=True)
        where.add_argument("--harness", help="An install approval: the one harness install.py writes for, "
                                             "e.g. claude-code")
        where.add_argument("--target", help="A package approval: an export target under targets/, e.g. codex")
        p.add_argument("--use", required=True, help="The use the approval covers, in a sentence")
        p.add_argument("--scope", required=True, choices=SCOPES)
        p.add_argument("--audience", required=True, help="Who it is for, as an opaque ID such as a project or group")
        if name in ("request", "record"):
            p.add_argument("--owner", required=True, help="The accountable owner, as an opaque ID")
        if name == "request":
            p.add_argument("--review", required=True, help="The independent review, such as a PR with its Patricia verdict")
        if name == "status":
            p.add_argument("--dir", help="A project to look for the install record in")
    p = sub.add_parser("revoke")
    p.add_argument("pack")
    p.add_argument("--release", required=True, help="The release record's id in packs/<pack>/results.jsonl")
    p.add_argument("--reason", required=True)
    p.add_argument("--by", help="Who revokes, as an opaque ID (default: $WORKFLOWS_HIVE_ACTOR)")
    sub.add_parser("check", help="Check every pack's release records against knowledge-hive's results format, "
                                 "and against the audit log when --audit is given")
    args = ap.parse_args(argv)
    if args.command == "check":
        if args.audit and not Path(args.audit).is_file():
            print(f"FAIL  no audit log at {args.audit}")
            return 1
        errs, files = check(audit=args.audit)
        for err in errs:
            print(f"FAIL  {err}")
        if not errs:
            print(f"OK  {files} pack release record file{'' if files == 1 else 's'} valid"
                  + (f", {args.audit} whole and revocations match it" if args.audit else ""))
        return 1 if errs else 0
    e = run.Engine(args.state_dir, audit=args.audit, actor=os.environ.get("WORKFLOWS_HIVE_ACTOR"),
                   queue=args.queue_dir, log=lambda *_: None)
    try:
        if args.command == "request":
            item = request(e, args.pack, args.target, args.use, args.scope, args.audience, args.owner, args.review,
                           harness=args.harness)
            print(f"asked: {item['id']}; a person answers it with review_queue.py approve or deny")
            return 0
        if args.command == "record":
            entry = record(args.pack, args.target, args.use, args.scope, args.audience, args.owner, e.items(None),
                           audit=e.audit_path, harness=args.harness)
            print(f"recorded {entry['id']} in packs/{args.pack}/results.jsonl")
            return 0
        if args.command == "revoke":
            run.answering_here("cli")
            entry = revoke(e, args.pack, args.release, args.reason, run.actor_id(args.by or e.actor))
            print(f"revoked {args.release} with {entry['id']}: new use is held. {LIMITATIONS.capitalize()}.")
            return 0
        rows = states(args.pack, args.target, args.use, args.scope, args.audience, e.items(None), args.dir,
                      audit=e.audit_path, harness=args.harness)
        for state, text in rows:
            print(run.plain(f"{state:<13} {text}"))
        return 0 if rows[1][1].startswith("yes") else 1
    except (ValueError, run.EngineError) as err:
        print(run.plain(str(err)), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
