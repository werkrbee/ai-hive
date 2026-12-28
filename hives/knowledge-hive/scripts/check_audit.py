#!/usr/bin/env python3
"""Check an audit log (audit.jsonl) against the format in DESIGN.md, and append to one.

An audit log is append-only and hash-chained. Each entry's hash is the SHA-256 of the
entry without its hash, as canonical JSON, and each entry's prev is the hash before it,
so an entry that was edited, removed, inserted or moved breaks the chain where it was
changed. This reports the first place the chain breaks, and every entry whose fields
don't fit the format. Given the run records (--runs), it also catches a log that ends
before a run's last entry, which a chain alone can't show, and the approval anchor beside
the log catches one that ends before its last package, team or quality entry.

The workflows-hive engine writes the log through append(), so the writer and this checker
share one definition of the format.

Standard library only.

Usage:
  python3 scripts/check_audit.py path/to/audit.jsonl
  python3 scripts/check_audit.py path/to/audit.jsonl --runs ~/.local/state/workflows-hive/runs
"""
import argparse
import contextlib
import datetime
import hashlib
import json
import os
import re
import stat
import sys
from pathlib import Path

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt

GENESIS = "sha256:" + "0" * 64
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
KEBAB = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}")
ACTOR = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:@/+-]{0,127}")

# Each kind, and the fields it needs beyond seq, at, prev, hash and kind.
KINDS = {
    "run.started": ("runId",),
    "run.completed": ("runId",),
    "run.failed": ("runId",),
    "run.cancelled": ("runId", "by"),
    "run.expired": ("runId",),
    "step.decided": ("runId", "step", "decision"),
    "step.ran": ("runId", "step"),
    "step.failed": ("runId", "step"),
    "budget.refused": ("runId",),
    "approval.answered": ("runId", "step", "decision", "by"),
    "escalation.raised": ("runId", "item"),
    "escalation.answered": ("runId", "item", "by", "via"),
    "drift.answered": ("item", "decision", "by", "via"),
    "turn.completed": ("runId", "turn"),
    "turn.failed": ("runId", "turn"),
    "delegation": ("runId", "step", "agent", "delegate", "grant", "context"),
    "rollback": ("by", "via", "record"),
    "drift": ("agent", "item"),
    "eval.ran": ("agent", "result"),
    "eval.flagged": ("agent", "item"),
    "team.requested": ("team", "item"),
    "team.answered": ("team", "item", "decision", "by", "via"),
    "quality.requested": ("quality", "item"),
    "quality.answered": ("quality", "item", "decision", "by", "via"),
    "package.requested": ("package", "item"),
    "package.answered": ("package", "item", "decision", "by", "via"),
    "package.revoked": ("package", "record", "by", "via"),
    "answer.refused": ("item", "decision", "by", "via", "why"),
}
DECISIONS = {"step.decided": {"allowed", "paused", "denied"}, "approval.answered": {"approved", "denied"},
             "drift.answered": {"approved", "denied"}, "team.answered": {"approved", "denied"},
             "quality.answered": {"approved", "denied"}, "package.answered": {"approved", "denied"},
             "answer.refused": {"approved", "denied"}}
FIELDS = {"seq", "at", "prev", "hash", "kind", "agent", "runId", "step", "turn", "action",
          "decision", "rules", "call", "by", "item", "via", "result", "record", "delegate", "grant",
          "context", "direction", "team", "quality", "package", "why", "verified", "finding"}
VIA = ("cli", "mcp", "a2a")  # how a human's answer came
WHY = ("not-named", "not-verified")  # why an answer was refused
# What a trust evaluation finds, by the kind of entry that sends it to the review queue.
FINDINGS = {"drift": ("drift",), "eval.flagged": ("unconfirmed-miss", "cost", "not-run")}
# The answers that can carry proof of who gave them, and how it was proved: an SSH key in a
# file or an agent, or one of the hardware type that reports a touch, or a PIN or biometric.
VERIFIABLE = ("team.answered", "quality.answered", "drift.answered")
METHODS = ("ssh-key", "ssh-sk-touch", "ssh-sk-pin")
PERSONAL = METHODS[1:]  # the ones that show a person acted, which "identity": "verified" needs
FINGERPRINT = re.compile(r"SHA256:[A-Za-z0-9+/]{43}")  # as ssh-keygen prints a key's


class AuditError(Exception):
    """An entry the log won't take, or a log that can't be appended to."""


def canonical(obj):
    """Canonical JSON: keys sorted, no insignificant whitespace, UTF-8."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def digest(obj):
    return "sha256:" + hashlib.sha256(canonical(obj)).hexdigest()


def entry_hash(entry):
    """An entry's hash: the digest of the entry without its hash."""
    return digest({k: v for k, v in entry.items() if k != "hash"})


def opaque(by):
    """Whether by can identify a person in the log: an opaque ID, not a name or an email."""
    return isinstance(by, str) and bool(ACTOR.fullmatch(by)) and not EMAIL.fullmatch(by)


def refusal(approval, by, method=None):
    """Why approval, an item's or a definition's {approvers, identity}, doesn't take an answer
    from by, as one of WHY, or None when it does. method is how a checked signature was made,
    one of METHODS (workflows-hive's signed_answers.py), or None with no such signature."""
    approval = approval if isinstance(approval, dict) else {}
    approvers = approval.get("approvers")
    if not isinstance(approvers, list) or by not in approvers:
        return "not-named"
    identity = approval.get("identity")
    proven = identity == "recorded" or (identity == "verified" and method in PERSONAL)
    return None if proven else "not-verified"


def utc(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z", value):
        return False
    try:
        datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def entry_problems(e):
    """What is wrong with one entry's fields, apart from the chain."""
    problems = []
    bad = problems.append
    for key in sorted(set(e) - FIELDS):
        bad(f"unknown field '{key}'")
    kind = e.get("kind") if isinstance(e.get("kind"), str) else None  # a list or object can't be looked up
    if kind not in KINDS:
        bad(f"kind must be one of {', '.join(KINDS)}")
    for key in ("seq", "at", "prev", "hash", "kind") + KINDS.get(kind, ()):
        if key not in e:
            bad(f"missing '{key}'")
    if "seq" in e and (not isinstance(e["seq"], int) or isinstance(e["seq"], bool) or e["seq"] < 1):
        bad("seq must be an integer of at least 1")
    if "at" in e and not utc(e["at"]):
        bad("at must be an ISO 8601 date-time in UTC")
    for key in ("prev", "hash", "call", "item", "record", "grant", "direction", "team", "quality", "package"):
        if key in e and not (isinstance(e[key], str) and DIGEST.fullmatch(e[key])):
            bad(f"{key} must be sha256: followed by 64 lowercase hex digits")
    for key in ("runId", "step", "turn", "action", "result"):
        if key in e and (not isinstance(e[key], str) or not e[key]):
            bad(f"{key} must be a non-empty string")
    if "decision" in e and not (isinstance(e["decision"], str) and e["decision"] in DECISIONS.get(kind, ())):
        allowed = DECISIONS.get(kind)
        bad(f"decision must be one of {', '.join(sorted(allowed))}" if allowed else f"a {kind} entry has no decision")
    if "rules" in e and (not isinstance(e["rules"], list) or not all(isinstance(r, str) and r for r in e["rules"])):
        bad("rules must be a list of rule ids")
    if "via" in e and e["via"] not in VIA:
        bad(f"via must be one of {', '.join(VIA)}")
    if kind == "budget.refused" and "step" not in e and "turn" not in e:
        bad("a budget.refused names the step or the turn that ran past the budget")
    if kind == "rollback" and "runId" not in e and "agent" not in e:
        bad("a rollback names the run it rolled back (runId) or the agent (agent)")
    if "by" in e and not opaque(e["by"]):
        bad("by must be an opaque identifier, never a name or an email address")
    for key in ("agent", "delegate"):
        if key in e and not passport_ref(e[key]):
            bad(f"{key} must be {{passport, version, sha256}}: a passport's name, version and digest")
    if "direction" in e and kind != "approval.answered":
        bad("only an approval.answered carries direction")
    if "why" in e and kind != "answer.refused":
        bad("only an answer.refused carries why")
    elif "why" in e and e["why"] not in WHY:
        bad(f"why must be one of {', '.join(WHY)}")
    if "verified" in e and kind not in VERIFIABLE:
        bad(f"only {', '.join(VERIFIABLE)} carry verified")
    elif "verified" in e and not proof(e["verified"]):
        bad(f"verified must be {{method, key, signature}}: one of {', '.join(METHODS)}, the key's SHA256: "
            "fingerprint and the signature's sha256: digest")
    if "finding" in e and kind not in FINDINGS:
        bad(f"only {', '.join(FINDINGS)} carry finding")
    elif "finding" in e and e["finding"] not in FINDINGS[kind]:
        bad(f"a {kind} entry's finding must be one of {', '.join(FINDINGS[kind])}")
    if kind in FINDINGS and ("finding" in e) != ("result" in e):
        bad(f"a {kind} entry carries result and finding together, or neither, as one from before them does")
    if "context" in e and (not isinstance(e["context"], list)
                           or not all(isinstance(c, str) and DIGEST.fullmatch(c) for c in e["context"])):
        bad("context must be a list of digests, one for each item passed to the delegate")
    return problems


def proof(v):
    """Whether v records how an answer was verified: {method, key, signature}. The signature
    is its digest; the queue item keeps the signature itself."""
    return (isinstance(v, dict) and set(v) == {"method", "key", "signature"} and v["method"] in METHODS
            and isinstance(v["key"], str) and bool(FINGERPRINT.fullmatch(v["key"]))
            and isinstance(v["signature"], str) and bool(DIGEST.fullmatch(v["signature"])))


def passport_ref(a):
    """Whether a names a passport version: {passport, version, sha256}."""
    return (isinstance(a, dict) and set(a) == {"passport", "version", "sha256"}
            and isinstance(a["passport"], str) and bool(KEBAB.fullmatch(a["passport"]))
            and isinstance(a["version"], int) and not isinstance(a["version"], bool) and a["version"] >= 1
            and isinstance(a["sha256"], str) and bool(re.fullmatch(r"[0-9a-f]{64}", a["sha256"])))


def lines(text, name, err):
    """Yield (line number, entry) for each line, reporting lines that aren't objects."""
    if text and not text.endswith("\n"):
        err(f"{name}: must end with a newline (the last entry may have been cut off as it was written)")
    for n, line in enumerate(text.split("\n")[:-1] if text else [], start=1):
        try:
            obj = json.loads(line)
        except ValueError as e:
            err(f"{name}:{n}: not valid JSON ({e})")
            yield n, None
            continue
        if not isinstance(obj, dict):
            err(f"{name}:{n}: each line must be a JSON object")
            obj = None
        yield n, obj


def check_text(text, name="audit.jsonl"):
    """Problems in a log's text, and {seq: hash} for the entries before the chain first breaks."""
    errors = []
    err = errors.append
    chain, prev, broken = {}, GENESIS, False
    for n, e in lines(text, name, err):
        if e is None:
            broken = True
            continue
        for p in entry_problems(e):
            err(f"{name}:{n}: {p}")
        if broken:
            continue
        seq, want = e.get("seq"), len(chain) + 1
        if e.get("hash") != entry_hash(e):
            err(f"{name}:{n}: entry {seq} was edited: its hash doesn't match its contents")
        elif seq != want:
            if isinstance(seq, int) and seq > want:
                err(f"{name}:{n}: entry {want} is missing: seq jumps from {want - 1} to {seq} "
                    "(an entry was removed, or entries were reordered)")
            else:
                err(f"{name}:{n}: entry {seq} comes after entry {want - 1} "
                    "(an entry was inserted, or entries were reordered)")
        elif e.get("prev") != prev:
            before = "the genesis value" if seq == 1 else f"entry {seq - 1}'s hash"
            err(f"{name}:{n}: entry {seq}'s prev isn't {before} "
                f"({'that entry was replaced, or this one was inserted' if seq > 1 else 'entries before it were removed'})")
        else:
            chain[seq] = prev = e["hash"]
            continue
        broken = True  # report the first break only; everything after it is suspect
    return errors, chain


def reached(anchor, chain, last_entry_of, keeper, where, name="audit.jsonl"):
    """The problem with one anchor, the seq and hash of an entry, against the unbroken
    chain, or None when the log still reaches that entry unchanged. last_entry_of and
    keeper name, for the message, whose last entry it is and what recorded it; where is
    the file that holds it."""
    seq, h = (anchor.get("seq"), anchor.get("hash")) if isinstance(anchor, dict) else (None, None)
    if not isinstance(seq, int) or isinstance(seq, bool) or not isinstance(h, str):
        return f"{where}: audit must be {{seq, hash}}"
    last = max(chain, default=0)
    if seq > last:
        return f"{name}: ends at entry {last}, before {last_entry_of} {seq}; the log was cut short"
    if chain.get(seq) != h:
        return f"{name}: entry {seq} isn't the one {keeper} recorded; the log was rewritten"
    return None


def check_runs(chain, runs, name="audit.jsonl"):
    """Problems with the log's end, from each run record's anchor: the seq and hash of the
    last entry written for that run."""
    errors = []
    for path in sorted(Path(runs).glob("*.json")):
        try:
            run = json.loads(path.read_text())
        except (OSError, ValueError):
            errors.append(f"{path.name}: not a readable run record")
            continue
        anchor = run.get("audit") if isinstance(run, dict) else None
        if anchor is not None:
            problem = reached(anchor, chain, f"run {run.get('runId')}'s last entry", f"run {run.get('runId')}",
                              path.name, name)
            if problem:
                errors.append(problem)
    return errors


def chained_entries(path):
    """(entries, problems) for the log at path: its entries in the unbroken part of the
    hash chain, oldest first, and the problems check_text finds in it, or, when it has
    none, those its approval anchor shows (check_anchor). (None, []) when there is no
    readable log. An entry past the first break doesn't count, and a log with problems
    can't be trusted for what it no longer holds: an entry cut off its end, or past an
    edit, reads as never written."""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None, []
    problems, chain = check_text(text, path.name)
    problems = problems or check_anchor(text, chain, path, path.name)
    entries = []
    for line in text.splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict) and chain.get(e.get("seq")) == e.get("hash"):
            entries.append(e)
    return entries, problems


# For each kind of queue item a request makes: the entry that records the request, and the
# field in it that names the item's configuration.
REQUESTS = {"package": ("package.requested", "package"), "team": ("team.requested", "team"),
            "quality": ("quality.requested", "quality")}


# For each kind of queue item a person answers: the entry that records the answer.
ANSWERS = {"package": "package.answered", "team": "team.answered", "quality": "quality.answered"}


def logged_proof(verified):
    """What an answer's audit entry carries for the item's verified: the same, with the
    signature's digest in its place. None when there is none, or it isn't one, which no entry
    that has one matches."""
    if not isinstance(verified, dict) or not isinstance(verified.get("signature"), str):
        return verified
    try:
        return dict(verified, signature=digest(verified["signature"]))
    except UnicodeEncodeError:
        return verified


def answer_logged(entries, kind, item):
    """Whether the log's entries back a person's answer to item, a queue item of kind: an
    entry of ANSWERS[kind] among entries (the unbroken part of the chain, from
    chained_entries) naming the item and its configuration, with the same decision, person,
    channel and proof of who answered. The queue item alone isn't evidence a person answered, since anyone who can
    write the queue folder can write an answer there; the engine writes this entry when a
    person answers. False with no readable log (entries None)."""
    if entries is None:
        return False
    answer = item.get("answer") or {}
    want = {"kind": ANSWERS[kind], "item": item.get("id"), REQUESTS[kind][1]: (item.get("source") or {}).get("config"),
            "decision": answer.get("decision"), "by": answer.get("by"), "via": answer.get("via"),
            "verified": logged_proof(answer.get("verified"))}
    return any(all(e.get(k) == v for k, v in want.items()) for e in entries)


def intact(item):
    """Whether a queue item still gives its own ID: the engine names each item by the digest
    of its kind, source, presentation and creation time, so an edit to any of them shows.
    Text that can't be written as UTF-8 was never the engine's."""
    try:
        return item.get("id") == digest({k: item.get(k) for k in ("kind", "source", "present", "createdAt")})
    except UnicodeEncodeError:
        return False


def usable(items):
    """(the items a gate can read, why the others hold its use). An item whose source or answer
    isn't an object can't say what it is about, or what a person decided, and it may be a
    denial, so it holds every use checked with this queue."""
    good, problems = [], []
    for i in items:
        wrong = ("it isn't an object" if not isinstance(i, dict) else
                 "its source isn't an object" if not isinstance(i.get("source"), dict) else
                 "its answer isn't an object" if not isinstance(i.get("answer"), (dict, type(None))) else None)
        if wrong is None:
            good.append(i)
        else:
            problems.append(f"queue item {i.get('id') if isinstance(i, dict) else i!r} can't be read ({wrong}), and it "
                            "may hold a denial; a person restores it from a copy")
    return good, problems


def text_id(item):
    """A queue item's ID, or None when it isn't text, which no log entry can name. A list or
    an object there would otherwise stop the check that holds the item."""
    return item.get("id") if isinstance(item.get("id"), str) else None


RECOVER = ("asking again doesn't clear this: have a person restore the item from a copy, or archive the log{} "
           "and ask again (plugins-hive's README, \"When the queue no longer matches the log\")")


def tampered(items, entries, kind, config, mine):
    """What says the queue no longer matches what the log wrote, for the requests of kind
    for configuration config: an item edited since it was written (one mine(item) says
    belongs to the subject, or one the log names for config), or an item the log names for
    config missing from the queue. The log is the record; the queue is a copy anyone who
    can write the folder can change, and an edit to an approved item's source, or a later
    denial deleted, would otherwise let an earlier answer decide for a use nobody approved.
    The log's entries name the configuration, not the tenant or use, so an item missing for
    any use of config holds every use of it. Asking again clears neither, since the log goes
    on naming the item: RECOVER says what a person does, and an edited item moves out with
    the archived log, since it holds against any log."""
    out = []
    ids = {text_id(i) for i in items}
    named = requested(entries, kind, config)
    for i in items:  # whatever its stored kind: an edited kind would otherwise hide it
        if (mine(i) or text_id(i) in named) and not intact(i):
            out.append(f"queue item {i.get('id')} was edited after it was written: its contents no longer "
                       f"give its ID; {RECOVER.format(', moving this item with it,')}")
    for item_id in named:
        if item_id not in ids:
            out.append(f"the audit log names queue item {item_id} for this configuration, but it's missing "
                       f"from the queue, so its answer can't be read; {RECOVER.format('')}")
    return out


def requested(entries, kind, config):
    """{item ID: seq} for each queue item of kind that the log's request entries in entries
    name for configuration config, in the order they were written. An entry for another
    configuration doesn't name the item: the engine never writes one, since an item's ID is
    the digest of its source, the configuration included."""
    entry_kind, field = REQUESTS[kind]
    return {e.get("item"): e.get("seq") for e in entries or ()
            if e.get("kind") == entry_kind and e.get(field) == config}


def in_request_order(items, entries, kind, config):
    """items, the requests of kind for one configuration config, oldest first in the order
    the log's request entries for them were written, so the last is the latest. createdAt
    can't order them: requests made in the same second tie, and the engine moves a repeated
    request ahead to the next free second (workflows-hive DESIGN.md), so it can run ahead of
    a different request made a real second later. An item the log doesn't name comes before
    every item it names, so it's never the latest ahead of one; items the log doesn't name
    keep their order. With no readable log (entries is None) they all keep their order."""
    seq = requested(entries, kind, config)
    return sorted(items, key=lambda i: (text_id(i) in seq, seq.get(text_id(i), 0)))


STAMP = "%Y-%m-%dT%H:%M:%SZ"  # an entry's at, and a queue item's createdAt


def current(items, entries, kind, config):
    """items, the requests of kind for configuration config, without those made before the
    log's first entry, which belong to a log a person archived and no longer count: with
    nothing newer, the use is held as never asked, and asking again opens it once a person
    answers. A request is from before the log when the log doesn't name it and its
    createdAt is earlier than the log's first entry, or when an identical request (kind,
    source and presentation) created one second before it is from before the log: the
    engine moves a request made again in the same second to the next free second, so its
    createdAt can run past the moment the log was archived. A request the log names always
    counts. With no readable log or no entries, every request counts. The rule trusts the
    clock of whoever wrote the log's first entry: one running fast could make a request
    whose entry was lost in the log's first moments read as older, and then it no longer
    counts, so the use is held or another answer decides."""
    if not entries:
        return list(items)
    start, seq = entries[0].get("at") or "", requested(entries, kind, config)

    def same(i):
        return json.dumps([i.get("kind"), i.get("source"), i.get("present")], sort_keys=True)
    unnamed = sorted((i for i in items if text_id(i) not in seq), key=lambda i: i.get("createdAt") or "")
    by = {(same(i), i.get("createdAt")): i for i in unnamed}
    before = set()
    for i in unnamed:  # oldest first, so a request's copy one second earlier is decided before it
        created = i.get("createdAt") or ""
        try:
            earlier = (datetime.datetime.strptime(created, STAMP) - datetime.timedelta(seconds=1)).strftime(STAMP)
        except ValueError:
            continue  # no time to compare: it counts, and unordered holds on it
        prev = by.get((same(i), earlier))
        if created < start or (prev is not None and text_id(prev) in before):
            before.add(text_id(i))
    return [i for i in items if text_id(i) is None or text_id(i) not in before]


def unordered(items, entries, problems, kind, config, path):
    """Why the log at path can't say which of items, the requests of kind for configuration
    config that count (current), is the latest, or [] when it can: there is no readable
    log, the log fails its check (problems), or it doesn't name one of them. Every request
    the engine makes writes its entry first, so a request since the log began that it
    doesn't name was written outside the engine, or its entry was lost, and an answer to a
    later request could be what was lost; a log restored from an older copy is one. A
    caller holds the use while this isn't empty. Nothing to order (no items) is never
    held."""
    if not items:
        return []
    if entries is None:
        return [f"there's no readable audit log at {path}, so which request is the latest can't be told"]
    if problems:
        more = f", and {len(problems) - 1} more" if len(problems) > 1 else ""
        return [f"the audit log fails its check ({problems[0]}{more}), so which request is the latest can't be "
                "told; a person looks at it with knowledge-hive's check_audit.py"]
    seq = requested(entries, kind, config)
    return [f"request {i.get('id')} isn't in the audit log, so which request is the latest can't be told"
            for i in items if text_id(i) not in seq]


PACKAGE_KINDS = ("package.requested", "package.answered", "package.revoked")
# The entries that ask a person for an approval, answer one or take one back: none has a run
# to anchor it, so the approval anchor beside the log does. Packages were the first, and
# the anchor's file keeps their name.
ANCHORED_KINDS = PACKAGE_KINDS + ("team.requested", "team.answered", "quality.requested", "quality.answered")


def anchor_path(log):
    """Where the approval anchor for the log at log lives: beside it, as <stem>.packages.json.
    It keeps the seq and hash of the last package, team or quality entry written."""
    log = Path(log)
    return log.with_name(f"{log.stem}.packages.json")


def check_anchor(text, chain, log, name="audit.jsonl"):
    """Problems with the log's end, from its approval anchor. A log that holds package, team
    or quality entries with no anchor beside it fails too, as that is what a removed anchor
    looks like, and so does an anchor behind such an entry in the chain, as one moved back
    looks, or one a writer that doesn't keep the anchor left, an engine from before it
    included."""
    path = anchor_path(log)
    anchored = [e["seq"] for _, e in lines(text, name, lambda m: None)
                if isinstance(e, dict) and e.get("kind") in ANCHORED_KINDS and chain.get(e.get("seq")) == e.get("hash")]
    try:
        anchor = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        if anchored:
            return [f"{path.name}: missing, though {name} holds package, team or quality entries; the approval "
                    "anchor was removed"]
        return []
    except (OSError, UnicodeDecodeError, ValueError):
        return [f"{path.name}: not a readable approval anchor"]
    problem = reached(anchor, chain, "its last approval entry", "the approval anchor", path.name, name)
    if problem:
        return [problem]
    if anchored and max(anchored) > anchor["seq"]:
        return [f"{path.name}: records entry {anchor['seq']}, but entry {max(anchored)} is a later package, team or "
                "quality entry; the approval anchor was moved back, or a writer that doesn't keep it wrote that entry"]
    return []


package_anchor, check_packages = anchor_path, check_anchor  # their names before the anchor covered teams


def check(path, runs=None):
    """All problems in the audit log at path, and its end against its approval anchor and
    the run records in runs."""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        return [f"{path.name}: can't be read ({e})"]
    errors, chain = check_text(text, path.name)
    if not errors:
        errors += check_anchor(text, chain, path, path.name)
    if runs is not None and not errors:
        errors += check_runs(chain, runs, path.name)
    return errors


class NotARegularFile(OSError):
    """What is at a path is no file of its own to read, such as a named pipe or a link."""


class TooLarge(OSError):
    """A file holds more than anything written there would."""


READ_LIMIT = 16 * 1024 * 1024  # characters; a queue item is a few thousand


def read_regular(path):
    """The text of the file at path, in a folder others may write, such as the review queue.
    Anything but a regular file is refused with an OSError: reading a named pipe would wait
    for whoever writes to it, perhaps forever. So is a link, symbolic or hard: whoever put it
    there may not be allowed to read the file it leads to. So is a file over READ_LIMIT, which
    could be more than memory holds."""
    def opener(name, flags):  # opening a pipe waits too; Windows has neither flag
        return os.open(name, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))

    if os.path.islink(path):  # for Windows, and for an error that says why
        raise NotARegularFile(f"{path} is a link, not a regular file")
    with open(path, encoding="utf-8", opener=opener) as f:
        found = os.fstat(f.fileno())
        if not stat.S_ISREG(found.st_mode):
            raise NotARegularFile(f"{path} isn't a regular file")
        if found.st_nlink > 1:
            raise NotARegularFile(f"{path} is also another file, by a hard link")
        text = f.read(READ_LIMIT + 1)
    if len(text) > READ_LIMIT:
        raise TooLarge(f"{path} is over {READ_LIMIT} characters")
    return text


def misnamed(item, path):
    """Why item, read from the review queue's file at path, isn't the item that file is named
    for, or None. A link that is put there and taken away in time isn't seen as one, and what
    it led to isn't the queue's to show, copy or decide by."""
    if not isinstance(item, dict):
        return "it isn't a JSON object"
    if item.get("id") == f"sha256:{Path(path).stem}":
        return None
    return ("its ID isn't the one its file is named for; if it's a copy and the item's own file is still there, "
            "move the copy out of the queue folder")


@contextlib.contextmanager
def locked(f):
    """Hold an exclusive lock on the open log, so two processes can't both append entry n."""
    if fcntl:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
    else:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
    try:
        yield
    finally:
        if fcntl:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        else:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def last_entry(f):
    """The log's last entry, read from its end, or None for an empty log."""
    f.seek(0, os.SEEK_END)
    pos = end = f.tell()
    if end == 0:
        return None
    tail = b""
    while pos > 0 and tail.count(b"\n") < 2:
        step = min(4096, pos)
        pos -= step
        f.seek(pos)
        tail = f.read(step) + tail
    if not tail.endswith(b"\n"):
        raise AuditError("its last line is incomplete; check it with check_audit.py before writing more")
    try:
        entry = json.loads(tail[:-1].rsplit(b"\n", 1)[-1])
        return {"seq": int(entry["seq"]), "hash": str(entry["hash"])}
    except (ValueError, KeyError, TypeError):
        raise AuditError("its last line isn't an entry; check it with check_audit.py before writing more") from None


def next_entry(f, fields):
    """The entry with fields that comes next in the open, locked log, numbered, chained and
    hashed, not yet written."""
    last = last_entry(f)
    entry = {"seq": last["seq"] + 1 if last else 1,
             "at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "prev": last["hash"] if last else GENESIS}
    entry.update(fields)
    entry["hash"] = entry_hash(entry)
    problems = entry_problems(entry)
    if problems:
        raise AuditError(f"a {fields.get('kind')} entry {problems[0]}")
    return entry


def write_entry(f, entry):
    f.seek(0, os.SEEK_END)
    f.write(json.dumps(entry, ensure_ascii=False).encode("utf-8") + b"\n")
    f.flush()
    os.fsync(f.fileno())


def append(path, fields):
    """Append an entry with fields (kind and the rest) to the log at path, numbered and
    chained after its last entry, and flushed to disk. Returns the entry as written. A
    package, team or quality entry (ANCHORED_KINDS) is refused: written here it wouldn't
    move the approval anchor, and the log would fail its check from then on, holding every
    use until a person looked. append_anchored writes those."""
    if fields.get("kind") in ANCHORED_KINDS:
        raise AuditError(f"a {fields.get('kind')} entry moves the approval anchor; write it with append_anchored")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+b") as f, locked(f):
        entry = next_entry(f, fields)
        write_entry(f, entry)
    return entry


def append_anchored(path, fields):
    """Append a package, team or quality entry (ANCHORED_KINDS) to the log at path and move
    its approval anchor to it, all under the log's lock, so no other writer comes between.
    Refused while the log fails its check, its approval anchor included: a new entry would
    chain onto a cut and move the anchor past it, hiding what was cut off. The anchor is
    written and flushed to disk, its folder included, before the entry, so a failure between
    the two writes leaves an anchor past the log, which holds use until a person looks, and
    never an entry no anchor covers. Windows can't flush a folder, so there a power loss in
    that moment can still lose the anchor's rename. Returns the entry as written."""
    if fields.get("kind") not in ANCHORED_KINDS:
        raise AuditError(f"a {fields.get('kind')} entry isn't one the approval anchor covers; write it with append")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+b") as f, locked(f):
        f.seek(0)
        try:
            text = f.read().decode("utf-8")
        except UnicodeDecodeError:
            raise AuditError("it isn't UTF-8 text; check it with check_audit.py before writing more") from None
        problems, chain = check_text(text, path.name)
        problems = problems or check_anchor(text, chain, path, path.name)
        if problems:
            raise AuditError(f"{problems[0]}; nothing about packages, teams or quality is written until a person "
                             "looks at it with check_audit.py, as plugins-hive's README says under \"When the "
                             "audit log fails its check\"")
        entry = next_entry(f, fields)
        anchor = anchor_path(path)
        tmp = anchor.with_name(anchor.name + ".tmp")
        tmp.write_text(json.dumps({"seq": entry["seq"], "hash": entry["hash"]}))
        with open(tmp, "rb+") as t:
            os.fsync(t.fileno())
        os.replace(tmp, anchor)
        if os.name != "nt":  # make the rename itself durable before the entry, so a power loss can't undo it
            folder = os.open(anchor.parent, os.O_RDONLY)
            try:
                os.fsync(folder)
            finally:
                os.close(folder)
        write_entry(f, entry)
    return entry


append_package = append_anchored  # its name before the anchor covered teams


def main():
    ap = argparse.ArgumentParser(description="Check an audit log's chain and format.")
    ap.add_argument("log", help="The audit.jsonl to check")
    ap.add_argument("--runs", metavar="DIR",
                    help="Run records to check the log's end against (workflows-hive's --state-dir)")
    args = ap.parse_args()
    errors = check(args.log, args.runs)
    for e in errors:
        print(f"FAIL  {e}")
    if not errors:
        print(f"OK  {args.log}: the chain is whole, no package, team or quality entry is missing"
              + (", and no run's last entry is missing" if args.runs else ""))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
