#!/usr/bin/env python3
"""Read and answer the review queue: everything that needs a person, across runs and agents.

The queue holds six kinds of item. An approval is a step a run paused on, an escalation
is a question an agent's run asked a person, drift is what an agent's trust evaluation
found: the agent below its baseline, or a flag, as its finding says, a team is an agent
team's use waiting for a person to approve it (agents-hive's team.py request), quality
is a use of judged work waiting for one of its adopters to accept it (agents-hive's
quality.py request), and a package is a plugins-hive package's use by an audience waiting
for a person to approve it (plugins-hive's package_approval.py request). Each is a JSON file in the queue directory. The run record stays the source of truth for an approval or an
escalation, so answering one answers its run, through the engine in run.py. An approval
in an open run, an agent's loop, can be answered with direction for what the agent does
next; denied with direction, the call is declined and the run carries on.

A person answers the queue; an agent never does. So this refuses to answer when it isn't
attached to an interactive terminal, or when it runs inside an engine run. That isn't a
lock: on one machine an agent with a shell can get around both, so each answer's audit
entry records who answered and how (via), as evidence.

A team, quality or drift item whose approval says "identity": "verified" needs an answer
signed with a security key that agents-hive's approvers file lists (signed_answers.py):
--key names its key file, and the key asks for a touch. Apple's ssh-keygen can check such a
signature and can't make one, so --ssh-keygen names another, such as Homebrew's OpenSSH.
It prints what is being signed before the key asks, and refuses an item that was edited.

Standard library only. (It isn't named queue.py, which would shadow Python's own queue
module for run.py beside it.)

Usage:
  python3 scripts/review_queue.py list [--all]
  python3 scripts/review_queue.py show ID
  python3 scripts/review_queue.py approve ID [--direction TEXT] [--by ACTOR-ID]
  python3 scripts/review_queue.py deny ID --reason TEXT [--direction TEXT] [--by ACTOR-ID]
  python3 scripts/review_queue.py answer ID --text TEXT [--by ACTOR-ID]
  approve and deny also take --key FILE [--ssh-keygen PATH], to sign the answer

ID is an item's ID (sha256:...), or its first 8 or more hex digits. The queue lives in
queue/ beside --state-dir (default: ~/.local/state/workflows-hive/queue).
"""
import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run as engine  # noqa: E402

plain = engine.plain


def summary(item):
    source = item["source"]
    # present is what a person needs to judge the item. An item whose file lacks it, or holds
    # something else, still gets its line, marked, so one malformed item can't hide the rest.
    present = item.get("present") if isinstance(item.get("present"), dict) else None
    seen = present or {}
    if item["kind"] == "approval":
        where = f"run {source['runId']} step {source['step']}"
    elif item["kind"] == "escalation":
        where = f"run {source['runId']} asks: {seen.get('question', '(no question recorded)')}"
    elif item["kind"] == "team":
        where = f"team {source['team']} v{source['version']} for {source['use']!r}, tenant {source['tenant']}"
    elif item["kind"] == "quality":
        where = f"quality {source['quality']} v{source['version']} for {source['use']!r}"
    elif item["kind"] == "package":
        where = (f"package {source['package']} {source['version']} for {source['use']!r}, "
                 f"{source['scope']} {source['audience']}")
        if seen.get("revoked"):  # approving it releases nothing; show has the revocation
            where += ", revoked: can't be released"
    else:
        where = f"passport {source['passport']} v{source['version']}: {source.get('finding', 'drift')}"
    if present is None:
        where += ", malformed: it presents nothing to judge; see show"
    until = f", expires {item['expiresAt']}" if item["status"] == "open" and item["expiresAt"] else ""
    return f"{item['id'][7:19]}  {item['kind']:<10}  {item['status']:<8}  {where}{until}"


def line(item, changed=engine.Engine.edited):
    """summary(item), marked when the item is malformed, as answering would refuse it, or
    edited, as changed finds: an engine's own changed also holds an approval to its run. Or,
    for an item whose source lacks what its kind needs, a line that says so, so one
    malformed item can't stop the list. A well-formed item's line is summary(item)."""
    problem = engine.malformed(item)
    try:
        text = summary(item)
    except (KeyError, TypeError, AttributeError):
        return (f"{item['id'][7:19]}  {item['kind']:<10}  {item['status']:<8}  "
                f"malformed: {problem or 'its source is incomplete'}; see show")
    if problem is not None and ", malformed: " not in text:
        text += f", malformed: {problem}; see show"
    if problem is None and changed(item):
        text += ", " + ("not as its run has it" if item["kind"] in ("approval", "escalation") else "edited since it was asked") + ": see show"
    return text


def cmd_list(args, e):
    """Print each item's line, then each file that couldn't be read as an item. Exits 1 when
    there was such a file, after listing everything else."""
    items, unreadable = e.readable_items(None if args.all else "open")
    log = e.read_log()
    revoked = e.revocations(log)  # read live: a revocation after the item was asked shows too (#542)
    for item in items:
        text = plain(line(item, e.changed))
        if e.revocation(item, revoked) and ", revoked: " not in text:
            text += ", a release of this configuration was revoked: see show"  # maybe not for this use
        if e.unasked(item, log):
            text += ", " + ("not in the audit log" if log.trouble is None else "can't be checked against the audit log") + ": see show"
        print(text)
    for bad in unreadable:
        print(plain(f"unreadable queue file {bad['file']}: {bad['problem']}; {engine.CAUTION}"))
    if not items and not unreadable:
        print("the queue is empty" if args.all else "nothing is waiting for a person")
    return 1 if unreadable else 0


def cmd_show(args, e):
    item = e.item(args.id)
    print(json.dumps(item, indent=2))
    if problem := engine.malformed(item):
        print(plain(f"warning: it is malformed: {problem}"))
    if note := e.changed(item):
        print(plain(f"warning: {note}"))
    log = e.read_log()
    if note := e.unasked(item, log):
        print(plain(f"warning: {note}"))
    if note := e.revocation(item, e.revocations(log)):  # from the log, live; the item isn't rewritten
        print(f"note: {note}")
    return 0


def answer(decision, text_of=lambda args: None, reason_of=lambda args: None):
    def cmd(args, e):
        engine.answering_here("cli")
        key = getattr(args, "key", None)
        result = e.answer_item(args.id, decision, args.by, reason_of(args), text_of(args), "cli",
                               getattr(args, "direction", None),
                               (lambda msg: engine.signed_answers.sign(msg, key, args.ssh_keygen)) if key else None)
        if "runId" in result:
            print(json.dumps({k: result[k] for k in ("runId", "status", "pending", "result", "error")}, indent=2))
        else:
            print(json.dumps(result, indent=2))
        return 0
    return cmd


COMMANDS = {
    "list": cmd_list,
    "show": cmd_show,
    "approve": answer("approved"),
    "deny": answer("denied", reason_of=lambda args: args.reason),
    "answer": answer("answered", text_of=lambda args: args.text),
}


def main():
    ap = argparse.ArgumentParser(description="Read and answer the review queue.")
    ap.add_argument("--state-dir", default=str(engine.DEFAULT_STATE_DIR), help="Where run records live")
    ap.add_argument("--queue-dir", help="Where queue items live (default: queue/ beside --state-dir)")
    ap.add_argument("--workflows-dir", default=str(engine.WORKFLOWS_DIR), help="Where plans live")
    ap.add_argument("--contracts-dir", default=str(engine.CONTRACTS_DIR), help="Where execution contracts live")
    ap.add_argument("--audit", metavar="PATH", help="The audit log (default: audit.jsonl beside --state-dir)")
    ap.add_argument("--approvers", metavar="PATH", default=str(engine.signed_answers.KEYS_FILE),
                    help="The keys people sign answers with (default: agents-hive's approvers file)")
    sub = ap.add_subparsers(dest="command", required=True)
    ls = sub.add_parser("list", help="List the items waiting for a person")
    ls.add_argument("--all", action="store_true", help="Include answered and expired items")
    sub.add_parser("show", help="Show an item and what it presents").add_argument("id")
    for name, help_text in (("approve", "Approve an approval (the step runs), drift (promotion may go ahead) "
                                        "a team's use (its job may start), a quality use (accepted) or a "
                                        "package's use by its audience"),
                            ("deny", "Deny an approval (the run fails), drift (promotion stays held), a "
                                     "team's use, a quality use or a package's use"),
                            ("answer", "Answer an escalation")):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("id")
        p.add_argument("--by", metavar="ACTOR-ID",
                       help="Who answered, as an opaque ID (default: $WORKFLOWS_HIVE_ACTOR)")
        if name == "deny":
            p.add_argument("--reason", required=True, help="Why, recorded with the answer")
        if name in ("approve", "deny"):
            p.add_argument("--direction", metavar="TEXT",
                           help="What the agent should do next, given to its model with the call's result; "
                                "with deny, the call is declined and the run carries on. Only an open run "
                                "(an agent's loop) takes direction")
            p.add_argument("--key", metavar="FILE",
                           help="Sign the answer with this SSH key, given the item's whole ID. An item that needs a verified identity takes "
                                "only a security key's signature")
            p.add_argument("--approvers", metavar="PATH", default=argparse.SUPPRESS,  # taken before it too
                           help="The keys people sign answers with (default: agents-hive's approvers file)")
            p.add_argument("--ssh-keygen", metavar="PATH",
                           default=os.environ.get("WORKFLOWS_HIVE_SSH_KEYGEN", "ssh-keygen"),
                           help="The ssh-keygen that signs, when the one on PATH can't use a security key "
                                "(default: $WORKFLOWS_HIVE_SSH_KEYGEN)")
        if name == "answer":
            p.add_argument("--text", required=True, help="The answer, recorded in the run for its agent")
    args = ap.parse_args()

    try:
        e = engine.Engine(args.state_dir, args.workflows_dir, args.contracts_dir, audit=args.audit,
                          actor=os.environ.get("WORKFLOWS_HIVE_ACTOR"), queue=args.queue_dir,
                          approvers=args.approvers)
        sys.exit(COMMANDS[args.command](args, e))
    except engine.EngineError as err:
        sys.exit(plain(str(err)))


if __name__ == "__main__":
    main()
