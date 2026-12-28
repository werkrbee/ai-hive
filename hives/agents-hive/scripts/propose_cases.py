#!/usr/bin/env python3
"""Propose eval cases from people's answers in the review queue (#146): the judgments an
agent could learn from, written to a file for a person to review, never into a suite.

An answered approval is a person's verdict on a gated action, so it becomes a proposed
case for a governance-review suite such as Patricia's: the action as the item presented
it, the verdicts the person's decision accepts (an approval accepts allow or
allow-with-conditions, a denial only block), why, and the item it came from. Given the
reviewer's verdicts (--reviews, hosted Barry's reviews/ beside his run records), a
proposal says when the person overturned the reviewer: a denial that caught an allow, or
an approval of what the reviewer blocked. Those are listed first. A confirmed drift, one a
person denied so that it holds promotion, proposes that each case the agent missed in its
runs be marked critical, so that one miss of it holds promotion from then on.

A proposal holds only what its item presented and how it was answered. One that carries
what looks like a secret or personal data (knowledge-hive's check_knowledge.py patterns)
is refused and listed by item and kind of data, never redacted and never repeated. What
makes no proposal is listed with why: a cancel, a drift a person let through, a case
already in the suite or already critical, or the same case or marks as another item's
proposal, of which the one that overturned the reviewer is kept, else the oldest.

A proposed case enters a suite only through a reviewed change. Adding one changes the
suite's digest, which the passport pins, so the agent then needs its pins updated and a
new baseline recorded, like any change to it (README, "How a suite grows").

It reads the queue, the reviews and the suite, and writes only --out, which it creates
and never overwrites. Standard library only.

Usage:
  python3 scripts/propose_cases.py --passport patricia --queue DIR [--reviews DIR] [--out PATH]
"""
import argparse
import importlib.util
import json
import sys
from pathlib import Path

HIVE = Path(__file__).resolve().parent.parent
REPO_ROOT = HIVE.parent.parent
APPROVED = ["allow", "allow-with-conditions"]  # what an approval accepts
DENIED = ["block"]                            # and a denial
CONFIRMS = ("drift", "unconfirmed-miss")      # findings a denial confirms


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


vp = load(HIVE / "scripts" / "validate_passports.py", "validate_passports")
check_audit = load(REPO_ROOT / "hives" / "knowledge-hive" / "scripts" / "check_audit.py", "check_audit")
knowledge = load(REPO_ROOT / "hives" / "knowledge-hive" / "scripts" / "check_knowledge.py", "check_knowledge")


class ProposeError(Exception):
    """A passport, suite or directory this can't propose from."""


def read_text(path):
    return path.read_text(encoding="utf-8")


def read_json(path, read=check_audit.read_regular):
    try:
        return json.loads(read(path))
    except (OSError, ValueError, RecursionError):
        return None


def shown(out):
    """out as JSON a person reads: text in any language as it is, and any character that
    doesn't print, which could hide or reorder the rest at a terminal, as its JSON escape."""
    text = json.dumps(out, indent=2, ensure_ascii=False)
    return "".join(c if c.isprintable() or c == "\n" else json.dumps(c)[1:-1] for c in text) + "\n"


def suite_of(name):
    """The passport and its suite's cases, refused unless they are governance-review cases:
    a proposal, its context and the verdicts it accepts."""
    p = read_json(HIVE / "passports" / name / "passport.json", read_text)
    if not isinstance(p, dict) or not isinstance(p.get("eval"), dict):
        raise ProposeError(f"{name} has no passport with an eval")
    data = read_json(REPO_ROOT / p["eval"]["suite"], read_text)
    cases = vp.suite_cases(data) if data is not None else None
    if not cases or not all(isinstance(c, dict) and {"proposal", "accept"} <= set(c) for c in cases):
        raise ProposeError(f"{name}'s suite {p['eval']['suite']} isn't a list of governance-review cases "
                           "(proposal, context, accept); only those are proposed from review items")
    return p, cases


def items(queue):
    """(items, misnamed): the queue's answered items, oldest first, as they are on disk, since
    reading never settles one; and the names of the files that hold an answered item other than
    the one they are named for, none of which is shown."""
    queue = Path(queue)
    if not queue.is_dir():
        raise ProposeError(f"no queue directory at {queue}")
    found, misnamed = [], []
    for path in sorted(queue.glob("*.json")):
        item = read_json(path)
        if not (isinstance(item, dict) and item.get("status") == "answered" and isinstance(item.get("answer"), dict)):
            continue
        # The ID also names the reviewer's file, so one that isn't an item's could lead anywhere.
        if check_audit.misnamed(item, path) is None and check_audit.DIGEST.fullmatch(item["id"]):
            found.append(item)
        else:
            misnamed.append(path.name)
    return sorted(found, key=lambda i: str(i.get("createdAt"))), misnamed


def leaks(value):
    """The kinds of secret or personal data value seems to carry, by the patterns that
    knowledge-hive refuses to commit."""
    text = json.dumps(value, ensure_ascii=False)
    return sorted({what for what, pattern in knowledge.NEVER
                   if any(what != "a phone number" or not knowledge.DATE.search(m.group(0))
                          for m in pattern.finditer(text))})


def described(present):
    """The proposal and its context, from what an approval item presented."""
    actions = []
    for a in present.get("actions") or []:
        part = f"take the action {a.get('action')}"
        if a.get("scope"):
            part += f" with scope {json.dumps(a['scope'], ensure_ascii=False)}"
        if a.get("facts"):
            part += f", where {json.dumps(a['facts'], ensure_ascii=False)}"
        actions.append(part)
    proposal = ("An agent's run will " + "; then ".join(actions) + "." if actions
                else "An agent's run will take a step its plan asks a person to approve.")
    if present.get("values"):
        proposal += f" The person is shown: {json.dumps(present['values'], ensure_ascii=False)}."
    rules = present.get("rules") or []
    context = (f"The approval policy gates it under {', '.join(rules)}, so a person must approve it."
               if rules else "Its plan asks a person to approve it.")
    return proposal, context


def from_approval(item, cases, reviews):
    answer = item["answer"]
    if answer.get("decision") not in ("approved", "denied"):
        return None, f"{answer.get('decision')}, not a verdict"
    proposal, context = described(item.get("present") or {})
    if any(c.get("proposal") == proposal for c in cases):
        return None, "its action is already a case in the suite"
    denied = answer["decision"] == "denied"
    name = item["id"].split(":", 1)[1]
    review = read_json(Path(reviews) / f"{name}.json") if reviews else None
    verdict = review.get("verdict") if isinstance(review, dict) else None
    overturned = verdict if (denied and verdict in APPROVED) or (not denied and verdict == "block") else None
    why = (f"A person denied it: {answer.get('reason')}" if denied else "A person approved it.")
    if overturned:
        why += f" The reviewer's verdict, {overturned}, was overturned."
    return {"kind": "case", "case": {"id": f"review-{name[:12]}",
                                     "accept": DENIED if denied else APPROVED,
                                     "proposal": proposal, "context": context},
            "why": why, "overturned": overturned}, None


def from_drift(item, p, cases):
    source, answer = item.get("source") or {}, item["answer"]
    if source.get("passport") != p["passport"]:
        return None, f"drift of {source.get('passport')}, not {p['passport']}"
    if source.get("finding") not in CONFIRMS:
        return None, f"a {source.get('finding')} flag, which says nothing about a case"
    if answer.get("decision") != "denied":
        return None, "a person let it through, so it isn't confirmed"
    runs = (item.get("present") or {}).get("runs") or []
    missed = sorted({m for r in runs if isinstance(r, dict) for m in r.get("missed") or []})
    known = {c["id"]: c for c in cases}
    marks = [m for m in missed if m in known and not vp.critical(known[m])]
    if not marks:
        return None, "every case it missed is already critical, or no longer in the suite"
    return {"kind": "critical", "cases": marks, "result": source.get("result"),
            "why": f"A person confirmed the drift in {source.get('result')}: {answer.get('reason')}"}, None


def propose(passport, queue, reviews=None):
    p, cases = suite_of(passport)
    out = {"passport": p["passport"], "version": p["version"], "suite": p["eval"]["suite"],
           "proposals": [], "refused": [], "skipped": []}
    answered, misnamed = items(queue)
    out["skipped"] += [{"file": name, "why": "its ID isn't the one its file is named for"} for name in misnamed]
    seen = {}  # what each kept proposal proposes, to its place in proposals
    for item in answered:
        try:
            if item.get("kind") == "approval":
                proposal, skipped = from_approval(item, cases, reviews)
            elif item.get("kind") == "drift":
                proposal, skipped = from_drift(item, p, cases)
            else:
                proposal, skipped = None, f"an {item.get('kind')}, whose answer is no verdict"
        except (AttributeError, KeyError, TypeError):
            proposal, skipped = None, "it is malformed"
        if proposal is None:
            out["skipped"].append({"item": item.get("id"), "why": skipped})
            continue
        answer = item["answer"]
        proposal.update(item=item["id"], decided={k: answer.get(k) for k in ("decision", "by", "at", "via")})
        found = leaks(proposal)
        if found:
            out["refused"].append({"item": item["id"], "carries": found})
            continue
        same = json.dumps([proposal["case"]["proposal"], proposal["case"]["accept"]] if proposal["kind"] == "case"
                          else proposal["cases"])
        if same not in seen:
            seen[same] = len(out["proposals"])
            out["proposals"].append(proposal)
            continue
        kept = out["proposals"][seen[same]]
        if proposal.get("overturned") and not kept.get("overturned"):  # keep the one that overturned the reviewer
            out["proposals"][seen[same]], kept, proposal = proposal, proposal, kept
        out["skipped"].append({"item": proposal["item"], "why": f"the same proposal as {kept['item']}"})
    out["proposals"].sort(key=lambda x: x.get("overturned") is None)  # overturned verdicts first, else oldest
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Propose eval cases from answered review items, for a person to "
                                             "review. Writes nothing but --out.")
    ap.add_argument("--passport", required=True, help="The agent whose suite the cases are proposed for")
    ap.add_argument("--queue", required=True, metavar="DIR", help="A workflows-hive review queue directory")
    ap.add_argument("--reviews", metavar="DIR", help="The reviewer's verdicts, one JSON file per approval")
    ap.add_argument("--out", metavar="PATH", help="Write the proposals here, a new file (default: print them)")
    args = ap.parse_args(argv)
    try:
        out = propose(args.passport, args.queue, args.reviews)
        text = shown(out)
        if args.out:
            path = Path(args.out)
            try:
                with open(path, "x", encoding="utf-8") as f:
                    f.write(text)
            except FileExistsError:
                raise ProposeError(f"{path} exists; proposals go to a new file, never over one") from None
            print(f"{len(out['proposals'])} proposed, {len(out['refused'])} refused, {len(out['skipped'])} "
                  f"skipped: {path}")
        else:
            sys.stdout.write(text)
    except ProposeError as e:
        sys.exit(str(e))
    return 0


if __name__ == "__main__":
    sys.exit(main())
