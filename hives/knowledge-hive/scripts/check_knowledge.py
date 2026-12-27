#!/usr/bin/env python3
"""Check a product's knowledge/ directory against the formats in DESIGN.md.

Checks STATE.md (frontmatter, the five sections in order, the Components and References
tables, the numbered lists), every memory entry, results.jsonl, ledger.jsonl and
audit.jsonl, whose chain check_audit.py checks. It also
scans every file for things that must never be written down: secrets, email addresses
and phone numbers. That scan is a heuristic, not a guarantee.

With no arguments it checks this hive's template and worked examples, which is what CI
runs. Pass one or more knowledge/ directories to check a product's.

Standard library only.

Usage:
  python3 scripts/check_knowledge.py
  python3 scripts/check_knowledge.py /path/to/product/knowledge
"""
import datetime
import importlib.util
import json
import math
import re
import sys
from pathlib import Path

HIVE = Path(__file__).resolve().parent.parent


def load_check_audit():
    """check_audit.py beside this script, loaded by path so it never shadows another module."""
    spec = importlib.util.spec_from_file_location("check_audit", HIVE / "scripts" / "check_audit.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check_audit = load_check_audit()

KEBAB = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
STATUSES = {"planning", "building", "live", "paused", "retired"}
SECTIONS = ["Summary", "Components", "References", "Open work", "How to resume"]
COMPONENT_STATES = {"built", "live", "partial", "missing"}
MEMORY_TYPES = {"decision", "constraint", "preference", "reference"}
RESULT_KINDS = {"test", "run", "release", "check", "delivery", "eval"}
OUTCOMES = {"passed", "failed", "partial"}
EVIDENCE = {"link": "url", "command": "command", "file": "path", "run": "runId", "task": "taskId", "note": "text"}
RESULT_REQUIRED = ("id", "at", "kind", "subject", "outcome", "summary", "evidence")
EVAL_FIELDS = {"passport", "version", "pins", "suite", "commit", "deployment", "baseline", "runs", "findings"}
EVAL_REQUIRED = ("passport", "pins", "suite", "baseline", "runs", "findings")
RUN_FIELDS = {"met", "ran", "of", "missed", "errored", "usd", "seconds"}
# What a trust evaluation can find, in docs/assurance-loop.md's terms. Drift, and an eval
# that couldn't run, fail it; the other two are flags for a person.
FINDINGS = ("drift", "unconfirmed-miss", "cost", "not-run")
LEDGER_FIELDS = {"at", "basis", "usd", "tokens", "tokenDetail", "runId", "step", "passport",
                 "capability", "provider", "api", "model", "client", "taskId", "evaluation",
                 "servedModel", "requestId", "usage", "missing"}
# Parts of a call's tokens, each inside the total it is listed with, never added on top.
TOKEN_PARTS = {"cacheRead": "input", "cacheWrite": "input", "reasoning": "output"}
# Why a fact about a call is missing: the provider doesn't offer it, it does and we didn't
# keep it, or it should arrive later (docs/ai-spend/accounting.md).
MISSING_REASONS = ("not-exposed", "not-collected", "pending")
IDENTIFIER = re.compile(r"[A-Za-z0-9_.:/@-]{1,128}")
USAGE_NAME = re.compile(r"[a-z0-9_]{1,64}")

# Patterns for values that must never be committed. Heuristics: they catch the common
# shapes, not every secret.
NEVER = [
    ("a private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("an API key or token", re.compile(
        r"\b(sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
        r"|xox[abprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{30,})")),
    ("a bearer token", re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{20,}")),
    # Tried only where a name starts, so that a long text takes time in line with its length.
    ("an email address", re.compile(r"(?<![A-Za-z0-9._%+-])(?=[.%+-]*[A-Za-z0-9_])[A-Za-z0-9._%+-]+"
                                    r"@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b(?!:)")),
    ("a phone number", re.compile(r"(?<![\w/.-])\+\d[\d ().-]{8,}\d")),
]
# A calendar date. A "phone number" that contains one, like "+100 (2026-08-20)", isn't.
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def is_date(value):
    if not isinstance(value, str):
        return False
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        return False
    return bool(DATE.fullmatch(value))


def is_datetime(value, utc=False):
    if not isinstance(value, str) or not DATE.match(value) or value[10:11] != "T":
        return False
    try:
        dt = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    if utc:
        return dt.utcoffset() == datetime.timedelta(0)
    return dt.tzinfo is not None


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def integer(value):
    return isinstance(value, int) and not isinstance(value, bool)


def frontmatter(text):
    """Split '---' YAML frontmatter of plain `key: value` lines from the body."""
    lines = text.removeprefix("\ufeff").split("\n")
    if not lines or lines[0].strip() != "---":
        return None, text, ["missing YAML frontmatter (the file must start with ---)"]
    fields, errors = {}, []
    for i, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            return fields, "\n".join(lines[i + 1:]), errors
        if not line.strip():
            continue
        m = re.fullmatch(r"([A-Za-z][A-Za-z0-9_-]*):\s*(.*?)\s*", line)
        if not m:
            errors.append(f"frontmatter line {i + 1} isn't a plain 'key: value' line")
            continue
        key, value = m.groups()
        if key in fields:
            errors.append(f"frontmatter key '{key}' appears twice")
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        fields[key] = value
    return None, text, ["frontmatter is never closed with ---"]


def table(lines, header, where, err):
    """Parse the Markdown table in lines, check its header, and return its rows."""
    rows = [l.strip() for l in lines if l.strip().startswith("|")]
    if len(rows) < 2:
        err(f"{where}: needs a table with columns {', '.join(header)}")
        return []
    cells = lambda row: [c.strip() for c in row.strip("|").split("|")]
    if cells(rows[0]) != header:
        err(f"{where}: table columns must be {', '.join(header)}")
        return []
    if not all(re.fullmatch(r":?-{3,}:?", c) for c in cells(rows[1])):
        err(f"{where}: the second table row must be the --- separator")
        return []
    body = [cells(r) for r in rows[2:]]
    for n, r in enumerate(body, start=1):
        if len(r) != len(header) or not all(r):
            err(f"{where}: row {n} must fill all {len(header)} columns")
    return body


def numbered(lines, where, err, allow_none):
    text = [l for l in lines if l.strip()]
    if allow_none and [l.strip() for l in text] == ["None."]:
        return
    items = [l for l in text if re.match(r"\d+\.\s+\S", l)]
    if not items:
        err(f"{where}: needs a numbered list" + (" (or the line 'None.')" if allow_none else ""))
        return
    if any(re.match(r"\d+\.\s+~~", l) for l in items):
        err(f"{where}: remove done items instead of striking them through")
    if any(not l.startswith(f"{i}. ") for i, l in enumerate(items, start=1)):
        err(f"{where}: number the items 1, 2, 3 in order")


def read(path):
    return path.read_text(encoding="utf-8")


def check_state(path, err):
    fields, body, problems = frontmatter(read(path))
    for p in problems:
        err(f"STATE.md: {p}")
    if fields is None:
        return
    for key in sorted(set(fields) - {"name", "summary", "status", "updated", "ledger"}):
        err(f"STATE.md: unknown frontmatter key '{key}'")
    for key in ("name", "summary", "status", "updated"):
        if not fields.get(key):
            err(f"STATE.md: frontmatter needs '{key}'")
    if fields.get("name") and not KEBAB.fullmatch(fields["name"]):
        err("STATE.md: name must be kebab-case")
    if fields.get("status") and fields["status"] not in STATUSES:
        err(f"STATE.md: status must be one of {', '.join(sorted(STATUSES))}")
    if fields.get("updated") and not is_date(fields["updated"]):
        err("STATE.md: updated must be a date, YYYY-MM-DD")
    if "ledger" in fields and not fields["ledger"]:
        err("STATE.md: ledger, when present, must say where the ledger is")

    lines = body.split("\n")
    titles = [l[2:].strip() for l in lines if l.startswith("# ")]
    if len(titles) != 1:
        err("STATE.md: needs exactly one top-level '# ' heading, the product's name")
    heads = [(i, l[3:].strip()) for i, l in enumerate(lines) if l.startswith("## ")]
    if [h for _, h in heads] != SECTIONS:
        err(f"STATE.md: sections must be exactly, in order: {', '.join(SECTIONS)}")
        return
    sections = {}
    for n, (i, h) in enumerate(heads):
        end = heads[n + 1][0] if n + 1 < len(heads) else len(lines)
        sections[h] = lines[i + 1:end]
    if not any(l.strip() for l in sections["Summary"]):
        err("STATE.md: Summary is empty")
    for row in table(sections["Components"], ["Component", "State", "Note"], "STATE.md Components", err):
        if len(row) == 3 and row[1] not in COMPONENT_STATES:
            err(f"STATE.md Components: state '{row[1]}' must be one of {', '.join(sorted(COMPONENT_STATES))}")
    table(sections["References"], ["Reference", "Kind", "Where"], "STATE.md References", err)
    numbered(sections["Open work"], "STATE.md Open work", err, allow_none=True)
    numbered(sections["How to resume"], "STATE.md How to resume", err, allow_none=False)


def check_memory(path, err):
    where = f"memory/{path.name}"
    fields, body, problems = frontmatter(read(path))
    for p in problems:
        err(f"{where}: {p}")
    if fields is None:
        return
    keys = ("name", "description", "type", "updated", "source")
    for key in sorted(set(fields) - set(keys)):
        err(f"{where}: unknown frontmatter key '{key}'")
    for key in keys:
        if not fields.get(key):
            err(f"{where}: frontmatter needs '{key}'")
    if fields.get("name") and fields["name"] != path.stem:
        err(f"{where}: name '{fields['name']}' must equal the file name '{path.stem}'")
    if not KEBAB.fullmatch(path.stem):
        err(f"{where}: the file name must be a kebab-case slug")
    if fields.get("type") and fields["type"] not in MEMORY_TYPES:
        err(f"{where}: type must be one of {', '.join(sorted(MEMORY_TYPES))}")
    if fields.get("updated") and not is_date(fields["updated"]):
        err(f"{where}: updated must be a date, YYYY-MM-DD")
    if not body.strip():
        err(f"{where}: the entry has no body")
    if fields.get("type") in ("decision", "constraint"):
        for label in ("**Why:**", "**How to apply:**"):
            if label not in body:
                err(f"{where}: a {fields['type']} must include {label}")


def jsonl(path, err):
    """Yield (line number, object) for each line, reporting lines that aren't objects."""
    text = read(path)
    if text and not text.endswith("\n"):
        err(f"{path.name}: must end with a newline")
    for n, line in enumerate(text.split("\n")[:-1] if text else [], start=1):
        if not line.strip():
            err(f"{path.name}:{n}: blank line")
            continue
        try:
            obj = json.loads(line)
        except ValueError as e:
            err(f"{path.name}:{n}: not valid JSON ({e})")
            continue
        if not isinstance(obj, dict):
            err(f"{path.name}:{n}: each line must be a JSON object")
            continue
        yield n, obj


def check_results(path, err):
    seen = set()
    for n, r in jsonl(path, err):
        at = f"results.jsonl:{n}"
        for key in sorted(set(r) - set(RESULT_REQUIRED) - {"supersedes", "eval", "team", "quality", "package"}):
            err(f"{at}: unknown field '{key}'")
        for key in RESULT_REQUIRED:
            if key not in r:
                err(f"{at}: missing '{key}'")
        for key in ("id", "subject", "summary"):
            if key in r and (not isinstance(r[key], str) or not r[key].strip()):
                err(f"{at}: {key} must be a non-empty string")
        rid = r.get("id")
        if isinstance(rid, str):
            if rid in seen:
                err(f"{at}: id '{rid}' is already used")
        if "at" in r and not (is_date(r["at"]) or is_datetime(r["at"])):
            err(f"{at}: at must be an ISO 8601 date or a date-time with a time zone")
        if "kind" in r and not (isinstance(r["kind"], str) and r["kind"] in RESULT_KINDS):
            err(f"{at}: kind must be one of {', '.join(sorted(RESULT_KINDS))}")
        if "outcome" in r and not (isinstance(r["outcome"], str) and r["outcome"] in OUTCOMES):
            err(f"{at}: outcome must be one of {', '.join(sorted(OUTCOMES))}")
        if "supersedes" in r and not (isinstance(r["supersedes"], str) and r["supersedes"] in seen):
            err(f"{at}: supersedes must name an earlier result's id")
        ev = r.get("evidence")
        if "evidence" in r and (not isinstance(ev, list) or not ev):
            err(f"{at}: evidence must be a non-empty list")
        elif isinstance(ev, list):
            for i, e in enumerate(ev):
                kind = e.get("kind") if isinstance(e, dict) else None
                field = EVIDENCE.get(kind) if isinstance(kind, str) else None
                if not field:
                    err(f"{at}: evidence[{i}].kind must be one of {', '.join(EVIDENCE)}")
                elif set(e) != {"kind", field} or not isinstance(e[field], str) or not e[field].strip():
                    err(f"{at}: evidence[{i}] of kind {e['kind']} needs exactly a non-empty '{field}'")
        if (r.get("kind") == "eval") != ("eval" in r):
            err(f"{at}: an eval result needs an eval object, and only an eval result has one")
        elif "eval" in r:
            check_eval(r["eval"], r.get("outcome"), at, err)
        if "team" in r and r.get("kind") != "check":
            err(f"{at}: only a check result has a team object")
        elif "team" in r:
            check_team(r["team"], r.get("outcome"), at, err)
        if "quality" in r and (r.get("kind") != "check" or "team" in r):
            err(f"{at}: only a check result has a quality object, and not with a team object")
        elif "quality" in r:
            check_quality(r["quality"], r.get("outcome"), at, err)
        if "package" in r and r.get("kind") != "release":
            err(f"{at}: only a release result has a package object")
        elif "package" in r:
            check_package(r["package"], r.get("outcome"), r.get("supersedes"), at, err)
        if isinstance(rid, str):
            seen.add(rid)


def check_eval(e, outcome, at, err):
    """A trust evaluation's record: the passport and pins it ran against, each run's score
    and cost, and what it found."""
    if not isinstance(e, dict):
        err(f"{at}: eval must be an object")
        return
    for key in sorted(set(e) - EVAL_FIELDS):
        err(f"{at}: eval has unknown field '{key}'")
    for key in EVAL_REQUIRED:
        if key not in e:
            err(f"{at}: eval is missing '{key}'")
    if "passport" in e and not (isinstance(e["passport"], str) and KEBAB.fullmatch(e["passport"])):
        err(f"{at}: eval.passport must be a passport's kebab-case name")
    if "version" in e and not (integer(e["version"]) and e["version"] >= 1):
        err(f"{at}: eval.version must be an integer of at least 1")
    if "pins" in e and not (isinstance(e["pins"], str) and check_audit.DIGEST.fullmatch(e["pins"])):
        err(f"{at}: eval.pins must be sha256: followed by 64 lowercase hex digits")
    for key in ("suite", "deployment"):
        if key in e and (not isinstance(e[key], str) or not e[key].strip()):
            err(f"{at}: eval.{key} must be a non-empty string")
    if "commit" in e and not (isinstance(e["commit"], str) and re.fullmatch(r"[0-9a-f]{7,40}", e["commit"])):
        err(f"{at}: eval.commit must be a git commit hash")
    if "baseline" in e and e["baseline"] is not None and (not isinstance(e["baseline"], str) or not e["baseline"]):
        err(f"{at}: eval.baseline must be the id of the result it was compared with, or null")
    runs = e.get("runs")
    if "runs" in e and not (isinstance(runs, list) and 1 <= len(runs) <= 2):
        err(f"{at}: eval.runs must list one run, or two when the first drifted")
    elif isinstance(runs, list):
        for i, run in enumerate(runs):
            check_run(run, f"{at}: eval.runs[{i}]", err)
    findings = e.get("findings")
    if "findings" in e and not (isinstance(findings, list) and len(set(map(str, findings))) == len(findings)
                                and all(f in FINDINGS for f in findings)):
        err(f"{at}: eval.findings must list each of {', '.join(FINDINGS)} at most once")
    elif isinstance(findings, list):
        if isinstance(runs, list) and "not-run" not in findings and any(
                isinstance(r, dict) and (r.get("errored") or r.get("ran") != r.get("of")) for r in runs):
            err(f"{at}: an eval with a case that didn't run or got no answer must find not-run")
        want = "failed" if {"drift", "not-run"} & set(findings) else "partial" if findings else "passed"
        if outcome in OUTCOMES and outcome != want:
            err(f"{at}: an eval that found {', '.join(findings) or 'nothing'} has outcome {want}, not {outcome}")


TEAM_FIELDS = {"team", "version", "config", "commit", "met", "of", "missed", "unsupported"}


def check_team(t, outcome, at, err):
    """An agent team's check (agents-hive's team.py): the team, the configuration it tested,
    the cases it met and missed, and the required limits nothing enforced. It passed only
    with nothing missed and nothing unsupported."""
    if not isinstance(t, dict):
        err(f"{at}: team must be an object")
        return
    for key in sorted(set(t) - TEAM_FIELDS):
        err(f"{at}: team has unknown field '{key}'")
    for key in sorted(TEAM_FIELDS - {"commit"}):
        if key not in t:
            err(f"{at}: team is missing '{key}'")
    if "team" in t and not (isinstance(t["team"], str) and KEBAB.fullmatch(t["team"])):
        err(f"{at}: team.team must be a team's kebab-case name")
    if "version" in t and not (integer(t["version"]) and t["version"] >= 1):
        err(f"{at}: team.version must be an integer of at least 1")
    if "config" in t and not (isinstance(t["config"], str) and check_audit.DIGEST.fullmatch(t["config"])):
        err(f"{at}: team.config must be sha256: followed by 64 lowercase hex digits")
    if "commit" in t and not (isinstance(t["commit"], str) and re.fullmatch(r"[0-9a-f]{7,40}", t["commit"])):
        err(f"{at}: team.commit must be a git commit hash")
    lists = [t.get(k) for k in ("missed", "unsupported")]
    if not all(isinstance(v, list) and all(isinstance(x, str) and x for x in v) for v in lists):
        err(f"{at}: team.missed and team.unsupported must list case ids and limit names")
        return
    met, of = t.get("met"), t.get("of")
    if not (integer(met) and integer(of) and of >= 1 and met + len(t["missed"]) == of):
        err(f"{at}: team.met and team.missed must account for every one of team.of's cases")
    want = "failed" if t["missed"] or t["unsupported"] else "passed"
    if outcome in OUTCOMES and outcome != want:
        err(f"{at}: a team check that missed {len(t['missed'])} cases with {len(t['unsupported'])} required "
            f"limits unenforced has outcome {want}, not {outcome}")


PACKAGE_FIELDS = {"package", "version", "config", "target", "harness", "scope", "audience", "use", "owner",
                  "publisher", "components", "closure", "access", "enforcement", "item", "revoked"}
# A release names either the export target its package was approved for, or the one harness
# its native install was approved for (plugins-hive's DESIGN.md, #528); never both.
PACKAGE_WHERE = ("target", "harness")
PACKAGE_SCOPES = ("personal", "project", "organization")
COMPONENT_FIELDS = {"kind", "name", "digest", "category"}


def check_package(p, outcome, supersedes, at, err):
    """A package release and its approval (plugins-hive's package_approval.py): the exact
    contents, export target or install harness, audience and use a person approved through the review queue, and, on a
    later record that supersedes it, the revocation. An approved release passed; a revoked one
    failed, superseding the release it revokes."""
    if not isinstance(p, dict):
        err(f"{at}: package must be an object")
        return
    for key in sorted(set(p) - PACKAGE_FIELDS):
        err(f"{at}: package has unknown field '{key}'")
    for key in sorted(PACKAGE_FIELDS - {"revoked", *PACKAGE_WHERE}):
        if key not in p:
            err(f"{at}: package is missing '{key}'")
    if sum(k in p for k in PACKAGE_WHERE) != 1:
        err(f"{at}: package names either its export target or its install harness, not both or neither")
    if "package" in p and not (isinstance(p["package"], str) and KEBAB.fullmatch(p["package"])):
        err(f"{at}: package.package must be a pack's kebab-case name")
    for key in ("config", "item"):
        if key in p and not (isinstance(p[key], str) and check_audit.DIGEST.fullmatch(p[key])):
            err(f"{at}: package.{key} must be sha256: followed by 64 lowercase hex digits")
    for key in ("version", "target", "harness", "use", "enforcement"):
        if key in p and (not isinstance(p[key], str) or not p[key].strip()):
            err(f"{at}: package.{key} must be a non-empty string")
    if "scope" in p and p["scope"] not in PACKAGE_SCOPES:
        err(f"{at}: package.scope must be one of {', '.join(PACKAGE_SCOPES)}")
    for key in ("owner", "audience"):
        if key in p and not check_audit.opaque(p[key]):
            err(f"{at}: package.{key} must be an opaque ID, never a name or an email")
    pub = p.get("publisher")
    if "publisher" in p and not (isinstance(pub, dict) and set(pub) == {"source", "commit"}
                                 and isinstance(pub["source"], str) and pub["source"]
                                 and (pub["commit"] is None or (isinstance(pub["commit"], str)
                                                                and re.fullmatch(r"[0-9a-f]{7,40}", pub["commit"])))):
        err(f"{at}: package.publisher must hold its source and its commit (a git hash, or null)")
    comps = p.get("components")
    if "components" in p and not (isinstance(comps, list) and comps and all(
            isinstance(c, dict) and set(c) == COMPONENT_FIELDS
            and all(isinstance(c[k], str) and c[k] for k in COMPONENT_FIELDS)
            and check_audit.DIGEST.fullmatch(c["digest"]) for c in comps)):
        err(f"{at}: package.components must list each component's kind, name, digest and category")
    for key in ("closure", "access"):
        if key in p and not (isinstance(p[key], list) and all(isinstance(x, (str, dict)) and x for x in p[key])):
            err(f"{at}: package.{key} must be a list")
    rev = p.get("revoked")
    if "revoked" in p and not (isinstance(rev, dict) and set(rev) == {"by", "at", "reason", "limitations"}
                               and check_audit.opaque(rev["by"]) and is_datetime(rev["at"])
                               and all(isinstance(rev[k], str) and rev[k].strip() for k in ("reason", "limitations"))):
        err(f"{at}: package.revoked must hold by (an opaque ID), at, reason and limitations")
    want = "failed" if "revoked" in p else "passed"
    if outcome in OUTCOMES and outcome != want:
        err(f"{at}: a {'revoked' if 'revoked' in p else 'approved'} package release has outcome {want}, not {outcome}")
    if "revoked" in p and not supersedes:
        err(f"{at}: a revocation supersedes the release it revokes")


QUALITY_FIELDS = {"quality", "version", "config", "commit", "judges", "owner", "candidate", "pins", "evaluator",
                  "boundary", "states", "of", "score", "interval", "bar", "labelled", "disagree", "critical",
                  "review", "sources", "gaps"}
QUALITY_STATES = ("accepted", "rejected", "error", "not-run", "unknown")


def check_quality(g, outcome, at, err):
    """A quality evaluation's result (agents-hive's quality.py): what it judged and with
    what, each task's state counted apart, the score and its interval against the bar, the
    agreement with people's labels, and why a person must review. Never the outputs or
    tasks themselves. It passed only with nothing to review, every task decided, no
    critical criterion missed and its interval clear of the bar, and failed with a
    critical criterion missed or nothing decided."""
    if not isinstance(g, dict):
        err(f"{at}: quality must be an object")
        return
    for key in sorted(set(g) - QUALITY_FIELDS):
        err(f"{at}: quality has unknown field '{key}'")
    for key in sorted(QUALITY_FIELDS - {"commit"}):
        if key not in g:
            err(f"{at}: quality is missing '{key}'")
    if "quality" in g and not (isinstance(g["quality"], str) and KEBAB.fullmatch(g["quality"])):
        err(f"{at}: quality.quality must be an evaluation's kebab-case name")
    if "version" in g and not (integer(g["version"]) and g["version"] >= 1):
        err(f"{at}: quality.version must be an integer of at least 1")
    if "config" in g and not (isinstance(g["config"], str) and check_audit.DIGEST.fullmatch(g["config"])):
        err(f"{at}: quality.config must be sha256: followed by 64 lowercase hex digits")
    if "commit" in g and not (isinstance(g["commit"], str) and re.fullmatch(r"[0-9a-f]{7,40}", g["commit"])):
        err(f"{at}: quality.commit must be a git commit hash")
    for key in ("judges", "owner", "boundary"):
        if key in g and (not isinstance(g[key], str) or not g[key].strip()):
            err(f"{at}: quality.{key} must be a non-empty string")
    for key in ("candidate", "pins", "evaluator"):
        if key in g and not (isinstance(g[key], dict) and g[key]):
            err(f"{at}: quality.{key} must be a non-empty object")
    states = g.get("states")
    if not (isinstance(states, dict) and set(states) == set(QUALITY_STATES)
            and all(integer(v) and v >= 0 for v in states.values())):
        err(f"{at}: quality.states must count each of {', '.join(QUALITY_STATES)}, kept apart")
        return
    lists = [g.get(k) for k in ("critical", "review", "sources", "gaps")]
    if not all(isinstance(v, list) and all(isinstance(x, str) and x for x in v) for v in lists):
        err(f"{at}: quality.critical, review, sources and gaps must list non-empty strings")
        return
    of, decided = g.get("of"), states["accepted"] + states["rejected"]
    if not (integer(of) and of >= 1 and sum(states.values()) == of):
        err(f"{at}: quality.states must account for every one of quality.of's tasks")
    bar, score, interval = g.get("bar"), g.get("score"), g.get("interval")
    if not (number(bar) and 0 < bar <= 1):
        err(f"{at}: quality.bar must be a share above 0 and at most 1")
        return
    if decided and not (number(score) and 0 <= score <= 1 and isinstance(interval, list) and len(interval) == 2
                        and all(number(x) and 0 <= x <= 1 for x in interval) and interval[0] <= score <= interval[1]):
        err(f"{at}: quality.score and quality.interval must be shares, the score inside its interval")
        return
    if not decided and (score is not None or interval is not None):
        err(f"{at}: with no task decided, quality.score and quality.interval are null")
    for key in ("labelled", "disagree"):
        if not (integer(g.get(key)) and g[key] >= 0):
            err(f"{at}: quality.{key} must be a count")
            return
    if g["disagree"] > g["labelled"] or g["labelled"] > decided:
        err(f"{at}: quality.disagree is at most quality.labelled, which is at most the tasks decided")
    undecided = of - decided if integer(of) else 0
    if g["critical"] or not decided:
        want = "failed"
    elif not g["review"] and not undecided and interval[0] >= bar:
        want = "passed"
    else:
        want = None  # partial, or failed when its interval falls below the bar
    if outcome == "passed" and want != "passed":
        err(f"{at}: a quality evaluation with something to review, a task undecided or an interval reaching below "
            "its bar can't have outcome passed")
    elif want == "failed" and outcome in OUTCOMES and outcome != "failed":
        err(f"{at}: a quality evaluation that missed a critical criterion or decided nothing has outcome failed, "
            f"not {outcome}")


def check_run(run, where, err):
    if not isinstance(run, dict):
        err(f"{where} must be an object")
        return
    for key in sorted(set(run) - RUN_FIELDS):
        err(f"{where} has unknown field '{key}'")
    for key in ("met", "ran", "of", "missed", "usd"):
        if key not in run:
            err(f"{where} is missing '{key}'")
    met, ran, of = run.get("met"), run.get("ran"), run.get("of")
    if not (all(integer(v) for v in (met, ran, of)) and 0 <= met <= ran <= of and of >= 1):
        err(f"{where}: met, ran and of must be integers with 0 <= met <= ran <= of, and of at least 1")
    def ids(value):
        return isinstance(value, list) and all(isinstance(m, str) and m for m in value) and len(set(value)) == len(value)

    missed, errored = run.get("missed"), run.get("errored", [])
    if not ids(missed):
        err(f"{where}: missed must list the ids of the cases it missed")
    elif not ids(errored) or set(errored) & set(missed):
        err(f"{where}: errored must list the ids of the cases that got no answer, none of them missed")
    elif integer(met) and integer(ran) and len(missed) + len(errored) != ran - met:
        err(f"{where}: missed and errored must name each case that ran and wasn't met ({ran - met})")
    for key in ("usd", "seconds"):
        if key in run and (not number(run[key]) or run[key] < 0):
            err(f"{where}: {key} must be a non-negative number")


def usage_numbers(value, nested=True):
    """Whether value is a provider's usage as numbers alone, so no reply's text can be in it."""
    return isinstance(value, dict) and bool(value) and all(
        USAGE_NAME.fullmatch(k) and (number(v) or nested and usage_numbers(v, nested=False)) for k, v in value.items())


def check_missing(e, at, err):
    m = e["missing"]
    names = ("servedModel", "requestId", *TOKEN_PARTS)
    if not isinstance(m, dict) or not m or not all(k in names and v in MISSING_REASONS for k, v in m.items()):
        err(f"{at}: missing must give, for one or more of {', '.join(names)}, {', '.join(MISSING_REASONS[:-1])} "
            f"or {MISSING_REASONS[-1]}")
        return
    detail = e.get("tokenDetail")
    for key in sorted(m):
        if key in e or isinstance(detail, dict) and key in detail:
            err(f"{at}: {key} is given, so it can't be missing")


def check_ledger(path, err):
    for n, e in jsonl(path, err):
        at = f"{path.name}:{n}"
        for key in sorted(set(e) - LEDGER_FIELDS):
            err(f"{at}: unknown field '{key}'")
        if not is_datetime(e.get("at"), utc=True):
            err(f"{at}: at must be an ISO 8601 date-time in UTC")
        if not (isinstance(e.get("basis"), str) and e["basis"] in ("metered", "estimated")):
            err(f"{at}: basis must be metered or estimated")
        if "usd" not in e and "tokens" not in e:
            err(f"{at}: needs usd, tokens or both")
        if "usd" in e and (not number(e["usd"]) or e["usd"] < 0):
            err(f"{at}: usd must be a non-negative number")
        if "tokens" in e and (not integer(e["tokens"]) or e["tokens"] < 0):
            err(f"{at}: tokens must be a non-negative integer")
        if "tokenDetail" in e:
            d = e["tokenDetail"]
            if (not isinstance(d, dict) or not {"input", "output"} <= set(d) <= {"input", "output", *TOKEN_PARTS}
                    or not all(integer(v) and v >= 0 for v in d.values())):
                err(f"{at}: tokenDetail must be {{input, output}}, with optional cacheRead, cacheWrite and "
                    "reasoning, all non-negative integers")
            else:
                if e.get("tokens") != d["input"] + d["output"]:
                    err(f"{at}: tokenDetail input and output must add up to tokens")
                for total in ("input", "output"):
                    parts = [p for p, of in TOKEN_PARTS.items() if of == total and p in d]
                    if sum(d[p] for p in parts) > d[total]:
                        err(f"{at}: tokenDetail {' and '.join(parts)} must fit inside {total}")
        for key in ("servedModel", "requestId"):
            if key in e and not (isinstance(e[key], str) and IDENTIFIER.fullmatch(e[key])):
                err(f"{at}: {key} must be an identifier of up to 128 letters, digits and _ . : / @ -")
        if "usage" in e and not usage_numbers(e["usage"]):
            err(f"{at}: usage must hold only named numbers, or groups of them")
        if "missing" in e:
            check_missing(e, at, err)
        for key in ("runId", "step", "passport", "capability", "provider", "api", "model", "client", "taskId",
                    "evaluation"):
            if key in e and (not isinstance(e[key], str) or not e[key]):
                err(f"{at}: {key} must be a non-empty string")


def check_audit_log(path, err):
    errors, _ = check_audit.check_text(read(path), path.name)
    for e in errors:
        err(e)


def scan(path, rel, err):
    """Report secrets and personal data. Returns False when the file can't be read as UTF-8."""
    try:
        text = read(path)
    except UnicodeDecodeError:
        err(f"{rel}: not UTF-8 text")
        return False
    except OSError as e:
        err(f"{rel}: can't be read ({e.strerror or e})")
        return False
    for what, pattern in NEVER:
        found = [m.group() for m in pattern.finditer(text)]
        if what == "a phone number":
            found = [m for m in found if not DATE.search(m)]
        if found:
            err(f"{rel}: looks like it contains {what}; knowledge/ must never hold one")
    return True


def check(knowledge):
    """All problems in one knowledge/ directory."""
    errors = []
    err = errors.append
    if not knowledge.is_dir():
        return [f"{knowledge} is not a directory"]
    state = knowledge / "STATE.md"
    known = {state, knowledge / "results.jsonl", knowledge / "ledger.jsonl", knowledge / "audit.jsonl"}
    unreadable = set()
    for f in sorted(p for p in knowledge.rglob("*") if p.is_file() or p.is_symlink()):
        if not scan(f, f.relative_to(knowledge), err):
            unreadable.add(f)
        if f not in known and f.parent != knowledge / "memory":
            err(f"{f.relative_to(knowledge)}: not part of the format")
        elif f.parent == knowledge / "memory" and f.suffix != ".md":
            err(f"{f.relative_to(knowledge)}: memory entries are .md files")
    if not state.is_file():
        err("STATE.md is missing")
    elif state not in unreadable:
        check_state(state, err)
    for f in sorted((knowledge / "memory").glob("*.md")):
        if f.is_file() and f not in unreadable:
            check_memory(f, err)
    for name, checker in (("results.jsonl", check_results), ("ledger.jsonl", check_ledger),
                          ("audit.jsonl", check_audit_log)):
        f = knowledge / name
        if f.is_file() and f not in unreadable:
            checker(f, err)
    return errors


def main():
    dirs = [Path(a) for a in sys.argv[1:]] or \
        [HIVE / "templates" / "knowledge"] + sorted(HIVE.glob("examples/*/knowledge"))
    fail = 0
    for d in dirs:
        root = HIVE.parent.parent
        label = d.resolve().relative_to(root) if root in d.resolve().parents else d
        errors = check(d)
        for e in errors:
            print(f"FAIL  {label}: {e}")
        fail |= bool(errors)
    if not fail:
        print(f"OK  {len(dirs)} knowledge directories valid")
    return fail


if __name__ == "__main__":
    sys.exit(main())
