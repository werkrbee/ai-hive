#!/usr/bin/env python3
"""An agent's trust evaluation: judge its runs against the baseline in its passport, record
them, and decide whether a change to the agent may be promoted.

A runner that calls the agent's model, such as deploy/azure/eval/run.py, runs the suite and
hands each case's outcome here. A run drifts when it meets fewer cases than the baseline
minus the passport's threshold, or misses a critical case. A run that drifts is run once
more, and drift is recorded only when both runs drift. What the evaluation finds goes to
the workflows-hive review queue: drift, which holds promotion until a person answers it,
and three flags that don't: a critical case missed in only one run (unconfirmed-miss), a
run costing more than twice its baseline's per case (cost), and an eval that didn't
answer every case, because the ceiling refused it or a case errored (not-run). Each
evaluation is an entry in results.jsonl and in the audit log.

Promotion is what deploy.sh checks before it deploys: the passport is valid, its baseline
was recorded against its exact pins, no drift recorded since holds promotion, and its latest
evaluations on those pins haven't all gone unanswered: NOT_RUN_LIMIT not-run evaluations
in a row, or CRITICAL_LIMIT when the same critical case errored in each, hold it until
one meets its baseline or a person approves each. It starts from what results.jsonl
records, so a queue item that is lost or edited lifts nothing, and an answer counts only
when the audit log backs it. ask-again sends a finding to the queue again when its item or
its answer no longer counts. Design: docs/assurance-loop.md and design/approvers.md.

Standard library only.

Usage:
  python3 scripts/trust_eval.py promotion PERSONA [--queue-dir DIR] [--audit PATH] [--results PATH ...]
  python3 scripts/trust_eval.py ask-again RESULT [--finding not-run] [same options]
  python3 scripts/trust_eval.py pins PERSONA      # print the digest of a passport's pins
"""
import argparse
import hashlib
import importlib.util
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

HIVE = Path(__file__).resolve().parent.parent
REPO_ROOT = HIVE.parent.parent
COST_FACTOR = 2  # a run costing more than this times its baseline's per case is flagged
NOT_RUN_LIMIT = 3  # this many not-run evaluations in a row on the same pins hold promotion
CRITICAL_LIMIT = 2  # or this many, when the same critical case errored in every one


def load(path, name):
    """A script loaded by path, so it never shadows or is shadowed by another module."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


vp = load(HIVE / "scripts" / "validate_passports.py", "validate_passports")
engine = load(REPO_ROOT / "hives" / "workflows-hive" / "scripts" / "run.py", "workflows_engine")
check_audit = engine.check_audit


class EvalError(Exception):
    """A passport, suite or configuration the evaluation can't run against."""


def passport(persona, to_evaluate=False, passports_dir=None):
    """The persona's passport, checked, with an eval to run, from passports_dir (the hive's
    passports/ by default), so a caller given its own passports reads the same ones (#449).
    to_evaluate allows the one problem an evaluation fixes: a suite that has grown or shrunk
    since its baseline, which then has to be met in full (see drifts). Promotion never
    allows it."""
    folder = Path(passports_dir) if passports_dir is not None else HIVE / "passports"
    path = folder / persona / "passport.json"
    if not path.is_file():
        where = f"passports/{persona}" if passports_dir is None else str(folder / persona)
        raise EvalError(f"no passport at {where}/passport.json")
    problems = vp.check(path)
    p = json.loads(path.read_text())
    if to_evaluate and problems and "eval" in p:
        base, n = p["eval"].get("baseline") or {}, len(cases(p))
        problems = [x for x in problems if x != f"eval.baseline.of is {base.get('of')}, but the suite has {n} cases"]
    if problems:
        raise EvalError(f"passport {persona} is invalid: {problems[0]}")
    if "eval" not in p:
        raise EvalError(f"passport {persona} has no eval: only an agent with a model pin is evaluated")
    return p


def agent(p):
    """How the audit log and the queue name a passport: {passport, version, sha256}."""
    return {"passport": p["passport"], "version": p["version"], "sha256": vp.digest(p)}


def pins_digest(p):
    """The digest of a passport's pins, as canonical JSON: what a result was recorded against."""
    return "sha256:" + hashlib.sha256(vp.canonical(p["pins"])).hexdigest()


def cases(p):
    return vp.suite_cases(json.loads((REPO_ROOT / p["eval"]["suite"]).read_text(encoding="utf-8")))


def critical(suite):
    return {c["id"] for c in suite if vp.critical(c)}


def results_file(p):
    """The results.jsonl the passport's baseline is recorded in, where its evals are recorded."""
    return REPO_ROOT / p["eval"]["baseline"]["result"].split("#", 1)[0]


def baseline(p):
    """The results.jsonl entry that records the passport's baseline."""
    return vp.baseline_result(p["eval"]["baseline"]["result"])


def check_config(p, persona, capability, prompt_files):
    """Refuse to evaluate a configuration that doesn't run what the passport pins: its
    persona, its contract, and its prompt files then its lessons, in their order.
    prompt_files are paths from the repo root. Which model a deployment serves is checked
    where it is deployed."""
    problems = []
    if persona != p["passport"]:
        problems.append(f"the configuration is for {persona}, not {p['passport']}")
    if capability != p["contract"]["capability"]:
        problems.append(f"the configuration runs {capability}, not {p['contract']['capability']}")
    pinned = vp.prompt_files(p)
    if list(prompt_files) != pinned:
        problems.append(f"the configuration's prompt files are {list(prompt_files)}, not the pinned {pinned}")
    if problems:
        raise EvalError("; ".join(problems))


def run_record(suite, outcomes):
    """One run of the suite, from its cases' outcomes in order: each {id, pass, errored,
    usd, seconds}. Fewer outcomes than cases means the run stopped early. A case that
    errored got no answer, so it is neither met nor missed."""
    ran = len(outcomes)
    record = {"met": sum(1 for o in outcomes if o.get("pass") and not o.get("errored")), "ran": ran, "of": len(suite),
              "missed": [o["id"] for o in outcomes if not o.get("pass") and not o.get("errored")],
              "errored": [o["id"] for o in outcomes if o.get("errored")],
              "usd": round(sum(o.get("usd") or 0 for o in outcomes), 6)}
    seconds = [o["seconds"] for o in outcomes if o.get("seconds") is not None]
    if seconds:
        record["seconds"] = round(sum(seconds), 2)
    return record


def resized(p, suite):
    """Whether the suite has a different number of cases than the baseline was scored on."""
    return p["eval"]["baseline"]["of"] != len(suite)


def drifts(p, suite, run):
    """Whether one complete run drifts: fewer cases met than the baseline minus the
    threshold, or any critical case missed. A suite that has changed size since its
    baseline has no score to compare with, so the run must meet the whole suite, with no
    threshold."""
    short = (run["met"] < len(suite) if resized(p, suite)
             else run["met"] < p["eval"]["baseline"]["met"] - p["eval"]["threshold"])
    return short or bool(critical(suite) & set(run["missed"]))


def per_case(run):
    return run["usd"] / run["ran"] if run["ran"] else 0


def incomplete(run):
    """Whether a run didn't answer every case: the ceiling stopped it, or a case errored."""
    return run["ran"] < run["of"] or bool(run.get("errored"))


def findings(p, suite, runs, base_entry):
    """What the runs found, in results.jsonl's terms. An eval that didn't answer every case
    (the ceiling stopped it, or the provider failed a case) is not-run and judged no
    further, except that a critical case missed in the cases that were answered is still an
    unconfirmed miss, so it leaves a trace."""
    if any(incomplete(r) for r in runs):
        missed = any(critical(suite) & set(r["missed"]) for r in runs)
        return (["unconfirmed-miss"] if missed else []) + ["not-run"]
    found = []
    if len(runs) == 2 and all(drifts(p, suite, r) for r in runs):
        found.append("drift")
    elif any(critical(suite) & set(r["missed"]) for r in runs):
        found.append("unconfirmed-miss")
    base_runs = ((base_entry or {}).get("eval") or {}).get("runs") or []
    if base_runs and per_case(base_runs[0]) > 0 \
            and any(per_case(r) > COST_FACTOR * per_case(base_runs[0]) for r in runs):
        found.append("cost")
    return found


def outcome(found):
    return "failed" if {"drift", "not-run"} & set(found) else "partial" if found else "passed"


def check_label(label):
    """Refuse, before anything is spent, a label that would make a result's id one that no
    command can name (again)."""
    if not 1 <= len(label) <= 32 or not engine.RESULT_NAME.fullmatch(f"0-{label}"):
        raise EvalError(f"a label is 1 to 32 letters, digits, dots, dashes and underscores, not {label!r}")


def next_id(path, at, persona, label="eval"):
    """A new result id: the date, the persona and the label, with -2, -3 and on when taken.
    A runner that records somewhere other than the repo, such as a scheduled one, gives its
    own label, so its ids never match one recorded in the repo."""
    taken = vp.read_results(path) if path.is_file() else {}
    base = f"{at}-{persona}-{label}"
    rid, n = base, 1
    while rid in taken:
        n += 1
        rid = f"{base}-{n}"
    return rid


def describe(p, runs, found, refused=None):
    scores = " then ".join(f"{r['met']} of {r['of']}" + (f" ({r['ran']} ran)" if r["ran"] < r["of"] else "")
                           + (f" ({len(r['errored'])} errored)" if r.get("errored") else "") for r in runs)
    base, of = p["eval"]["baseline"], runs[0]["of"]
    against = (f"its whole suite of {of}, which has changed since its baseline of {base['met']} of {base['of']}"
               if base["of"] != of else f"a baseline of {base['met']} of {base['of']}")
    text = f"{p['passport']} v{p['version']} met {scores} against {against}, for ${sum(r['usd'] for r in runs):.4f}."
    if refused:
        text += f" The ceiling refused the rest: {refused}"
    return text + (f" Found: {', '.join(found)}." if found else " Within its baseline.")


def result(p, suite, runs, at, deployment, commit=None, refused=None, path=None, label="eval", rid=None):
    """The results.jsonl entry for an evaluation's runs, to be appended to path (default:
    the file the passport's baseline is in). at is a UTC datetime; deployment is what the
    runner called, since the model it serves isn't checked here. rid is the id the runner
    chose before the runs, so its ledger entries could name it; a new one is chosen if it
    has been taken since, and those entries then still name the old id. That takes two
    runners with the same label writing one results file at once."""
    base_entry = baseline(p)
    found = findings(p, suite, runs, base_entry)
    path = Path(path) if path else results_file(p)
    record = {"passport": p["passport"], "version": p["version"], "pins": pins_digest(p),
              "suite": p["eval"]["suite"], **({"commit": commit} if commit else {}), "deployment": deployment,
              "baseline": base_entry["id"] if base_entry else None, "runs": runs, "findings": found}
    taken = vp.read_results(path) if path.is_file() else {}
    rid = rid if rid and rid not in taken else next_id(path, at.strftime("%Y-%m-%d"), p["passport"], label)
    return {"id": rid, "at": at.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "kind": "eval", "subject": f"{p['passport']} {p['contract']['capability']} trust evaluation",
            "outcome": outcome(found), "summary": describe(p, runs, found, refused),
            "evidence": [{"kind": "file", "path": p["eval"]["suite"]}], "eval": record}


def presentation(p, entry, baseline_runs=None):
    """What a queue item shows a person to judge a recorded evaluation by. baseline_runs are
    the runs of the baseline it was judged against, when that isn't the passport's now."""
    base = p["eval"]["baseline"]
    runs = [r for r in baseline_runs or [] if isinstance(r, dict)]
    scored = {"met": runs[0].get("met"), "of": runs[0].get("of")} if runs else {"met": base["met"], "of": base["of"]}
    return {"summary": entry.get("summary"), "baseline": {"result": entry["eval"].get("baseline"), **scored},
            "threshold": p["eval"]["threshold"], "runs": entry["eval"].get("runs"), "approval": p["eval"]["approval"]}


def record(e, p, entry, path=None):
    """Append entry to the results file, audit it, and send each finding to the review
    queue through the engine e. Returns the queue items. The results file comes first:
    promotion holds on the finding it records, whatever becomes of the entries after it."""
    path = Path(path) if path else results_file(p)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    who = agent(p)
    e.append_audit({"kind": "eval.ran", "agent": who, "result": entry["id"]})
    present = presentation(p, entry)
    return [e.drift(who, entry["id"], present, finding) for finding in entry["eval"]["findings"]]


def moment(value, end=False):
    """A results or queue time as a UTC datetime, a date alone as its first second, or its
    last with end. None when it can't be read."""
    try:
        if len(value) == 10:
            value += "T23:59:59Z" if end else "T00:00:00Z"
        at = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError):
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def recorded_since(at, since):
    """Whether something recorded at at came at or after since. A time that can't be read
    counts as after it, so it holds."""
    at, since = moment(at, end=True), moment(since)
    return at is None or since is None or at >= since


def history(persona, path):
    """(entries, problems) of the results file at path, strictly read: promotion starts from
    what it records, so a line that can't be read, an id recorded twice, or an evaluation of
    the persona's whose findings can't be read is a problem, since it may be drift."""
    path, entries, problems, seen = Path(path), [], [], set()
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as err:
        return [], [f"{path.name} can't be read ({type(err).__name__}), so what its evaluations found isn't known"]
    for n, line in enumerate(text.split("\n"), start=1):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except (ValueError, RecursionError):
            entry = None
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
            problems.append(f"{path.name}:{n} can't be read as a result, and it may record drift; a person puts the "
                            "line right")
            continue
        if entry["id"] in seen:
            problems.append(f"{path.name}:{n} records {entry['id']} again, so what it found can't be told; a person "
                            "puts the file right")
        seen.add(entry["id"])
        ev = entry.get("eval")
        if entry.get("kind") == "eval" or "eval" in entry:
            found = ev.get("findings") if isinstance(ev, dict) else None
            whose = ev.get("passport") if isinstance(ev, dict) else None
            if isinstance(whose, str) and whose != persona:
                continue
            if not isinstance(whose, str) or not isinstance(found, list) or not all(f in engine.FINDINGS for f in found):
                problems.append(f"{path.name}:{n}, {entry['id']}, has findings that can't be read, and one may be "
                                "drift; a person puts the line right")
                continue
        entries.append(entry)
    return entries, problems


def again(result, finding="drift"):
    """The command that asks a person about a recorded finding again. A result can be named by
    an item in the queue, which anyone who can write its folder can forge, so one that isn't
    named as a result is stays out of the command."""
    named = result if engine.RESULT_NAME.fullmatch(result) else "RESULT, giving its id as results.jsonl has it"
    return f"trust_eval.py ask-again {named}" + (" --finding not-run" if finding == "not-run" else "")


class Answers:
    """What people answered about one agent's findings: the review queue's items against the
    audit log that backs them. A finding is named by its (result, finding). Its answer is the
    one to the last item the log wrote for it, and counts only when that item still gives its
    own ID, a drift.answered entry backs its approval, and the passport p names who gave it,
    with the proof its identity needs, against the approvers' keys (why). A denial counts
    whichever of the two shows it, whoever gave it, and asking again never replaces it."""

    def __init__(self, p, items, audit, keys=engine.signed_answers.KEYS_FILE):
        persona, self.approval, self.approvers = p["passport"], p["eval"]["approval"], keys
        items, self.unusable = check_audit.usable(items)
        # An id that isn't text matches nothing in the log, and what the item says may be a denial.
        self.nameless = sum(not isinstance(i.get("id"), str) for i in items)
        items = [i for i in items if isinstance(i.get("id"), str)]
        self.items = [i for i in items if i.get("kind") == "drift" and isinstance(i.get("source"), dict)
                      and i["source"].get("passport") == persona]
        self.by_id = {i.get("id"): i for i in items}  # whatever an edited one now says it is
        entries, problems = (None, []) if audit is None else check_audit.chained_entries(audit)
        self.problems = []
        if audit is not None and entries is None and Path(audit).exists():
            problems = [f"{Path(audit).name}: can't be read"]
        if problems:
            self.problems = [f"the audit log fails its check ({problems[0]}), so it can't say what a person answered; "
                             "a person puts it right (plugins-hive's README, \"When the audit log fails its check\")"]
        self.entries = [] if problems else entries or []
        self.keys = {i["id"]: self.claimed(i) for i in self.items if check_audit.intact(i)}
        self.asked = {}     # (result, finding): its items' entries, oldest first
        self.unmatched = {}  # item: the kind of its entry, when neither says which result it is about
        others = set()
        for e in self.entries:
            if e["kind"] not in ("drift", "eval.flagged"):
                continue
            if e["agent"]["passport"] != persona:
                others.add(e["item"])
                continue
            if "result" in e:
                self.keys[e["item"]] = (e["result"], e["finding"])
            key = self.keys.get(e["item"])
            if key is None:
                self.unmatched[e["item"]] = e["kind"]
            else:
                self.asked.setdefault(key, []).append(e)
        self.denied, self.stray = {}, []  # stray: denials whose finding can't be told
        for i in self.items:
            answer = i.get("answer") if isinstance(i.get("answer"), dict) else {}
            if answer.get("decision") == "denied":
                self.denied.setdefault(self.keys.get(i.get("id")) or self.claimed(i), (i.get("id"), answer.get("reason")))
        for e in self.entries:
            if e["kind"] != "drift.answered" or e["decision"] != "denied" or e["item"] in others:
                continue
            key = self.keys.get(e["item"])
            if key is not None:
                self.denied.setdefault(key, (e["item"], "the audit log has the denial"))
            elif (e.get("agent") or {}).get("passport", persona) == persona:
                self.stray.append(e)

    @staticmethod
    def claimed(item):
        """The finding an item says it is about. One from before findings (#136) was drift."""
        result = item["source"].get("result")
        return (result if isinstance(result, str) else item.get("id"), item["source"].get("finding", "drift"))

    def why(self, key):
        """Why the finding key still waits for an answer that counts, or None when a person
        approved it."""
        result, finding = key
        result = result if engine.RESULT_NAME.fullmatch(result) else json.dumps(result)
        if self.problems:
            return f"{finding} found by {result} can't be shown to be answered while the audit log fails its check"
        if key in self.denied:
            item, reason = self.denied[key]
            return f"{finding} {item} was denied ({reason}); a newer baseline must be recorded before promotion"
        asked = self.asked.get(key)
        if not asked:
            return (f"{finding} found by {result} has no item the audit log names, so no answer to it counts; ask "
                    f"about it with {again(*key)}")
        item_id = asked[-1]["item"]
        item = self.by_id.get(item_id)
        if item is None:
            return f"{finding} {item_id} is missing from the queue; ask about it again with {again(*key)}"
        if item not in self.items or not check_audit.intact(item) or self.claimed(item) != key:
            return (f"{finding} {item_id} was edited after it was written, so its answer doesn't count; ask about it "
                    f"again with {again(*key)}")
        if item.get("status") == "open":
            shown = item.get("present") if isinstance(item.get("present"), dict) else {}
            asks = shown.get("approval", self.approval)
            if asks != self.approval:
                # An item that asks for no signature takes an answer that can't prove who gave it.
                proves = isinstance(asks, dict) and asks.get("identity") == "verified" \
                    or self.approval["identity"] == "recorded"
                still = [who for who in self.approval["approvers"]
                         if proves and check_audit.refusal(asks, who, "ssh-sk-touch") is None]
                if still:
                    return (f"{finding} {item_id} holds promotion until {' or '.join(still)} answers it; the passport's "
                            f"approvers changed since it was asked, so to ask those named now, use {again(*key)}")
                return (f"{finding} {item_id} asks approvers the passport no longer names as it did, so they can't "
                        f"clear it; ask about it again with {again(*key)}")
            return f"{finding} {item_id} holds promotion until a person answers it"
        answer = item.get("answer") if isinstance(item.get("answer"), dict) else {}
        want = {"kind": "drift.answered", "item": item_id, "decision": "approved", "by": answer.get("by"),
                "via": answer.get("via"), "verified": check_audit.logged_proof(answer.get("verified"))}
        if answer.get("decision") == "approved" and any(all(e.get(k) == v for k, v in want.items()) for e in self.entries):
            refused, proof = engine.signed_answers.refusal(self.approval, item, self.approvers)
            if refused == "not-named":
                return (f"{finding} {item_id} was approved by {answer.get('by')}, who isn't one of the passport's "
                        f"approvers; ask about it again with {again(*key)}")
            if refused:
                return (f"{finding} {item_id} was approved without the proof of who answered that "
                        f"eval.approval.identity needs: {proof}; ask about it again with {again(*key)}")
            return None
        return (f"{finding} {item_id} has no approval the audit log backs; the queue item alone isn't evidence a "
                f"person answered, so ask about it again with {again(*key)}")


def promotion(persona, e, results=()):
    """Why the persona's passport can't be promoted, or [] when it can: it must be valid,
    its baseline recorded against its exact pins, and no drift recorded since may hold it,
    given the queue and the audit log of the engine e. results are more results.jsonl files,
    such as a hosted schedule's, recorded beside that queue (refusals)."""
    try:
        p = passport(persona)
    except EvalError as err:
        return [str(err)]
    try:
        items = e.items(None)
    except engine.EngineError as err:  # a file that may hold a denial
        return [str(err)]
    return refusals(p, items, results, audit=e.audit_path, keys=e.approvers)


def refusals(p, items, results=(), *, audit, both=False, keys=engine.signed_answers.KEYS_FILE):
    """What holds the checked passport p back from promotion, given the review queue's
    items, more results files, the audit log and the approvers' keys, as promotion decides.
    It reads only what it is given, so a read-only view (roster.py) reaches the same answer
    without settling the queue.

    A finding is looked up in the queue it was sent to. So with results, the drift checked is
    theirs, and the repo's is checked by a call without them, with the local queue: deploy.sh
    makes both. A view with one queue to look in asks for both at once, so the repo's drift
    is never left out: it holds until that queue has its answer. Evaluations that weren't run
    are counted across both either way (unanswered)."""
    own, theirs, problems = gathered(p, results)
    answers = Answers(p, items, audit, keys)
    items, problems = check_audit.usable(items)[0], problems + answers.unusable
    if answers.nameless:
        problems = problems + [f"{answers.nameless} queue item(s) have an id that isn't text, and one may hold a denial; "
                               "review_queue.py list names the file, for a person to put right or move out"]
    found = theirs if results and not both else own + theirs
    why = (answers.problems + problems + holds(p, baseline(p), items, found, answers)
           + unanswered(p, critical(cases(p)), own + theirs, items, answers))
    return [engine.plain(w) for w in why]  # they quote the queue: a denial's reason, say


def gathered(p, results=()):
    """(the repo's entries, those of results, the problems reading them)."""
    own, problems = history(p["passport"], results_file(p))
    theirs = []
    for path in results:
        if Path(path).exists():  # a schedule that hasn't recorded yet has no file
            entries, bad = history(p["passport"], path)
            theirs, problems = theirs + entries, problems + bad
    return own, theirs, problems


def unanswered(p, crit, history, items, answers=None):
    """What holds the passport p back when its trust evaluation keeps failing to answer:
    its latest evaluations on its current pins, in results.jsonl's order (history), were
    all not-run, NOT_RUN_LIMIT or more of them, or CRITICAL_LIMIT or more with the same
    critical case (one of crit) errored in every run, and a person hasn't approved the
    not-run item each sent the review queue, as the audit log must back (Answers; with none
    given, no approval counts). Any other evaluation ends the streak. An entry whose runs
    are missing, empty or not objects names no case as errored, so only the NOT_RUN_LIMIT
    holds it."""
    answers = answers or Answers(p, items, None)
    streak = []
    for entry in history:
        ev = entry.get("eval") or {}
        if ev.get("passport") != p["passport"] or ev.get("pins") != pins_digest(p):
            continue
        streak = streak + [entry] if "not-run" in (ev.get("findings") or []) else []
    errored = set(crit)
    for entry in streak[-CRITICAL_LIMIT:]:
        for run in entry["eval"].get("runs") or [{}]:
            errored &= set(run.get("errored") or []) if isinstance(run, dict) else set()
    if len(streak) < NOT_RUN_LIMIT and not (len(streak) >= CRITICAL_LIMIT and errored):
        return []
    waiting = [w for w in (answers.why((entry["id"], "not-run")) for entry in streak) if w]
    # A denial that can't be matched to its finding may be of one of these.
    waiting += [f"the audit log has a denial of {e['item']}, whose item is gone" for e in answers.stray
                if answers.unmatched.get(e["item"]) == "eval.flagged"
                and recorded_since(e["at"], streak[0].get("at"))]
    if not waiting:
        return []
    text = (f"its last {len(streak)} evaluations on these pins were not run, through "
            f"{streak[-1]['id']}; promotion waits until one meets its baseline or a person approves "
            "each one's not-run item")
    # Said once above: an item that only waits for its answer. The rest need something else.
    more = [w for w in waiting if not w.endswith("until a person answers it")]
    return [text + (f"; critical cases that errored in the last {CRITICAL_LIMIT}: {', '.join(sorted(errored))}"
                    if errored else "") + (f". {'; '.join(more)}" if more else "")]


def drift_found(p, entry, found, answers):
    """The drift findings that need an answer before p is promoted, as (result, finding),
    given its baseline's entry: each one found (results entries) records since the baseline;
    each the log names since then, though its result isn't in found; and each a queue item is
    about that is open or was asked since then. The baseline's own result was accepted with
    the baseline, so only an item about it can hold."""
    since, keys = entry["at"], {}
    for x in found:
        ev = x.get("eval") or {}
        if ev.get("passport") == p["passport"] and "drift" in ev["findings"] and x["id"] != entry["id"] \
                and recorded_since(x.get("at"), since):
            keys[x["id"], "drift"] = True
    for key, asked in answers.asked.items():
        if key[1] == "drift" and any(recorded_since(e["at"], since) for e in asked):
            keys[key] = True
    for item in answers.items:
        key = answers.keys.get(item.get("id"))
        if key and key[1] == "drift" and (item.get("status") == "open" or recorded_since(item.get("createdAt"), since)):
            keys[key] = True
    return list(keys)


def holds(p, entry, items, found=(), answers=None):
    """What holds the passport p back, given its baseline's results.jsonl entry, the review
    queue's items, the results entries recorded beside that queue (found) and what the audit
    log says of the answers (Answers; with none given, no approval counts). Drift recorded
    since the baseline holds until an approval of it counts, whatever became of its item; a
    denial holds it until a newer baseline is recorded."""
    problems = []
    persona = p["passport"]
    answers = answers or Answers(p, items, None)
    if entry["eval"]["pins"] != pins_digest(p):
        problems.append(f"passport {persona} v{p['version']}'s baseline, {entry['id']}, was recorded against other "
                        f"pins; run its trust evaluation against these ({pins_digest(p)}) and record the result "
                        "as its baseline")
    problems += [w for w in map(answers.why, drift_found(p, entry, found, answers)) if w]
    problems += [f"the audit log has a denial of drift {e['item']}, whose item is gone; a newer baseline must be "
                 "recorded before promotion" for e in answers.stray
                 if answers.unmatched.get(e["item"]) != "eval.flagged" and recorded_since(e["at"], entry["at"])]
    # An edited item the log can't match to a result: what it says of itself can't be trusted.
    edited = {i.get("id") for i in answers.items if answers.claimed(i)[1] not in engine.FINDINGS[1:]}
    edited |= {i for i, kind in answers.unmatched.items() if kind == "drift"}
    problems += [f"queue item {i} was edited after it was written, and the audit log doesn't say which result it is "
                 "about; a person moves it out of the queue, which opens nothing: what a result records still holds"
                 for i in sorted(edited, key=str) if i in answers.by_id and i not in answers.keys]
    return problems


def evaluated():
    """The passports with a trust evaluation that are valid, for finding whose a result is."""
    for path in sorted((HIVE / "passports").glob("*/passport.json")):
        try:
            yield passport(path.parent.name)
        except EvalError:
            continue


def ask_again(e, result_id, finding="drift", results=()):
    """Ask a person about a recorded finding again, through the engine e: a new item, made
    from the results entry, that replaces any earlier one. The finding holds as before until
    the new item is answered, so anyone may ask, and asking after a failed write is safe. A
    result that is in no results file is asked about from its item, when that is intact.
    Refused when the finding was denied or is approved already, when it holds nothing, and
    while the log fails its check. Returns the new item."""
    if finding not in ("drift", "not-run"):
        raise EvalError(f"only drift and not-run are asked about again; {finding} holds nothing")
    items, unreadable = e.readable_items(None)
    if unreadable:
        raise EvalError(f"queue file {unreadable[0]['file']} can't be read ({unreadable[0]['problem']}); a person puts "
                        "it right or moves it out first, since it may hold a denial")
    key = (result_id, finding)
    for p in evaluated():
        own, theirs, problems = gathered(p, results)
        entry = next((x for x in theirs + own if x["id"] == result_id
                      and (x.get("eval") or {}).get("passport") == p["passport"]), None)
        answers = Answers(p, items, e.audit_path, e.approvers)
        item = next((i for i in answers.items if answers.keys.get(i.get("id")) == key and check_audit.intact(i)), None)
        if entry is not None or item is not None or key in answers.asked:
            break
    else:
        raise EvalError(f"no evaluation {result_id} of a valid passport is in the results given, the queue or the "
                        "audit log")
    if answers.problems or problems:
        raise EvalError((answers.problems + problems)[0])
    if entry is not None and finding not in entry["eval"]["findings"]:
        raise EvalError(f"{result_id} found no {finding}: it found {', '.join(entry['eval']['findings']) or 'nothing'}")
    base = baseline(p)
    if finding == "drift" and key not in drift_found(p, base, theirs + own, answers):
        raise EvalError(f"{result_id} is from before the current baseline, {base['id']}, so it holds nothing")
    why = answers.why(key)
    if why is None:
        raise EvalError(f"{finding} found by {result_id} is approved already")
    if key in answers.denied:
        raise EvalError(why)
    if entry is None and item is None:
        raise EvalError(f"{result_id} is in no results file given and its item is gone, so there is nothing to show a "
                        "person: restore either from a copy, or record a newer baseline")
    who = next((x["agent"] for x in reversed(answers.entries) if x["kind"] in ("eval.ran", "drift", "eval.flagged")
                and x["agent"]["passport"] == p["passport"]
                and (x.get("result") == result_id or x in answers.asked.get(key, []))), agent(p))
    if entry is None:
        present = {**item["present"], "approval": p["eval"]["approval"]}  # who the passport names now
    else:
        judged = entry["eval"].get("baseline")
        other = next((x for x in own if x["id"] == judged), None) if judged != base["id"] else None
        present = presentation(p, entry, (other or {}).get("eval", {}).get("runs"))
    new = e.drift(who, result_id, present, finding)
    for old in answers.items:  # by the finding the log gives it, not what an edited one says
        if answers.keys.get(old.get("id")) == key and e.item_path(old["id"]).is_file() \
                and json.loads(e.item_path(old["id"]).read_text()).get("status") == "open":
            e.close_item(old["id"], "expired")
    return new


def main():
    ap = argparse.ArgumentParser(description="An agent's trust evaluation: its baseline and promotion.")
    sub = ap.add_subparsers(dest="command", required=True)
    pr = sub.add_parser("promotion", help="Check a passport may be promoted (deployed)")
    pr.add_argument("persona")
    ask = sub.add_parser("ask-again", help="Ask a person about a recorded finding again")
    ask.add_argument("result", help="The id of the evaluation in results.jsonl")
    ask.add_argument("--finding", default="drift", choices=("drift", "not-run"))
    for c in (pr, ask):
        c.add_argument("--state-dir", default=str(engine.DEFAULT_STATE_DIR), help="Where run records live")
        c.add_argument("--queue-dir", help="The review queue (default: queue/ beside --state-dir)")
        c.add_argument("--approvers", metavar="PATH", default=str(engine.signed_answers.KEYS_FILE),
                       help="The keys people sign answers with (default: this hive's approvers file)")
        c.add_argument("--audit", metavar="PATH", help="The audit log that backs its answers (default: audit.jsonl "
                                                       "beside the queue)")
        c.add_argument("--results", action="append", default=[], metavar="PATH",
                       help="Another results.jsonl, recorded beside this queue, e.g. a hosted schedule's: its drift "
                            "is checked here, and the repo's by a call without this")
    sub.add_parser("pins", help="Print the digest of a passport's pins").add_argument("persona")
    args = ap.parse_args()
    if args.command == "pins":
        try:
            print(pins_digest(passport(args.persona)))
        except EvalError as err:
            sys.exit(str(err))
        return 0
    audit = args.audit or (Path(args.queue_dir).expanduser().parent / "audit.jsonl" if args.queue_dir else None)
    e = engine.Engine(args.state_dir, queue=args.queue_dir, audit=audit, log=lambda *a: None,
                      approvers=args.approvers)
    if args.command == "ask-again":
        try:
            item = ask_again(e, args.result, args.finding, args.results)
        except (EvalError, engine.EngineError) as err:
            sys.exit(engine.plain(f"refused: {err}"))
        print(f"asked: {item['id']}; it holds until a person answers it with review_queue.py approve or deny")
        return 0
    problems = promotion(args.persona, e, args.results)
    for problem in problems:
        print(f"refused: {problem}", file=sys.stderr)
    if not problems:
        print(f"{args.persona}: baseline recorded against its pins, and no drift holds it")
        if passport(args.persona)["eval"]["approval"]["identity"] == "verified":
            print(f"note: {engine.signed_answers.LIMIT}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
