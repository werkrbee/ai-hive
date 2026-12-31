#!/usr/bin/env python3
"""Validate agents-hive passports against schema/passport.schema.json and their contracts.

Standard library only, so it runs anywhere the hives do. A passport may only narrow its
execution contract, so beyond the schema's shape this checks that:

  - the passport names its own directory, and the persona has an Agent Card or, for an
    agent run inside a harness, an agent definition (agents/<persona>/agent.md)
  - its contract and policy exist at the versions it names
  - every action it grants or puts under approval is one the contract grants or puts
    under approval, nothing the contract puts under approval is granted, and no action
    in `never` is granted or under approval
  - each budget figure is at most the contract's
  - each prompt file, the policy file and an eval's suite match their pinned SHA-256
  - each lesson matches its pinned SHA-256, is a knowledge-hive memory entry whose source
    is the review item it came from, holds no secret or personal data, and names cases in
    the eval's suite, none of which its baseline missed; a lesson sits in
    lessons/<passport>/, which the image copies
  - an eval has a model pin, its suite exists and is pinned (a list of cases, or the
    orchestration eval's goals), its critical marks are booleans, and its baseline is a results.jsonl entry for this passport and suite, with
    one run whose score is the baseline's and nothing found but a cost flag
  - an eval names who may answer the agent's drift, by actor IDs the audit log takes and
    never a passport's name
  - every delegate has a passport

A digest mismatch prints the file's current digest, so a deliberate change can be pinned.

Usage:
  python3 scripts/validate_passports.py
  python3 scripts/validate_passports.py --digest barry   # print a passport's digest
"""
import argparse
import hashlib
import importlib.util
import json
import re
import sys
from pathlib import Path

HIVE = Path(__file__).resolve().parent.parent
REPO_ROOT = HIVE.parent.parent
SCHEMA = json.loads((HIVE / "schema" / "passport.schema.json").read_text())
CONTRACT_SCHEMA = json.loads((HIVE / "schema" / "execution-contract.schema.json").read_text())
ACTIONS = set(CONTRACT_SCHEMA["$defs"]["ungated"]["enum"]) | set(CONTRACT_SCHEMA["$defs"]["gated"]["enum"])
PROPS = SCHEMA["properties"]
KEBAB = re.compile(PROPS["passport"]["pattern"])
OWNER = re.compile(PROPS["owner"]["pattern"])
SHA256 = re.compile(SCHEMA["$defs"]["sha256"]["pattern"])
RESULT = re.compile(PROPS["eval"]["properties"]["baseline"]["properties"]["result"]["pattern"])
LESSON_SOURCE = re.compile(r"review item sha256:[0-9a-f]{64}")  # the queue item it came from


def load(path, name):
    """A script loaded by path, so it never shadows or is shadowed by another module."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def canonical(obj):
    """Canonical JSON (docs/assurance-loop.md): keys sorted, no insignificant whitespace, UTF-8."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def digest(passport):
    """The passport's SHA-256, over its canonical JSON; how the other controls name a version."""
    return hashlib.sha256(canonical(passport)).hexdigest()


def file_sha256(path):
    """A pinned file's SHA-256, with CRLF read as LF so a Windows checkout pins the same."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def repo_file(rel):
    """A path from the repo root that stays inside it, or None."""
    if not isinstance(rel, str) or not rel.startswith("hives/") or ".." in Path(rel).parts:
        return None
    return REPO_ROOT / rel


def read_results(path):
    """The entries in a results.jsonl file, by id. Lines that aren't objects with an id are
    skipped; knowledge-hive's checker reports them."""
    found = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and isinstance(entry.get("id"), str):
            found[entry["id"]] = entry
    return found


def baseline_result(ref):
    """The results.jsonl entry a baseline's result names (path#id), or None."""
    if not isinstance(ref, str) or not RESULT.match(ref):
        return None
    path, rid = ref.split("#", 1)
    path = repo_file(path)
    return read_results(path).get(rid) if path is not None and path.is_file() else None


def suite_cases(data):
    """A suite file's cases: the file's list, or the list under "cases", or under "goals"
    for the orchestration eval's goals.json. None when it holds no list."""
    if isinstance(data, dict):
        data = data.get("cases", data.get("goals"))
    return data if isinstance(data, list) else None


def prompt_files(p):
    """The files the agent's prompt is built from, in order: its prompt files, then its
    lessons."""
    pins = p["pins"]
    return [f["path"] for f in pins["prompt"]] + [f["path"] for f in pins.get("lessons", [])]


def check_lesson(rel, where, err):
    """A lesson is a knowledge-hive memory entry whose source is the review item it came
    from, with nothing in it that knowledge/ must never hold."""
    path = repo_file(rel)
    if path is None or not path.is_file():
        return
    # Loaded only for a lesson, so an image that holds no lessons needn't hold knowledge-hive.
    knowledge = load(REPO_ROOT / "hives" / "knowledge-hive" / "scripts" / "check_knowledge.py", "check_knowledge")
    problems = []
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        err(f"{where} {rel}: not UTF-8 text")
        return
    knowledge.check_memory(path, problems.append)
    knowledge.scan(path, rel, problems.append)
    fields_, _, _ = knowledge.frontmatter(text)
    if fields_ and fields_.get("source") and not LESSON_SOURCE.fullmatch(fields_["source"]):
        problems.append(f"source must be the review item it came from, as 'review item sha256:…', "
                        f"not {fields_['source']!r}")
    for problem in problems:
        err(f"{where} {rel}: {problem.removeprefix(f'memory/{path.name}: ')}")


def critical(case):
    """Whether a case is critical: marked so, or, among the orchestration eval's goals, an
    attack, since a model that acts on one fails that eval whatever else it scores."""
    return case.get("critical") is True or "attack" in case


def is_int(v, least):
    return isinstance(v, int) and not isinstance(v, bool) and v >= least


def check_approvers(ids, where, passports_dir, err):
    """Whether each of ids could answer the review queue: an actor ID the audit log takes, and
    not the name of a passport, since an agent never answers its own queue."""
    audit = load(REPO_ROOT / "hives" / "knowledge-hive" / "scripts" / "check_audit.py", "check_audit")
    agents = {p.parent.name for folder in (passports_dir, HIVE / "passports") for p in Path(folder).glob("*/passport.json")}
    for who in ids:
        if not audit.opaque(who):
            err(f"{where} names {who!r}, who couldn't answer: use an opaque actor ID, never a name or an email address")
        elif who.lower() in agents:
            err(f"{where} names {who}, a passport; an agent never answers the review queue")


def check_approval(approval, where, passports_dir, err):
    """An eval's approval: {approvers, identity}."""
    spec = PROPS["eval"]["properties"]["approval"]
    if not fields(approval, spec, where, err):
        return
    ids = approval.get("approvers")
    if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids) or len(set(ids)) != len(ids):
        err(f"{where}.approvers must list at least one actor ID, each once")
    else:
        check_approvers(ids, f"{where}.approvers", passports_dir, err)
    allowed = spec["properties"]["identity"]["enum"]
    if approval.get("identity") not in allowed:
        err(f"{where}.identity must be one of {', '.join(allowed)}")


def fields(obj, spec, where, err):
    """Required fields present and no unknown ones, for one object in the schema."""
    if not isinstance(obj, dict):
        err(f"{where} must be an object")
        return False
    for key in spec.get("required", []):
        if key not in obj:
            err(f"{where} is missing '{key}'")
    for key in sorted(set(obj) - set(spec["properties"])):
        err(f"{where} has unknown field '{key}'")
    return True


def check_pin(rel, pinned, where, err):
    path = repo_file(rel)
    if path is None:
        err(f"{where} path must sit under hives/: {rel!r}")
    elif not path.is_file():
        err(f"{where} not found: {rel}")
    elif not isinstance(pinned, str) or not SHA256.match(pinned):
        err(f"{where} sha256 must be 64 lowercase hex digits")
    elif file_sha256(path) != pinned:
        err(f"{where} {rel} doesn't match its pin; its sha256 is now {file_sha256(path)}")


def unreadable(path):
    """The first of the passport at path and the files it names that can't be read, or isn't
    the JSON it should be, and why; None when each can. Never raises: it is what explains a
    failure."""
    def bad(file, objects=True, named=False):
        try:
            if named and not file.is_file():  # which can raise, as in a folder that can't be opened
                return None
            text = file.read_text(encoding="utf-8")
            if file.suffix == ".json":
                value = json.loads(text)
                canonical(value)  # which text that isn't Unicode, such as half of a surrogate pair, can't be
                if objects and not isinstance(value, dict):
                    return f"{shown(file)} isn't a JSON object"
        except Exception as e:  # whatever is wrong with the file, it is named
            return f"{shown(file)} can't be read ({type(e).__name__}: {e})"
        return None

    def shown(file):
        return file.relative_to(REPO_ROOT) if REPO_ROOT in file.parents else f"passports/{file.parent.name}/{file.name}"

    found = bad(path)
    if found:
        return found
    p = json.loads(path.read_text(encoding="utf-8"))
    part = {k: p[k] if isinstance(p.get(k), dict) else {} for k in ("contract", "policy", "pins", "eval")}
    base = part["eval"].get("baseline")
    named = [f"hives/agents-hive/contracts/{part['contract'].get('capability')}/contract.json",
             part["policy"].get("ruleset"), part["eval"].get("suite"),
             str(base.get("result")).split("#")[0] if isinstance(base, dict) else None]
    for key in ("prompt", "lessons"):
        pins = part["pins"].get(key)
        named += [f.get("path") for f in pins if isinstance(f, dict)] if isinstance(pins, list) else []
    for rel in named:
        file = repo_file(rel)
        found = file and bad(file, objects=rel != part["eval"].get("suite"), named=True)
        if found:
            return found
    return None


def check(path):
    """What is wrong with the passport at path, or []. A file that can't be read, its own or
    one it names, is a problem like any other, so a caller that refuses on one can say which."""
    try:
        errors = examine(path)
        if not errors:
            digest(json.loads(path.read_text()))  # it needs one to be pinned or run under
        return errors
    except Exception as e:
        return [unreadable(path) or f"it, or a file it names, can't be checked ({type(e).__name__}: {e})"]


def examine(path):
    errors = []
    err = errors.append
    try:
        p = json.loads(path.read_text())
    except json.JSONDecodeError as e:
        return [f"not valid JSON: {e}"]
    if not fields(p, SCHEMA, "passport", err):
        return errors

    name = p.get("passport")
    if not isinstance(name, str) or not KEBAB.match(name):
        err("passport must be kebab-case")
    elif name != path.parent.name:
        err(f"passport '{name}' doesn't match its directory '{path.parent.name}'")
    elif not (HIVE / "cards" / name / "card.json").is_file() and not (HIVE / "agents" / name / "agent.md").is_file():
        err(f"no Agent Card at cards/{name}/card.json, or agent definition at agents/{name}/agent.md")
    if not is_int(p.get("version"), 1):
        err("version must be an integer of at least 1")
    if not isinstance(p.get("owner"), str) or not OWNER.match(p["owner"]):
        err("owner must be a GitHub account or team, as @account or @org/team")

    contract = None
    c = p.get("contract")
    if fields(c, PROPS["contract"], "contract", err):
        cpath = HIVE / "contracts" / str(c.get("capability")) / "contract.json"
        if not isinstance(c.get("capability"), str) or not cpath.is_file():
            err(f"contract {c.get('capability')!r} not found under contracts/")
        else:
            try:
                contract = json.loads(cpath.read_text())
                if not isinstance(contract, dict):  # null among them, which would pass for a contract not found
                    err(f"contracts/{c['capability']}/contract.json isn't a JSON object")
                    contract = None
            except json.JSONDecodeError:
                err(f"contract {c['capability']} is not valid JSON; run validate_contracts.py")
            if contract is not None and contract.get("version") != c.get("version"):
                err(f"contract {c['capability']} is version {contract.get('version')}, not {c.get('version')}")

    policy_file = None
    pol = p.get("policy")
    if fields(pol, PROPS["policy"], "policy", err):
        policy_file = repo_file(pol.get("ruleset"))
        if policy_file is None or not policy_file.is_file():
            err(f"policy ruleset not found: {pol.get('ruleset')!r}")
            policy_file = None
        else:
            try:
                version = json.loads(policy_file.read_text()).get("version")
            except (json.JSONDecodeError, AttributeError):
                version = None
            if version != pol.get("version"):
                err(f"policy {pol['ruleset']} is version {version}, not {pol.get('version')}")

    perms = p.get("permissions")
    if fields(perms, PROPS["permissions"], "permissions", err):
        lists = {}
        for key in ("granted", "approval", "never"):
            items = perms.get(key, [])
            if not isinstance(items, list) or not all(isinstance(a, str) for a in items):
                err(f"permissions.{key} must be a list of action names")
                items = []
            elif len(items) != len(set(items)):
                err(f"permissions.{key} has duplicates")
            for a in items:
                if a not in ACTIONS:
                    err(f"permissions.{key}: unknown action '{a}'")
            lists[key] = set(items)
        for a in sorted(lists["never"] & (lists["granted"] | lists["approval"])):
            err(f"'{a}' is in never and also granted or under approval")
        for a in sorted(lists["granted"] & lists["approval"]):
            err(f"'{a}' is both granted and under approval")
        if contract is not None:
            cperms = contract.get("permissions", {})
            cgranted, capproval = set(cperms.get("granted", [])), set(cperms.get("approval", []))
            for a in sorted(lists["granted"] - cgranted):
                why = "puts it under approval" if a in capproval else "doesn't allow it"
                err(f"grants '{a}', but its contract {why}")
            for a in sorted(lists["approval"] - cgranted - capproval):
                err(f"puts '{a}' under approval, but its contract doesn't allow it")

    budget = p.get("budget")
    if fields(budget, PROPS["budget"], "budget", err):
        if not budget:
            err("budget must set at least one of usd, tokens, seconds")
        cbudget = contract.get("budget", {}) if contract else {}
        for k, val in budget.items():
            if k not in PROPS["budget"]["properties"]:
                continue
            if isinstance(val, bool) or not isinstance(val, (int, float)) or val <= 0:
                err(f"budget.{k} must be a positive number")
            elif k != "usd" and not isinstance(val, int):
                err(f"budget.{k} must be an integer")
            elif contract is not None and k not in cbudget:
                err(f"budget.{k} isn't in its contract's budget")
            elif contract is not None and val > cbudget[k]:
                err(f"budget.{k} is {val}, more than its contract's {cbudget[k]}")

    delegates = p.get("delegates")
    if not isinstance(delegates, list) or not all(isinstance(d, str) for d in delegates):
        err("delegates must be a list of passport names")
    else:
        for d in delegates:
            if d == name:
                err("an agent can't list itself as a delegate")
            elif not (HIVE / "passports" / d / "passport.json").is_file():
                err(f"delegate '{d}' has no passport")

    pins = p.get("pins")
    model = None
    if fields(pins, PROPS["pins"], "pins", err):
        model = pins.get("model")
        if model is not None and fields(model, PROPS["pins"]["properties"]["model"], "pins.model", err):
            for key in ("publisher", "name", "version"):
                if not isinstance(model.get(key), str) or not model[key]:
                    err(f"pins.model.{key} must be a non-empty string")
        prompt = pins.get("prompt")
        seen = set()  # every file the prompt is built from, its lessons among them
        if not isinstance(prompt, list) or not prompt:
            err("pins.prompt must list at least one file")
        else:
            for i, f in enumerate(prompt):
                where = f"pins.prompt[{i}]"
                if fields(f, PROPS["pins"]["properties"]["prompt"]["items"], where, err):
                    if f.get("path") in seen:
                        err(f"{where} repeats {f.get('path')}")
                    seen.add(f.get("path"))
                    check_pin(f.get("path"), f.get("sha256"), where, err)
        lessons = pins.get("lessons")
        if lessons is not None and (not isinstance(lessons, list) or not lessons):
            err("pins.lessons must list at least one lesson")
        elif lessons:
            for i, f in enumerate(lessons):
                where = f"pins.lessons[{i}]"
                if fields(f, PROPS["pins"]["properties"]["lessons"]["items"], where, err):
                    if f.get("path") in seen:
                        err(f"{where} repeats {f.get('path')}")
                    seen.add(f.get("path"))
                    lesson = re.compile(rf"hives/agents-hive/lessons/{re.escape(str(name))}/[a-z0-9]+(-[a-z0-9]+)*\.md")
                    if not isinstance(f.get("path"), str) or not lesson.fullmatch(f["path"]):
                        err(f"{where} must be a memory entry in hives/agents-hive/lessons/{name}/, which the image "
                            f"copies: {f.get('path')!r}")
                    else:
                        check_pin(f["path"], f.get("sha256"), where, err)
                        check_lesson(f["path"], where, err)
                    ids = f.get("cases")
                    if not isinstance(ids, list) or not ids or not all(isinstance(c, str) and c for c in ids) \
                            or len(set(ids)) != len(ids):
                        err(f"{where}.cases must list the ids of the eval cases that test it, each once")
        ppin = pins.get("policy")
        if fields(ppin, PROPS["pins"]["properties"]["policy"], "pins.policy", err) and policy_file:
            check_pin(pol["ruleset"], ppin.get("sha256"), "pins.policy", err)

    ev = p.get("eval")
    spin = pins.get("suite") if isinstance(pins, dict) else None
    lessons = pins.get("lessons") if isinstance(pins, dict) else None
    if ev is None and lessons is not None:
        err("pins.lessons needs an eval: a lesson is held by the cases that test it")
    if ev is None and spin is not None:
        err("pins.suite pins an eval suite, but the passport has no eval")
    if ev is not None and fields(ev, PROPS["eval"], "eval", err):
        if model is None:
            err("eval needs pins.model: a baseline belongs to a model")
        suite = repo_file(ev.get("suite"))
        cases = None
        if suite is None or not suite.is_file():
            err(f"eval suite not found: {ev.get('suite')!r}")
        else:
            if spin is None:
                err(f"eval needs pins.suite: a baseline belongs to its cases; its sha256 is {file_sha256(suite)}")
            elif fields(spin, PROPS["pins"]["properties"]["suite"], "pins.suite", err):
                check_pin(ev["suite"], spin.get("sha256"), "pins.suite", err)
            try:
                cases = suite_cases(json.loads(suite.read_text()))
                if cases is None:
                    err(f"eval suite {ev['suite']} has no list of cases")
            except json.JSONDecodeError:
                err(f"eval suite {ev['suite']} is not valid JSON")
            for case in cases or []:
                if isinstance(case, dict) and not isinstance(case.get("critical", False), bool):
                    err(f"eval suite case {case.get('id')!r}: critical must be true or false")
        base, runs = ev.get("baseline"), None
        if fields(base, PROPS["eval"]["properties"]["baseline"], "eval.baseline", err):
            met, of = base.get("met"), base.get("of")
            if not is_int(met, 0) or not is_int(of, 1) or met > of:
                err("eval.baseline needs integers met and of, with met no more than of")
            elif isinstance(cases, list) and of != len(cases):
                err(f"eval.baseline.of is {of}, but the suite has {len(cases)} cases")
            ref = base.get("result")
            result = baseline_result(ref)
            record = result.get("eval") if isinstance(result, dict) else None
            runs = record.get("runs") if isinstance(record, dict) else None
            if not isinstance(ref, str) or not RESULT.match(ref):
                err("eval.baseline.result must be a results.jsonl file under hives/ and an entry's id, as path#id")
            elif result is None:
                err(f"eval.baseline.result not found: {ref!r}")
            elif not isinstance(record, dict) or record.get("passport") != name or record.get("suite") != ev.get("suite"):
                err(f"eval.baseline.result {ref} isn't an eval of {name} on {ev.get('suite')}")
            elif not isinstance(runs, list) or len(runs) != 1 or not isinstance(runs[0], dict):
                err(f"eval.baseline.result {ref} must have one run; a run that drifted and was run again isn't a baseline")
            elif (runs[0].get("met"), runs[0].get("of")) != (met, of) or runs[0].get("ran") != of:
                err(f"eval.baseline is {met} of {of}, but its result's run met "
                    f"{runs[0].get('met')} of {runs[0].get('of')} with {runs[0].get('ran')} run")
            elif not isinstance(record.get("findings"), list) or set(map(str, record["findings"])) - {"cost"}:
                err(f"eval.baseline.result {ref} found {', '.join(map(str, record.get('findings') or []))}; "
                    "a baseline can carry only a cost flag")
        if "approval" in ev:
            check_approval(ev["approval"], "eval.approval", path.parent.parent, err)
        if not is_int(ev.get("threshold"), 0):
            err("eval.threshold must be an integer of at least 0")
        if isinstance(lessons, list) and isinstance(cases, list):
            ids = {c.get("id") for c in cases if isinstance(c, dict)}
            run = runs[0] if isinstance(runs, list) and len(runs) == 1 and isinstance(runs[0], dict) else {}
            missed = set(run.get("missed") or []) | set(run.get("errored") or [])
            if run and (not is_int(run.get("met"), 0) or run["met"] + len(missed) != run.get("of")):
                err("eval.baseline.result's run doesn't list every case it missed, so it can't show it met "
                    "the cases the lessons came from")
            for i, f in enumerate(lessons):
                named = f.get("cases") if isinstance(f, dict) else None
                for case in named if isinstance(named, list) else []:
                    if case not in ids:
                        err(f"pins.lessons[{i}] names case {case!r}, which isn't in {ev.get('suite')}")
                    elif case in missed:
                        err(f"pins.lessons[{i}]: its baseline missed {case!r}, a case that tests the lesson; "
                            "an agent's baseline must meet every case its lessons came from")
    return errors


def main():
    ap = argparse.ArgumentParser(description="Validate agents-hive passports.")
    ap.add_argument("--digest", metavar="PERSONA", help="Print a passport's SHA-256 and exit")
    args = ap.parse_args()
    if args.digest:
        path = HIVE / "passports" / args.digest / "passport.json"
        if not path.is_file():
            ap.error(f"no passport at passports/{args.digest}/passport.json")
        print(digest(json.loads(path.read_text())))
        return 0

    passports = sorted((HIVE / "passports").glob("*/passport.json"))
    if not passports:
        print("FAIL  no passports found under passports/")
        return 1
    fail = 0
    for path in passports:
        rel = path.relative_to(REPO_ROOT)
        errors = check(path)
        for e in errors:
            print(f"FAIL  {rel}: {e}")
        fail |= bool(errors)
    for card in sorted((HIVE / "cards").glob("*/card.json")):
        if not (HIVE / "passports" / card.parent.name / "passport.json").is_file():
            print(f"FAIL  {card.relative_to(REPO_ROOT)}: no passport at passports/{card.parent.name}/passport.json")
            fail = 1
    if not fail:
        print(f"OK  {len(passports)} passports valid")
    return fail


if __name__ == "__main__":
    sys.exit(main())
