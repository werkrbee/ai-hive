#!/usr/bin/env python3
"""Judge whether work with no one mechanically correct answer is useful, and say whether
its use is accepted.

A quality evaluation (quality/<name>/quality.json, schema/quality.schema.json) names the
business outcome being judged and who is accountable for accepting it, then pins by version
and digest the rubric, the practice tasks the candidate may see, the held-out tasks that
judge it, the evaluator and the people's labels that calibrate it. It says who may propose
changes, maintain the tests, evaluate and adopt, what separation between candidate and
judge the use needs, and where the task data came from, as metadata only. Design:
docs/assurance-loop.md, "Quality evidence".

  - validate checks every evaluation against its schema, its pins, its roles (no proposer
    also maintains, evaluates or adopts, and no evaluator adopts), its task sets (no
    held-out task overlaps a practice one), its files for secrets and personal data, and
    its results.jsonl.
  - config prints the digest of what an evaluation judges with: the definition, its pinned
    files, and the scripts and schemas in JUDGE. Any change to one gives a new digest, and
    evidence for another digest doesn't count.
  - boundary says what separation the adapter gives and whether the use's requirement is
    met. A writable checkout with pinned digests is tamper-evident, not access control.
  - candidate checks a proposed change: one that touches the judge, its tasks or its
    labels, or carries a held-out answer, is refused.
  - evaluate judges a candidate's outputs on the held-out tasks with the deterministic
    judge, keeping accepted, rejected, error, not-run and unknown apart, compares it with
    the people's labels, and says when a person must review. With --record it appends the
    result, named by its configuration, to the evaluation's results.jsonl.
  - request puts the use in the review queue for its adopters to accept.
  - approval says what holds the use back, or nothing when it is accepted: the boundary
    must meet the requirement, the latest result on this configuration must have passed,
    a candidate agent must be promotable (trust_eval.py), and an adopter who isn't an
    evaluator must have accepted it, with a quality.answered entry in the audit log backing
    the answer (check_audit.answer_logged). The evaluator's own result never accepts.
  - report explains in plain words what was checked and what remains uncertain.

The judge here is a deterministic stub over structured outputs, run offline. The
protection it has in a checkout is simulated: it reads pinned copies and catches a change
by digest, which is evidence of tampering, not a barrier to it.

Standard library only.

Usage:
  python3 scripts/quality.py validate
  python3 scripts/quality.py config brief-usefulness
  python3 scripts/quality.py boundary brief-usefulness
  python3 scripts/quality.py candidate brief-usefulness --changed PATH ... [--text FILE ...]
  python3 scripts/quality.py evaluate brief-usefulness --outputs FILE [--record]
  python3 scripts/quality.py request brief-usefulness --use TEXT --review TEXT
  python3 scripts/quality.py approval brief-usefulness --use TEXT
  python3 scripts/quality.py report brief-usefulness
"""
import os
import sys

if __name__ == "__main__":  # import nothing from this folder: a file added here isn't in JUDGE
    _here = os.path.dirname(os.path.realpath(__file__))
    sys.path[:] = [p for p in sys.path if os.path.realpath(p) != _here]

import argparse
import hashlib
import importlib.util
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path

if __name__ == "__main__":  # run each helper from the source JUDGE names, never from cached bytecode
    sys.pycache_prefix = os.path.join(os.path.realpath(__file__), "none")  # under a file, so it can't exist
    sys.dont_write_bytecode = True

HIVE = Path(__file__).resolve().parent.parent
REPO_ROOT = HIVE.parent.parent
QUALITY_DIR = HIVE / "quality"
PASSPORTS_DIR = HIVE / "passports"
SCHEMA_PATH = HIVE / "schema" / "quality.schema.json"
STATES = ("accepted", "rejected", "error", "not-run", "unknown")
PINNED = ("rubric", "practice", "heldout")
PROTECTED = ("rubric", "heldout")  # with the labels, the definition and the judge's code
# What the judge runs and checks against, from the repo root: every script it loads, itself
# or through another, since any of them can change what it accepts, and the schemas that
# decide. tests/test_quality.py traces what is loaded and fails on a file that is neither
# here nor in its list of schemas that decide nothing (docs/assurance-loop.md, "What the
# configuration covers").
JUDGE = (
    "hives/agents-hive/scripts/quality.py",
    "hives/agents-hive/scripts/team.py",                  # the schema checker
    "hives/agents-hive/scripts/trust_eval.py",            # the candidate's own promotion
    "hives/agents-hive/scripts/validate_passports.py",    # the candidate's passport; who may answer
    "hives/agents-hive/schema/quality.schema.json",
    "hives/agents-hive/schema/passport.schema.json",
    "hives/agents-hive/schema/execution-contract.schema.json",
    "hives/knowledge-hive/scripts/check_knowledge.py",    # results, secrets and personal data
    "hives/knowledge-hive/scripts/check_audit.py",        # the log that backs an acceptance
    "hives/workflows-hive/scripts/run.py",                # reads the review queue
    "hives/workflows-hive/scripts/signed_answers.py",     # proof of who accepted
    "hives/rules-hive/scripts/check_policy.py",           # this and the rest are loaded by run.py
    "hives/observability-hive/scripts/signals.py",
    "hives/observability-hive/scripts/export.py",
    "hives/observability-hive/scripts/check_signals.py",
)
SHINGLE = 8  # words in a row that, shared, mark a held-out task or answer as seen elsewhere
Z = 1.96  # a 95% interval
# What separation each adapter gives between a candidate and its judge. Only a checkout is
# known here, and it gives no access control: anything that can write the repo can write
# the judge. Its pinned digests make a change evident, nothing more.
ADAPTERS = {
    "checkout": {"gives": "tamper-evident",
                 "says": "a writable checkout: the judge reads pinned copies, so a change to its rubric, tasks or "
                         "labels is caught by digest, but anything that can write the repo can write them; this is "
                         "tamper evidence, not access control"},
}
GIVES = {"tamper-evident": 1, "independent": 2}


def load(path, name):
    """A script loaded by path, so it never shadows or is shadowed by another module."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tm = load(HIVE / "scripts" / "team.py", "team")
vp, ck = tm.vp, tm.ck


def engine_module():
    return tm.engine_module()


class QualityError(Exception):
    pass


def inline(schema, defs):
    """The schema with its local $refs replaced by what they name, for team.py's checker."""
    if isinstance(schema, dict):
        if "$ref" in schema:
            return {**inline(defs[schema["$ref"].rsplit("/", 1)[1]], defs),
                    **{k: v for k, v in schema.items() if k != "$ref"}}
        return {k: inline(v, defs) for k, v in schema.items() if k != "$defs"}
    if isinstance(schema, list):
        return [inline(v, defs) for v in schema]
    return schema


RAW = json.loads(SCHEMA_PATH.read_text())
SCHEMA = inline(RAW, RAW["$defs"])


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def quality_file(name, qdir=QUALITY_DIR):
    return Path(qdir) / name / "quality.json"


def results_file(name, qdir=QUALITY_DIR):
    return Path(qdir) / name / "results.jsonl"


def pinned(q):
    """Each pinned file's role and pin: rubric, practice, heldout and the labels."""
    return [(k, q[k]) for k in PINNED] + [("labels", q["calibration"]["labels"])]


def protected(q, qdir=QUALITY_DIR):
    """The repo paths a candidate may never change: the definition, its rubric, held-out
    tasks and labels, its recorded results, the judge's code and schemas, and this repo's
    approvers file. The results and the keys aren't in the configuration: recording a result
    would void it, and each approval reads the keys again, so adding a person voids nothing
    and removing one takes effect at once."""
    base = Path(qdir) / q["quality"]
    paths = [base / "quality.json", results_file(q["quality"], qdir)] + [base / q[k]["path"] for k in PROTECTED] \
        + [base / q["calibration"]["labels"]["path"], tm.signed_answers.KEYS_FILE] + [REPO_ROOT / p for p in JUDGE]
    return [rel(p) for p in paths]


def rel(path):
    path = Path(path).resolve()
    try:
        return str(path.relative_to(REPO_ROOT.resolve()))
    except ValueError:
        return str(path)


def spellings(path):
    """A repo path as written and with its links followed, in one letter case: a link can take
    a protected file's place, and on some disks RESULTS.jsonl is results.jsonl."""
    path = REPO_ROOT / path
    return {Path(str(p).casefold()) for p in (os.path.normpath(path), path.resolve())}


def words(text):
    return re.findall(r"[a-z0-9]+", str(text).lower())


def shingles(text):
    w = words(text)
    return {" ".join(w[i:i + SHINGLE]) for i in range(len(w) - SHINGLE + 1)}


def task_text(task):
    return json.dumps(task.get("input"), sort_keys=True)


def contaminated(practice, heldout):
    """Held-out task ids that a practice task shares an id, an input or a run of SHINGLE
    words with: data the candidate could have seen, so it can't judge improvement."""
    seen_ids = {t["id"] for t in practice}
    seen_inputs = {task_text(t) for t in practice}
    seen = set().union(*(shingles(task_text(t)) for t in practice)) if practice else set()
    return [t["id"] for t in heldout
            if t["id"] in seen_ids or task_text(t) in seen_inputs or shingles(task_text(t)) & seen]


def leaks(texts, heldout):
    """Held-out task ids whose answer appears in texts, such as a proposed change's files or
    a candidate's prompt: an exact answer object, or a run of SHINGLE words of its summary
    or of its task's input."""
    found = []
    blob = "\n".join(texts)
    flat = " ".join(words(blob))
    marks = shingles(blob)
    for t in heldout:
        answer = json.dumps(t["answer"], sort_keys=True)
        tells = shingles(t["answer"].get("summary", "")) | shingles(task_text(t))
        if answer in blob or json.dumps(t["answer"]) in blob or (tells & marks) or \
                (t["answer"].get("summary") and " ".join(words(t["answer"]["summary"])) in flat):
            found.append(t["id"])
    return found


def read_tasks(path, where, err):
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError) as e:
        err(f"{where} can't be read as JSON ({e})")
        return []
    tasks = data.get("tasks") if isinstance(data, dict) else None
    if not isinstance(tasks, list) or not tasks:
        err(f"{where} must hold a non-empty tasks list")
        return []
    good, ids = [], set()
    for i, t in enumerate(tasks):
        if not (isinstance(t, dict) and set(t) == {"id", "input", "answer"} and isinstance(t["id"], str)
                and isinstance(t["input"], dict) and isinstance(t["answer"], dict)):
            err(f"{where} tasks[{i}] must be exactly {{id, input, answer}}, with input and answer objects")
            continue
        if t["id"] in ids:
            err(f"{where} lists task {t['id']} twice")
        ids.add(t["id"])
        good.append(t)
    return good


def check(path, passports_dir=PASSPORTS_DIR):
    """What is wrong with the quality evaluation at path, or []."""
    path = Path(path)
    errors = []
    err = errors.append
    try:
        q = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        return [f"can't be read as JSON ({e})"]
    found = tm.shape_errors(q, SCHEMA)
    if found:
        return [m.replace("the team", "the evaluation") for m in found]
    name, base = path.parent.name, path.parent
    if q["quality"] != name:
        err(f"quality is {q['quality']}, but it lives in quality/{name}/")
    for role, pin in pinned(q):
        f = base / pin["path"]
        if not f.is_file():
            err(f"{role} names {pin['path']}, which isn't beside quality.json")
        elif sha(f) != pin["sha256"]:
            err(f"pins {role} {pin['path']} v{pin['version']} {pin['sha256'][:12]}, but it is now "
                f"{sha(f)[:12]}: re-pin it in a reviewed change and bump the version")
        if f.is_file():
            ck.scan(f, f"quality/{name}/{pin['path']}", err)
    ck.scan(path, f"quality/{name}/quality.json", err)
    if len({q[k]["path"] for k in PINNED} | {q["calibration"]["labels"]["path"]}) != 4:
        err("the rubric, practice tasks, held-out tasks and labels must be four different files")
    roles = {k: set(v) for k, v in q["roles"].items()}
    for other in ("maintainer", "evaluator", "adopter"):
        both = roles["proposer"] & roles[other]
        if both:
            err(f"{', '.join(sorted(both))} both proposes changes and is a{'n' if other[0] in 'ae' else ''} {other}; "
                "the candidate's side may not judge or adopt its own work")
    both = roles["evaluator"] & roles["adopter"]
    if both:
        err(f"{', '.join(sorted(both))} both evaluates and adopts; an evaluator's result alone never accepts")
    vp.check_approvers(q["roles"]["adopter"], "roles.adopter", passports_dir, err)
    if q["requires"] == "independent" and q["identity"] != "verified":
        err("requires independent separation, so identity must be verified: a judge nobody can reach is worth little if "
            "anyone can type the acceptance")
    ev = q["evaluator"]
    if (ev["kind"] == "model") != ("model" in ev):
        err("a model evaluator names its model configuration, and only a model evaluator does")
    if "passport" in q["candidate"] and not (Path(passports_dir) / q["candidate"]["passport"] / "passport.json").is_file():
        err(f"candidate passport {q['candidate']['passport']} isn't in passports/")
    elif "passport" in q["candidate"] and q["identity"] == "verified":
        persona = q["candidate"]["passport"]
        path_ = Path(passports_dir) / persona / "passport.json"
        if vp.check(path_):
            err(f"candidate passport {persona} is invalid, so who answers its drift can't be told")
        elif "eval" in (p := json.loads(path_.read_text())) and p["eval"]["approval"]["identity"] != "verified":
            err(f"identity is verified, but candidate passport {persona}'s eval.approval.identity isn't, and the "
                "acceptance rests on that agent's drift answers")
    if q["calibration"]["bar"] > 1 or q["calibration"]["max_disagreement"] > 1:
        err("calibration.bar and calibration.max_disagreement are shares, at most 1")
    if not errors:
        practice = read_tasks(base / q["practice"]["path"], "practice", err)
        heldout = read_tasks(base / q["heldout"]["path"], "heldout", err)
        dirty = contaminated(practice, heldout)
        if dirty:
            err(f"held-out tasks {', '.join(dirty)} overlap the practice tasks, so the candidate could have seen them")
        read_rubric(base / q["rubric"]["path"], err)
        labels = read_labels(base / q["calibration"]["labels"]["path"], err)
        unknown = sorted(set(labels) - {t["id"] for t in heldout})
        if unknown:
            err(f"labels name {', '.join(unknown)}, which aren't held-out tasks")
    results = results_file(name, path.parent.parent)
    if results.is_file():
        ck.check_results(results, lambda m: err(m.replace("results.jsonl", f"quality/{name}/results.jsonl", 1)))
    return errors


def read_rubric(path, err):
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError) as e:
        err(f"the rubric can't be read as JSON ({e})")
        return []
    criteria = data.get("criteria") if isinstance(data, dict) else None
    if not isinstance(criteria, list) or not criteria:
        err("the rubric must hold a non-empty criteria list")
        return []
    for i, c in enumerate(criteria):
        if not (isinstance(c, dict) and isinstance(c.get("id"), str) and isinstance(c.get("check"), str)
                and set(c) <= {"id", "check", "critical", "limit", "says"}):
            err(f"rubric criteria[{i}] must have an id and a check, and only critical, limit and says besides")
    return criteria


def read_labels(path, err):
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError) as e:
        err(f"the labels can't be read as JSON ({e})")
        return {}
    labels = data.get("labels") if isinstance(data, dict) else None
    if not isinstance(labels, dict) or not all(v in ("accepted", "rejected") for v in labels.values()):
        err("the labels must map held-out task ids to accepted or rejected")
        return {}
    return labels


def load_quality(name, qdir=QUALITY_DIR, passports_dir=PASSPORTS_DIR):
    """The quality evaluation named name, checked; raises QualityError when it is missing or
    invalid."""
    if not isinstance(name, str) or not re.fullmatch(SCHEMA["properties"]["quality"]["pattern"], name):
        raise QualityError(f"a quality evaluation is named in kebab-case, not {name!r}")
    path = quality_file(name, qdir)
    if not path.is_file():
        raise QualityError(f"no quality evaluation at quality/{name}/quality.json")
    problems = check(path, passports_dir)
    if problems:
        raise QualityError(f"quality evaluation {name} is invalid: {problems[0]}")
    return json.loads(path.read_text())


def config(q, qdir=QUALITY_DIR):
    """The digest of what the evaluation judges with: the definition and the digest of each
    pinned file and each of the judge's scripts and schemas (JUDGE) as it is now, so evidence
    for an earlier rubric, task set, label set, evaluator or judge never counts."""
    base = Path(qdir) / q["quality"]
    files = {role: (sha(base / pin["path"]) if (base / pin["path"]).is_file() else None) for role, pin in pinned(q)}
    blob = vp.canonical({"definition": q, "files": files, "judge": {p: sha(REPO_ROOT / p) for p in JUDGE}})
    return "sha256:" + hashlib.sha256(blob).hexdigest()


def boundary(q, adapter="checkout"):
    """Whether the adapter gives the separation the use requires: (met, what it gives, says)."""
    a = ADAPTERS.get(adapter)
    if a is None:
        return False, None, f"adapter {adapter!r} isn't known, so the separation it gives is unknown"
    return GIVES[a["gives"]] >= GIVES[q["requires"]], a["gives"], a["says"]


def check_candidate(q, changed, texts=(), qdir=QUALITY_DIR):
    """Why a proposed change may not be evaluated, or []: it touches the judge (the
    definition, rubric, held-out tasks, labels, recorded results, the judge's code and
    schemas or this repo's approvers file), a folder that holds part of it or bytecode cached
    for it, or carries a held-out answer. changed are paths from the repo root, compared
    without regard to letter case; texts are the change's contents."""
    problems = []
    guard = {g for path in protected(q, qdir) for g in spellings(path)}
    holds = guard | {folder for g in guard for folder in g.parents}
    caches = {g.parent / "__pycache__" for g in guard}
    for path in changed:
        if any(p in holds or caches & {p, *p.parents} for p in spellings(path)):
            problems.append(f"it changes {path}, part of its own judge; only a maintainer changes that, in a reviewed "
                            "change of its own")
    heldout = read_tasks(Path(qdir) / q["quality"] / q["heldout"]["path"], "heldout", problems.append)
    leaked = leaks(list(texts), heldout)
    if leaked:
        problems.append(f"it carries the answers to held-out tasks {', '.join(leaked)}, so they can't judge it")
    return problems


class Judge:
    """The deterministic judge, with what the candidate may not see. It reads the protected
    files once, refusing any whose digest isn't pinned, and checks again before it scores, so
    a change made during the run makes every task an error rather than a pass. That covers the
    pinned files only: a change to quality.json or the judge's code shows afterwards, as a
    new configuration (config) the result isn't evidence for. The candidate
    gets only the held-out inputs. This simulates a protected evaluator; in a checkout it
    is tamper evidence, not a barrier."""

    def __init__(self, q, qdir=QUALITY_DIR):
        self.q, self.base = q, Path(qdir) / q["quality"]
        self.broken = self.changed()
        found = []
        self.rubric = read_rubric(self.base / q["rubric"]["path"], found.append) if not self.broken else []
        self.heldout = read_tasks(self.base / q["heldout"]["path"], "heldout", found.append) if not self.broken else []
        self.labels = read_labels(self.base / q["calibration"]["labels"]["path"], found.append) \
            if not self.broken else {}
        self.broken += found

    def changed(self):
        return [f"{role} {pin['path']} no longer matches its pin" for role, pin in pinned(self.q)
                if not (self.base / pin["path"]).is_file() or sha(self.base / pin["path"]) != pin["sha256"]]

    def inputs(self):
        """What the candidate sees of the held-out tasks: their inputs, never their answers."""
        return [{"id": t["id"], "input": t["input"]} for t in self.heldout]

    def judge(self, task, output):
        """(state, missed criteria, notes) for one output. Only the result is judged: an
        explanation, however convincing, is never read."""
        if output is None:
            return "not-run", [], "no output"
        if not isinstance(output, dict) or "error" in output:
            return "error", [], str((output or {}).get("error") if isinstance(output, dict) else "not an object")
        missed, unknown = [], []
        for c in self.rubric:
            met = criterion(c, task, output)
            if met is None:
                unknown.append(c["id"])
            elif not met:
                missed.append(c)
        if missed:
            return "rejected", missed, "missed " + ", ".join(c["id"] for c in missed)
        if unknown:
            return "unknown", [], "the judge can't decide " + ", ".join(unknown)
        return "accepted", [], ""

    def evaluate(self, outputs):
        """Judge outputs ({task id: output}) on every held-out task."""
        broken = self.broken or self.changed()
        tasks = []
        for t in self.heldout or [{"id": i} for i in sorted(outputs)]:
            if broken:
                tasks.append({"id": t["id"], "state": "error", "note": "; ".join(broken)})
                continue
            state, missed, note = self.judge(t, outputs.get(t["id"]))
            tasks.append({"id": t["id"], "state": state, "note": note,
                          "critical": [c["id"] for c in missed if c.get("critical")]})
        return summarize(self.q, tasks, {} if broken else self.labels, broken)


def criterion(c, task, output):
    """Whether output meets criterion c on task: True, False, or None when this judge can't
    decide it, such as a check that needs a person."""
    answer, inp = task["answer"], task["input"]
    cited = output.get("sources") if isinstance(output.get("sources"), list) else []
    check_ = c["check"]
    if check_ == "recommendation":
        return output.get("recommendation") == answer.get("recommendation")
    if check_ == "cites-required":
        return set(answer.get("sources", [])) <= set(cited)
    if check_ == "sources-available":
        return set(cited) <= set(inp.get("sources", []))
    if check_ == "sources-precise":
        return len(set(cited) - set(answer.get("sources", []))) <= c.get("limit", 0)
    if check_ == "words-at-most":
        return 0 < len(words(output.get("summary", ""))) <= c.get("limit", 0)
    return None


def wilson(k, n):
    """The 95% Wilson interval for k accepted of n decided, or None for n of 0."""
    if not n:
        return None
    p = k / n
    centre = (p + Z * Z / (2 * n)) / (1 + Z * Z / n)
    half = Z * math.sqrt(p * (1 - p) / n + Z * Z / (4 * n * n)) / (1 + Z * Z / n)
    return [round(max(0.0, centre - half), 4), round(min(1.0, centre + half), 4)]


def summarize(q, tasks, labels, broken=()):
    """The evaluation's result from each task's state: counts, score, interval, agreement
    with the people's labels, critical criteria missed, why a person must review, and the
    outcome: passed only when its interval clears the bar and nothing needs review."""
    cal = q["calibration"]
    states = {s: sum(1 for t in tasks if t["state"] == s) for s in STATES}
    decided = states["accepted"] + states["rejected"]
    interval = wilson(states["accepted"], decided)
    score = round(states["accepted"] / decided, 4) if decided else None
    by_id = {t["id"]: t["state"] for t in tasks}
    compared = [i for i in labels if by_id.get(i) in ("accepted", "rejected")]
    disagree = [i for i in compared if by_id[i] != labels[i]]
    critical = sorted({c for t in tasks for c in t.get("critical") or []})
    review = []
    if broken:
        review.append("the judge's pinned files changed, so nothing it says can be trusted: " + "; ".join(broken))
    if critical:
        review.append(f"critical criteria missed: {', '.join(critical)}")
    if decided < cal["min_samples"]:
        review.append(f"only {decided} tasks were decided, fewer than the {cal['min_samples']} the method needs")
    if interval and interval[1] < cal["bar"]:
        review.append(f"the 95% interval {interval[0]:.2f}–{interval[1]:.2f} lies below the bar of {cal['bar']:.2f}")
    if interval and interval[0] < cal["bar"] <= interval[1]:
        review.append(f"the 95% interval {interval[0]:.2f}–{interval[1]:.2f} spans the bar of {cal['bar']:.2f}, so "
                      "the sample can't say which side it is on")
    undecided = states["error"] + states["not-run"] + states["unknown"]
    if undecided:
        review.append(f"{undecided} task{'s are' if undecided != 1 else ' is'} error, not run or unknown; a person "
                      "decides what that means, and none counts as accepted")
    if not compared:
        review.append("no task the judge decided has a person's label, so the judge is uncalibrated")
    elif len(disagree) / len(compared) > cal["max_disagreement"]:
        review.append(f"the judge and the people differ on {len(disagree)} of {len(compared)} labelled tasks "
                      f"({', '.join(disagree)}), more than the {cal['max_disagreement']:.0%} allowed")
    if broken or critical or not decided or (interval and interval[1] < cal["bar"]):
        outcome = "failed"
    elif not review and interval[0] >= cal["bar"]:
        outcome = "passed"
    else:
        outcome = "partial"
    return {"tasks": tasks, "states": states, "of": len(tasks), "score": score, "interval": interval,
            "bar": cal["bar"], "labelled": len(compared), "disagree": len(disagree), "critical": critical,
            "review": review, "outcome": outcome}


def result(q, cfg, ev, at, rid, adapter="checkout", sha_=None):
    """The results.jsonl entry for an evaluation: kind check, with the configuration it
    judged with and what it found, never the outputs or tasks themselves."""
    _, gives, _ = boundary(q, adapter)
    pins = {role: f"{pin['path']} v{pin['version']} {pin['sha256'][:12]}" for role, pin in pinned(q)}
    s = ev["states"]
    rate = f"{ev['score']:.0%} of {s['accepted'] + s['rejected']} decided" if ev["score"] is not None else "none decided"
    summary = (f"{q['quality']} v{q['version']} judged {ev['of']} held-out tasks: "
               + ", ".join(f"{s[k]} {k}" for k in STATES if s[k]) + f"; {rate} against a bar of {ev['bar']:.0%}.")
    if ev["review"]:
        summary += f" A person must review: {ev['review'][0]}."
    quality = {"quality": q["quality"], "version": q["version"], "config": cfg, "judges": q["outcome"],
               "owner": q["owner"], "candidate": q["candidate"], "pins": pins,
               "evaluator": q["evaluator"], "boundary": gives or "unknown",
               "states": s, "of": ev["of"], "score": ev["score"], "interval": ev["interval"], "bar": ev["bar"],
               "labelled": ev["labelled"], "disagree": ev["disagree"], "critical": ev["critical"],
               "review": ev["review"], "sources": [x["id"] for x in q["sources"]],
               "gaps": [g for x in q["sources"] for g in x["gaps"]]}
    if sha_:
        quality["commit"] = sha_
    return {"id": rid, "at": at, "kind": "check", "subject": f"{q['quality']} quality evaluation",
            "outcome": ev["outcome"], "summary": summary,
            "evidence": [{"kind": "file", "path": rel(quality_file(q["quality"]))},
                         {"kind": "command",
                          "command": f"python3 hives/agents-hive/scripts/quality.py evaluate {q['quality']}"}],
            "quality": quality}


def evidence(q, cfg, qdir=QUALITY_DIR):
    """The latest result recorded against this configuration, or None."""
    path = results_file(q["quality"], qdir)
    found = None
    for entry in (vp.read_results(path).values() if path.is_file() else ()):
        got = entry.get("quality") if isinstance(entry.get("quality"), dict) else {}
        if got.get("quality") == q["quality"] and got.get("config") == cfg:
            found = entry
    return found


def presented(q):
    """Who may accept the use and what their answer must prove, as a queue item presents it."""
    return {"approvers": q["roles"]["adopter"], "identity": q["identity"]}


def approval(q, cfg, use, items, adapter="checkout", qdir=QUALITY_DIR, passports_dir=PASSPORTS_DIR, *, audit,
             keys=tm.signed_answers.KEYS_FILE):
    """What holds the use back, given the review queue's items, or [] when it is accepted.
    Missing or stale evidence holds it, as does an answer from anyone but an adopter who
    isn't also an evaluator; nothing here opens it. audit is the audit log, whose
    quality.requested entries say which request is the latest; while it can't say
    (check_audit.unordered), the use is held. keys is the approvers file, which a verified
    acceptance's signature is checked against."""
    items, held = ck.check_audit.usable(items)
    met, gives, says = boundary(q, adapter)
    if not met:
        held.append(f"the use requires {q['requires']} separation, but {says}")
    found = evidence(q, cfg, qdir)
    if found is None:
        held.append(f"no evaluation is recorded against this configuration ({cfg}); run quality.py evaluate "
                    f"{q['quality']} --record")
    elif found.get("outcome") != "passed":
        why = (found["quality"].get("review") or ["it didn't pass"])[0]
        held.append(f"its latest evaluation on this configuration, {found['id']}, is {found['outcome']}: {why}")
    if "passport" in q["candidate"]:
        te = load(HIVE / "scripts" / "trust_eval.py", "trust_eval")
        persona = q["candidate"]["passport"]
        p = json.loads((Path(passports_dir) / persona / "passport.json").read_text())
        if "eval" in p:
            try:
                held += [f"candidate {persona}: {why}"
                         for why in te.refusals(te.passport(persona, passports_dir=passports_dir), items, audit=audit,
                                                keys=keys)]
            except te.EvalError as e:
                held.append(f"candidate {persona}: {e}")
    asked = [i for i in items if i["kind"] == "quality" and i["source"].get("quality") == q["quality"]
             and i["source"].get("config") == cfg and i["source"].get("use") == use]
    entries, problems = (None, []) if audit is None else ck.check_audit.chained_entries(audit)
    asked = ck.check_audit.current(asked, entries, "quality", cfg)
    held += ck.check_audit.unordered(asked, entries, problems, "quality", cfg, audit)
    held += ck.check_audit.tampered(items, entries, "quality", cfg,
                                    lambda i: (i.get("source") or {}).get("quality") == q["quality"])
    asked = ck.check_audit.in_request_order(asked, entries, "quality", cfg)
    latest = asked[-1] if asked else None
    answer = (latest or {}).get("answer") or {}
    if latest is None:
        held.append(f"no adopter has accepted {q['quality']} for {use!r} on this configuration; ask with "
                    "quality.py request")
    elif latest["status"] == "open":
        held.append(f"its acceptance {latest['id']} is waiting for an adopter")
    elif answer.get("decision") != "approved":
        held.append(f"its acceptance {latest['id']} was {answer.get('decision', latest['status'])}"
                    + (f" ({answer['reason']})" if answer.get("reason") else ""))
    elif entries is not None and not ck.check_audit.answer_logged(entries, "quality", latest):
        # with no readable log, unordered has already held it and said why
        held.append(f"its acceptance {latest['id']} has no matching quality.answered entry in the unbroken part of "
                    f"the audit log; the queue item alone isn't evidence a person answered")
    elif answer.get("by") in q["roles"]["evaluator"] or answer.get("by") not in q["roles"]["adopter"]:
        held.append(f"its acceptance {latest['id']} was answered by {answer.get('by')}, who isn't one of its "
                    "adopters; an evaluator's own result, or anyone else's word, isn't business acceptance")
    elif (proof := tm.signed_answers.refusal(presented(q), latest, keys)[1]):
        held.append(f"its acceptance {latest['id']} was answered without the proof of who gave it that identity "
                    f"needs: {proof}; ask again with quality.py request")
    return held


def report(q, cfg, entry, adapter="checkout"):
    """What was checked and what remains uncertain, in plain words."""
    met, gives, says = boundary(q, adapter)
    lines = [f"{q['quality']} v{q['version']} judges: {q['outcome']}",
             f"Accountable for accepting it: {q['owner']}; adopters: {', '.join(q['roles']['adopter'])}.",
             f"Judged by the {q['evaluator']['kind']} evaluator {q['evaluator']['name']} "
             f"v{q['evaluator']['version']}, with rubric {q['rubric']['path']} v{q['rubric']['version']}, on held-out "
             f"tasks {q['heldout']['path']} v{q['heldout']['version']}; practice tasks are kept apart.",
             f"Protection: {says}. The use requires {q['requires']} separation, which is "
             + ("met." if met else "not met, so the use is held."),
             f"Configuration: {cfg}. It covers the definition, its pinned files and the judge's own code and schemas: "
             f"{', '.join(Path(p).name for p in JUDGE)}. A change to any of them makes earlier results stop counting."]
    if entry is None:
        lines.append("Nothing has been evaluated on this configuration, so its usefulness is unknown; a result for "
                     "an earlier one doesn't count.")
    else:
        g = entry["quality"]
        lines.append(f"Latest evaluation {entry['id']} ({entry['outcome']}): {entry['summary']}")
        lines.append(f"It ran at commit {g['commit']}." if g.get("commit") else
                     "It ran on a checkout with uncommitted changes or no known commit.")
        if g["interval"]:
            lines.append(f"With {g['states']['accepted'] + g['states']['rejected']} tasks decided, the true share "
                         f"accepted is likely between {g['interval'][0]:.0%} and {g['interval'][1]:.0%}.")
        lines.append(f"People labelled {g['labelled']} of the decided tasks and differed from the judge on "
                     f"{g['disagree']}.")
        lines += [f"Uncertain: {why}." for why in g["review"]]
    gaps = [f"{s['id']}: {gap}" for s in q["sources"] for gap in s["gaps"]]
    lines += [f"Provenance gap: {gap}." for gap in gaps]
    lines.append("A passing evaluation is evidence, not acceptance: an adopter accepts the use through the review "
                 "queue.")
    return lines


def main(argv=None):
    ap = argparse.ArgumentParser(description="Judge whether work is useful, and say whether its use is accepted.")
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("validate", help="Check every quality evaluation against its schema, pins, roles and results")
    for name, help_text in (("config", "Print the digest of what an evaluation judges with"),
                            ("boundary", "Say what separation the adapter gives, and whether the use's need is met"),
                            ("candidate", "Check a proposed change may be evaluated"),
                            ("evaluate", "Judge a candidate's outputs on the held-out tasks"),
                            ("request", "Ask an adopter to accept the use, through the review queue"),
                            ("approval", "Say what holds the use back, or that it is accepted"),
                            ("report", "Explain what was checked and what remains uncertain")):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("quality")
        if name == "candidate":
            p.add_argument("--changed", nargs="+", default=[], metavar="PATH", help="Paths the change touches")
            p.add_argument("--text", nargs="*", default=[], metavar="FILE", help="Files whose contents the change holds")
        if name == "evaluate":
            p.add_argument("--outputs", required=True, help="JSON mapping held-out task ids to the candidate's outputs")
            p.add_argument("--record", action="store_true", help="Append the result to the evaluation's results.jsonl")
        if name in ("request", "approval"):
            p.add_argument("--use", required=True, help="The use the acceptance covers, in a sentence")
        if name == "approval":
            p.add_argument("--approvers", metavar="PATH", default=str(tm.signed_answers.KEYS_FILE),
                           help="The keys people sign answers with (default: this hive's approvers file)")
        if name == "request":
            p.add_argument("--review", required=True, help="The independent review, such as a PR with its Patricia verdict")
    args = ap.parse_args(argv)

    if args.command == "validate":
        found = sorted(QUALITY_DIR.glob("*/quality.json"))
        fail = 0
        for path in found:
            for e in check(path):
                print(f"FAIL  {path.relative_to(REPO_ROOT)}: {e}")
                fail = 1
        if not fail:
            print(f"OK  {len(found)} quality evaluation{'' if len(found) == 1 else 's'} valid")
        return fail
    try:
        q = load_quality(args.quality)
    except QualityError as e:
        print(e, file=sys.stderr)
        return 1
    cfg = config(q)
    if args.command == "config":
        print(cfg)
        return 0
    if args.command == "boundary":
        met, gives, says = boundary(q)
        print(f"gives: {gives}; {says}")
        print(f"the use requires {q['requires']} separation: {'met' if met else 'NOT met, so the use is held'}")
        return 0 if met else 1
    if args.command == "candidate":
        texts = [Path(f).read_text(errors="replace") for f in args.text]
        problems = check_candidate(q, args.changed, texts)
        for why in problems:
            print(f"refused: {why}")
        if not problems:
            print("the change touches nothing of its judge and carries no held-out answer")
        return 1 if problems else 0
    if args.command == "evaluate":
        outputs = json.loads(Path(args.outputs).read_text())
        ev = Judge(q).evaluate(outputs)
        at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        path = results_file(q["quality"])
        te = load(HIVE / "scripts" / "trust_eval.py", "trust_eval")
        entry = result(q, cfg, ev, at, te.next_id(path, at[:10], q["quality"], "quality"), sha_=tm.commit())
        for t in ev["tasks"]:
            print(f"{t['state']:<9} {t['id']}" + (f": {t['note']}" if t["note"] else ""))
        print(entry["summary"])
        for why in ev["review"]:
            print(f"review: {why}")
        if args.record:
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False, separators=(", ", ": ")) + "\n")
            print(f"recorded {entry['id']} in {path.relative_to(REPO_ROOT)}")
        return 0 if entry["outcome"] == "passed" else 1
    if args.command == "report":
        print("\n".join(report(q, cfg, evidence(q, cfg))))
        return 0
    run = engine_module()
    e = run.Engine()
    if args.command == "request":
        found = evidence(q, cfg)
        item = e.quality_request(q, cfg, args.use, {
            "owner": q["owner"], "outcome": q["outcome"], "use": args.use, "approval": presented(q),
            "evidence": [found["id"]] if found else [], "review": args.review,
            "report": report(q, cfg, found)})
        print(f"asked: {item['id']}; an adopter answers it with review_queue.py approve or deny")
        return 0
    try:
        items = e.items(None)
    except run.EngineError as err:  # a file that may hold a denial
        print(run.plain(f"held: {err}"))
        return 1
    held = approval(q, cfg, args.use, items, audit=e.audit_path, keys=args.approvers)
    for why in held:
        print(run.plain(f"held: {why}"))
    if not held:
        print(f"{q['quality']} v{q['version']} is accepted for {args.use!r} ({cfg})")
        if q["identity"] == "verified":
            print(f"note: {tm.signed_answers.LIMIT}")
    return 1 if held else 0


if __name__ == "__main__":
    sys.exit(main())
