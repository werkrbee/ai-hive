#!/usr/bin/env python3
"""Run a workflows-hive workflow with durable checkpoints (the P0 reference engine).

Implements the contract in DESIGN.md: a run record is written before the run is
acknowledged and atomically after every step, so a run that dies part way resumes
from its next step instead of starting over. Each step gets a stable idempotency key,
and the run reports its result and its total cost. A step marked "approval": true
pauses the run in input_required until a human approves or denies it. A step's
"budget" caps what it may spend: the engine stops a step that runs past its seconds and
fails the run when a step reports more usd or tokens than its cap. A step's "actions" are
decided by an approval policy (rules-hive's Charter, or --policy): a prohibited action
fails the run, a gated one pauses it for approval, and one no mandate allows is denied.
A run can run under an agent's passport (--passport), whose never actions are prohibited and
whose budget caps what the whole run spends.

Every decision goes into a hash-chained audit log (knowledge-hive's audit.jsonl format,
--audit) before the run record that follows it, and the record keeps the seq and hash of
its run's last entry. A human's answer or cancel is recorded under an opaque actor ID
(--by, or WORKFLOWS_HIVE_ACTOR), never an operating-system login.

Every pause is also an item in the review queue (review_queue.py), named by an approval ID
that digests exactly what the human is asked to approve. An answer must come from an
interactive terminal and from outside any engine run, and a pause unanswered for seven days
expires, which fails its run. In an open run, an answer to an approval can carry direction,
which the run's loop gives its model with the call's result; a denial with direction
declines the call and the run carries on. A planned run takes no model turn, so it refuses
direction.

A person can roll a completed or failed run back to an earlier step (rollback). Each later
step with an effect outside the system is compensated first, newest first, by the
compensate step its plan declares, and each later step that ran is marked rolledBack,
never deleted. The rollback's reason stays in the run record, and the audit log records
who did it and the record's digest.

The engine is also a library (Engine, below). There a run can be open: it starts with no
steps, grows a step at a time, and keeps model turns in its record beside the steps, so
an agent loop resumed after a crash repeats neither a completed step nor a completed turn.
An open run under a passport can delegate to another agent (delegate), whose own open run
is held to the stricter of the two passports and to a budget carved out of this one's.
Cancelling a run stops the whole job: it and every delegate down its tree (tree shows it).
A run can lead an agent team's job (--team, agents-hive's teams/), which starts only once a
person has approved the team's use for that tenant on its exact configuration. Every
delegation in the job then follows the team's links, handoffs, depth and fan-out, and an
action the team forbids alongside one the job has taken is refused.

Usage:
  python3 scripts/run.py start word-count --input path=README.md
  python3 scripts/run.py start word-count --input path=README.md --crash-after read
  python3 scripts/run.py resume <run-id>
  python3 scripts/run.py status <run-id>
  python3 scripts/run.py start word-count --input path=README.md --passport barry
  python3 scripts/run.py start word-count --input path=README.md --team review-team --use TEXT --tenant ID
  python3 scripts/run.py approve <run-id> [--id APPROVAL-ID] [--by ACTOR-ID]
  python3 scripts/run.py deny <run-id> --reason TEXT [--id APPROVAL-ID] [--by ACTOR-ID]
  python3 scripts/run.py cancel <run-id> [--by ACTOR-ID]
  python3 scripts/run.py tree <run-id> [--json]
  python3 scripts/run.py rollback <run-id> --to STEP --reason TEXT [--by ACTOR-ID]

Exit status: 0 when the run completed, 2 when it is waiting for approval, 1 otherwise. A
rollback exits 0 once it is done, with the run waiting at the step after STEP for resume.
tree exits 0 when nothing in the tree is still active, waiting or stopping, else 1.

Run records live in --state-dir (default: ~/.local/state/workflows-hive/runs). Plans are
read from --workflows-dir (default: workflows/), and a worker's execution contract, if it
has one, from --contracts-dir (default: agents-hive's contracts/). start --policy picks the
approval policy, and the run keeps it. The audit log defaults to audit.jsonl beside the
state directory, and the review queue to queue/ beside it.
"""
import argparse
import contextlib
import copy
import importlib.util
import json
import math
import multiprocessing
import os
import re
import stat
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from multiprocessing.reduction import ForkingPickler
from pathlib import Path
from typing import NamedTuple, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS_DIR = REPO_ROOT / "workflows"
CONTRACTS_DIR = REPO_ROOT.parent / "agents-hive" / "contracts"
PASSPORTS_DIR = REPO_ROOT.parent / "agents-hive" / "passports"
TEAMS_DIR = REPO_ROOT.parent / "agents-hive" / "teams"
BUDGET_KEYS = {"usd": (int, float), "tokens": int, "seconds": int}
CHARTER_POLICY = "hives/rules-hive/rules/queen-charter/policy.json"
REQUEST_KEYS = {"action": str, "scope": dict, "trigger": str, "facts": dict}
DEFAULT_STATE_DIR = Path("~/.local/state/workflows-hive/runs")
TERMINAL = ("completed", "failed", "cancelled")
EXPIRY = timedelta(days=7)  # how long an approval or escalation waits for a human
DIRECTION_MAX = 4000  # characters of direction an answer may carry
RUN_ENV = "WORKFLOWS_HIVE_RUN"  # set in a step's or turn's environment while it runs
FINDINGS = ("drift", "unconfirmed-miss", "cost", "not-run")  # what a trust evaluation sends the queue
REF = re.compile(r"\$\{([^}]+)\}")
RUN_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
STOP_POLL = 0.5  # seconds between looks for a stop while a capped worker's process runs
# The limits a team (agents-hive's teams/) may require that this engine enforces, each with a
# test that it does: delegation depth and fan-out in a team's job, its spend (usd, tokens)
# and work (seconds) carved down the job's tree, and a stop that reaches every run in it. A
# limit a team requires that isn't here holds its approval.
ENFORCED_LIMITS = frozenset({"depth", "fanout", "usd", "tokens", "seconds", "stop"})


def load_script(hive, name):
    """Another hive's script, loaded by path so it never shadows or is shadowed by another
    module."""
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT.parent / hive / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check_policy = load_script("rules-hive", "check_policy")              # check, resolve, decide
check_audit = load_script("knowledge-hive", "check_audit")            # the audit log's format
validate_passports = load_script("agents-hive", "validate_passports")  # check, digest
signed_answers = load_script("workflows-hive", "signed_answers")      # proof of who answered
signals = load_script("observability-hive", "signals")                # spans, off unless configured
_team = []


def team_module():
    """agents-hive's team.py (load_team, config, approval), loaded on first use: it loads
    this engine for its checks, so neither loads the other on import."""
    if not _team:
        _team.append(load_script("agents-hive", "team"))
    return _team[0]
SOURCE_VERSION = os.environ.get("HIVE_SOURCE_VERSION", "local")       # the commit a deployment runs
SPAN_KINDS = {"run.completed", "run.failed", "run.cancelled", "run.expired", "step.ran", "step.failed",
              "budget.refused", "turn.completed", "turn.failed"}            # the audit entries that end a span
CRASH_EXIT = 75
WAITING_EXIT = 2

# The demo workers don't call a model, so they meter an estimated token count
# (about four characters per token) at a simulated price, to exercise cost reporting.
SIMULATED_USD_PER_1K_TOKENS = 0.002


def metered(text):
    tokens = math.ceil(len(text) / 4)
    return {"usd": round(tokens * SIMULATED_USD_PER_1K_TOKENS / 1000, 6), "tokens": tokens}


# Workers for the demo workflows. They are local functions from (input, idempotency key,
# cap) to (output, cost), with no execution contract in agents-hive yet. The cap is the
# step's budget; a worker that calls a model would stop itself within it. None has an
# external effect, so none needs the key.
def read_text(inp, _key, _cap):
    text = Path(inp["path"]).expanduser().read_text()
    return text, metered(text)


def count_words(inp, _key, _cap):
    text = inp["text"]
    return {"words": len(text.split()), "lines": len(text.splitlines())}, metered(text)


def wait(inp, _key, _cap):
    """Sleep for inp["seconds"], free of cost: stands in for a slow step."""
    time.sleep(float(inp["seconds"]))
    return {"waited": inp["seconds"]}, {"usd": 0.0, "tokens": 0}


WORKERS = {"read-text": read_text, "count-words": count_words, "wait": wait}


READS = ("fs.read",)  # actions with no effect outside the system
DELEGATE = "delegate"  # the worker of a delegation step, which only Engine.delegate adds


def has_effect(step):
    """Whether a step takes an action with an effect outside the system: any but a read. A
    step that lists no actions takes none the engine knows of."""
    return any(req["action"] not in READS for req in step.get("actions", []))


def compensation_id(sid, attempt):
    """The id of the step that compensates attempt of step sid."""
    return f"compensate-{sid}-{attempt}"


class EngineError(Exception):
    """A plan, policy, input or command the engine refuses. The CLI prints it and exits 1."""


class PassportChanged(EngineError):
    """A run's next step or turn, refused since its passport has changed (passport_of)."""


class ItemUnreadable(EngineError, ValueError):
    """A queue file that can't be read as an item. What decides on the queue stops at it, with
    its name, since it may hold a denial (items)."""


class ExpiryUnreadable(EngineError):
    """A paused run whose expiry time can't be read (expire_if_due). Showing the queue lists
    its item as unreadable and goes on; any other refusal, such as an audit log that can't be
    written, stops it (#560)."""


# What a queue item holds: its fields, and what its source and presentation name, by kind.
ITEM_FIELDS = ("id", "kind", "status", "createdAt", "source", "present")
ITEM_SOURCE = {"approval": ("runId", "step"), "escalation": ("runId", "ask"),
               "drift": ("passport", "version"),  # a drift item from before findings (#136) has none: it was drift
               "team": ("team", "version", "config", "use", "tenant"),
               "quality": ("quality", "version", "config", "use"),
               "package": ("package", "version", "config", "use", "scope", "audience")}
ITEM_PRESENT = {"escalation": ("question",)}
# The audit log's entries that ask a person about an item no run waits on.
REQUESTED = ("drift", "eval.flagged", "team.requested", "quality.requested", "package.requested")
# Every field new_item writes: any other was added since.
ITEM_WRITTEN = {*ITEM_FIELDS, "agent", "expiresAt", "answer"}
# A result's id as advice may quote it in a command: nothing a shell would act on, or read as
# an option. An item from before results were named goes by its own ID.
RESULT_NAME = re.compile(r"sha256:[0-9a-f]{64}|[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


def plain(text):
    """text with every character that doesn't print shown as its escape, so that nothing in a
    queue file, its name included, can move the cursor, hide what follows it or reorder it at
    the terminal."""
    return "".join(c if c.isprintable() else ascii(c)[1:-1] for c in text)


def malformed(item):
    """What's wrong with a queue item, as a short phrase, or None when it's well formed: an
    object with its fields, a kind the queue knows, and the source and presentation that
    kind needs. A malformed item is shown, marked, but never answered."""
    if not isinstance(item, dict):
        return "it isn't a JSON object"
    missing = [k for k in ITEM_FIELDS if k not in item]
    if missing:
        return f"it has no {', '.join(missing)}"
    if not all(isinstance(item[k], str) for k in ("id", "kind", "status", "createdAt")):
        return "its id, kind, status and createdAt aren't all text"
    if item["kind"] not in ITEM_SOURCE:
        return f"its kind {item['kind']!r} isn't one the queue knows"
    if not isinstance(item["source"], dict):
        return "its source isn't an object"
    missing = [k for k in ITEM_SOURCE[item["kind"]] if k not in item["source"]]
    if missing:
        return f"its source has no {', '.join(missing)}"
    if "runId" in ITEM_SOURCE[item["kind"]] and not (
            isinstance(item["source"]["runId"], str) and RUN_ID.fullmatch(item["source"]["runId"])):
        return "its source names no run"
    if not isinstance(item["present"], dict):
        return "it presents nothing to judge"
    missing = [k for k in ITEM_PRESENT.get(item["kind"], ()) if k not in item["present"]]
    if missing:
        return f"it presents no {', '.join(missing)}"
    if item["kind"] == "drift" and "agent" not in item:
        return "it names no agent"
    return None


# What to do about a queue file the queue can't answer or read, when it can't tell more.
CAUTION = "fix it; removing it may drop a hold or a denial, with no answer on record"
RESTORE = ("restore it from a copy, written back unchanged (plugins-hive's README, \"When the queue no longer "
           "matches the log\"); editing or removing it holds every use of its configuration, and asking again "
           "doesn't clear that")
RESTORE_DRIFT = ("restore it from a copy, written back unchanged; asking about it again may not clear it, since what it "
                 "holds as an answer may be a denial")
# The statuses the engine settles an item with: a cancelled run's item is answered "cancelled".
SETTLED = ("answered", "expired")


def advice(item):
    """What a person can do about the malformed queue item item, by kind.

    An approval or an escalation is held by its run, the source of truth: an open one is
    answered or ended there, and a settled one already has its outcome on its run. A status
    it can't read could be either, so it gets the open item's advice, which the run checks.
    A team, quality or package item is named in the audit log, so the use stays held until
    the item comes back byte for byte: only a restore from a copy clears it, unless its ID
    still matches its contents, when its status can be set back in place (but an answer
    changed with it still needs the copy, since the log's answer decides).
    A drift item that holds promotion, or a not-run item that counts toward a streak, is
    asked about again, since what holds is the result's finding, not the item. An open
    unconfirmed-miss or cost flag holds nothing, so it can be dropped. One whose answer isn't
    an object holds every agent's promotion until it is restored. Anything it can't tell gets
    the caution, and so does an item whose run or result isn't named as one is: the advice is
    a command to run, and anyone who can write the queue folder chooses those names."""
    item = item if isinstance(item, dict) else {}
    kind, status, item_id = item.get("kind"), item.get("status"), item.get("id")
    source = item.get("source") if isinstance(item.get("source"), dict) else {}
    run_id = source.get("runId")
    run_id = run_id if isinstance(run_id, str) and RUN_ID.fullmatch(run_id) else None
    result = source.get("result")
    result = result if isinstance(result, str) and RESULT_NAME.fullmatch(result) else None
    if kind in ("approval", "escalation") and run_id and status in SETTLED:
        return (f"its run already holds its outcome (run.py status {run_id}), so its file can be fixed or left "
                "as it is")
    if kind == "approval" and run_id and isinstance(item_id, str) and check_audit.DIGEST.fullmatch(item_id):
        return (f"answer it through its run, which holds what it waits on: see it with run.py status {run_id}, "
                f"then run.py approve {run_id} --id {item_id} or run.py deny {run_id} --id {item_id} "
                "--reason TEXT, giving run.py the same --state-dir and --audit as the queue, before the "
                f"command; or cancel the run (run.py cancel {run_id}) or let it expire")
    if kind == "escalation" and run_id:
        return (f"fix its file and answer it here, or cancel its run (run.py cancel {run_id}) or let it expire; "
                f"its run holds the question (run.py status {run_id}), so removing the file drops nothing")
    if kind in ("team", "quality", "package") and check_audit.intact(item):
        return ("its ID still matches its contents, so its status can be set back in place, to \"answered\" if "
                "it carries an answer, or \"open\" if not; if its answer was changed too, restore it from a "
                "copy, since a use is decided by the audit log's answer, not the queue's; removing the file "
                "holds every use of its configuration")
    if kind in ("team", "quality", "package"):
        return RESTORE
    if kind == "drift" and not isinstance(item.get("answer"), (dict, type(None))):
        return RESTORE_DRIFT
    if kind == "drift" and source.get("finding", "drift") in ("drift", "not-run") and result:
        flag = " --finding not-run" if source.get("finding") == "not-run" else ""
        return (f"ask about it again with agents-hive's trust_eval.py ask-again {result}{flag}, which makes "
                "a new item from the recorded result; the finding holds until that is answered, and a denial stands")
    if kind == "drift" and status == "open" and source.get("finding") in ("unconfirmed-miss", "cost"):
        return "fix its file, or remove it to drop the flag, which holds nothing back"
    return CAUTION


def edited_advice(item, entry):
    """What a person can do about an item that waits on no run and was edited (edited), by
    kind. entry is the audit log's for a drift item, or None when it has none: once the item's
    contents no longer give its ID, the log says what it is about."""
    drift = item["kind"] == "drift"
    if item.get("answer") is not None:  # it may be a denial, which holds until the item is as it was
        if drift or not isinstance(item["answer"], dict) or not check_audit.intact(item):
            return RESTORE_DRIFT if drift else RESTORE
        return ("restore it from a copy, written back unchanged, since the answer it was given may be a denial; with no "
                "copy, ask again for a new item")
    if check_audit.intact(item):
        return advice(item) if drift else "ask again for a new item"
    if not drift:  # the log still names this item, so its use is held until its contents give its ID again
        return RESTORE
    if entry is None or "result" not in entry:
        return ("the audit log doesn't say which result it is about, so restore it from a copy, written back unchanged; "
                "with no copy, move it out of the queue, which opens nothing, since what a result records still holds")
    return advice({"kind": "drift", "status": "open", "source": {k: entry.get(k) for k in ("result", "finding")}})


class LogRead(NamedTuple):
    """The audit log as read for showing the queue (Engine.read_log): the entries in its unbroken
    part, the IDs of the items they ask a person about, and what is wrong with the log, or None."""
    entries: list
    asked: frozenset
    trouble: Optional[str]


class Stopped(Exception):
    """A model turn couldn't go ahead because its run failed or was cancelled; .run is the
    run record."""

    def __init__(self, run, message):
        super().__init__(message)
        self.run = run


def stamp(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def now():
    return stamp(datetime.now(timezone.utc))


def parse_time(value):
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def check_budget(step, contracts_dir):
    """Refuse a malformed budget, or one above the per-call budget in the worker's contract."""
    budget = step.get("budget")
    if budget is None:
        return
    sid = step["id"]
    if not isinstance(budget, dict) or not budget:
        raise EngineError(f"step '{sid}': budget must be an object with usd, tokens or seconds")
    for key, value in budget.items():
        kind = BUDGET_KEYS.get(key)
        if kind is None:
            raise EngineError(f"step '{sid}': unknown budget '{key}' (use usd, tokens or seconds)")
        if isinstance(value, bool) or not isinstance(value, kind) or not math.isfinite(value) or value <= 0:
            raise EngineError(f"step '{sid}': budget {key} must be a positive "
                              f"{'number' if key == 'usd' else 'whole number'}")
    path = contracts_dir / step["worker"] / "contract.json"
    if not path.is_file():
        return
    ceiling = json.loads(path.read_text()).get("budget", {})
    over = [f"{k} {v} > {ceiling[k]}" for k, v in budget.items() if k in ceiling and v > ceiling[k]]
    if over:
        raise EngineError(f"step '{sid}': budget is above the '{step['worker']}' contract's per-call "
                          f"budget ({', '.join(over)})")


@contextlib.contextmanager
def reading(what):
    """Read what, a part of a run's configuration: whatever goes wrong is a refusal that says
    so, never a raw error, since a caller handles only the engine's refusals."""
    try:
        yield
    except EngineError:
        raise
    except Exception as e:
        raise EngineError(f"{what} can't be read ({type(e).__name__}: {e})") from None


def load_policy(rel):
    """The approval policy at rel (a path from the repo root), merged with what it extends."""
    with reading(f"policy {rel}"):
        path = (check_policy.REPO_ROOT / rel).resolve()
    if check_policy.REPO_ROOT not in path.parents or not os.path.isfile(path):
        raise EngineError(f"policy not found in the repo: {rel}")
    try:
        problems = check_policy.check(path)
        merged = None if problems else check_policy.resolve(path)
        problems = problems or check_policy.check_merged(merged)
    except check_policy.PolicyError as e:
        problems = [str(e)]
    except Exception as e:  # a file that can't be read as a policy at all
        problems = [f"it, or a policy it extends, can't be read ({type(e).__name__}: {e})"]
    if problems:
        raise EngineError(f"policy {rel} is invalid: {problems[0]}")
    merged["name"] = rel
    merged["vocabulary"] = check_policy.UNGATED | check_policy.GATED | set(merged["actions"])
    return merged


def load_passport(name, passports_dir=PASSPORTS_DIR):
    """The passport named name, checked against its contract and pins, and its digest."""
    if not isinstance(name, str) or not validate_passports.KEBAB.match(name):
        raise EngineError(f"a passport is named in kebab-case, not {name!r}")
    path = Path(passports_dir) / name / "passport.json"
    if not os.path.isfile(path):  # which is False for one it may not look at, on every Python
        raise EngineError(f"no passport for '{name}' at {path}")
    with reading(f"passport {name}"):
        problems = validate_passports.check(path)
        if problems:
            raise EngineError(f"passport {name} is invalid: {problems[0]}")
        passport = json.loads(path.read_text())
        return passport, validate_passports.digest(passport)


def under_passport(policy, passport):
    """The policy with each action in the passport's never as a prohibition, ahead of the
    policy's own, so no mandate or approval can open it."""
    name = passport["passport"]
    never = [{"id": f"passport.{name}.never.{a}", "action": a,
              "reason": f"{name}'s passport puts it under never, so {name} may not take it even with approval"}
             for a in passport["permissions"]["never"]]
    return dict(policy, prohibitions=never + policy["prohibitions"])


def narrow(outer, inner):
    """The grant a delegate runs under: its delegator's grant (outer) intersected with its
    own passport's permissions (inner). Each action takes the stricter of the two
    treatments, in the order never, then approval, then granted, and an action either
    leaves out is in no list, so it is denied."""
    never = set(outer["never"]) | set(inner["never"])
    both = (set(outer["granted"]) | set(outer["approval"])) & (set(inner["granted"]) | set(inner["approval"]))
    both -= never
    approval = both & (set(outer["approval"]) | set(inner["approval"]))
    return {"granted": sorted(both - approval), "approval": sorted(approval), "never": sorted(never)}


def under_grant(policy, grant, name):
    """The policy for a run under a delegated grant: each action the grant puts under never
    or leaves out is prohibited, ahead of the policy's own, and one under approval needs a
    person even where the policy would let it run on its own (see verdict)."""
    allowed = set(grant["granted"]) | set(grant["approval"])
    why = f"the grant {name} was delegated, narrowed from its delegator's,"
    rules = [{"id": f"grant.{name}.never.{a}", "action": a, "reason": f"{why} puts it under never"}
             for a in grant["never"]]
    rules += [{"id": f"grant.{name}.omits.{a}", "action": a, "reason": f"{why} leaves it out"}
              for a in sorted(policy["vocabulary"] - allowed - set(grant["never"]))]
    return dict(policy, prohibitions=rules + policy["prohibitions"], grant=dict(grant, rule=f"grant.{name}.approval"))


TEAM_FACTS = ("team.linked", "team.acyclic", "team.depth.within", "team.fanout.within", "team.handoff.declared")


def under_team(policy, team, at):
    """The policy for a run in a team's job: a delegation along no link, back to an agent
    already on the job, deeper or wider than the team's limits, or passing a kind of item
    the link doesn't carry is prohibited, and so is an action the team forbids alongside
    one the job has already taken. verdict computes each fact; a step can't supply one.
    at is the run's place in the job: its passport, depth and the passports above it."""
    name = team["team"]
    why = f"team {name} v{team['version']}"
    rules = [{"id": f"team.{name}.{rule}", "action": "agent.delegate",
              "unless": [{"type": "action.condition", "field": fact, "equals": True}],
              "reason": f"{why} {reason}"}
             for rule, fact, reason in (
                 ("link", "team.linked", "links no such delegation"),
                 ("cycle", "team.acyclic", "never hands work back to an agent already on the job"),
                 ("depth", "team.depth.within", f"lets the job go {team['limits'].get('depth')} delegations deep"),
                 ("fanout", "team.fanout.within", f"lets a run start {team['limits'].get('fanout')} delegates"),
                 ("handoff", "team.handoff.declared", "passes only the kinds of item the link carries"))]
    for f in team.get("forbids", []):
        rules += [{"id": f"team.{name}.forbids.{f['id']}.{a}", "action": a,
                   "unless": [{"type": "action.condition", "field": f"team.forbids.{f['id']}", "equals": True}],
                   "reason": f"{why} forbids {' with '.join(f['actions'])} in one job: {f['reason']}"}
                  for a in f["actions"]]
    links = {}
    for link in team["links"]:
        links.setdefault(link["from"], {})[link["to"]] = link["handoffs"]
    context = {"links": links, "limits": team["limits"], "forbids": team.get("forbids", []), **at}
    return dict(policy, prohibitions=rules + policy["prohibitions"], team=context)


def team_facts(team, req, step, taken):
    """The facts a team's rules decide req with, computed here: any a step supplies under
    team. is dropped first. taken is what the job has taken so far, which req joins."""
    facts = {k: v for k, v in req.get("facts", {}).items() if not k.startswith("team.")}
    if req["action"] == "agent.delegate":
        me, to, lim = team["passport"], req.get("scope", {}).get("passport"), team["limits"]
        carried = team["links"].get(me, {}).get(to)
        items = (step.get("input") or {}).get("context") if isinstance(step.get("input"), dict) else None
        facts.update({
            "team.linked": carried is not None,
            "team.acyclic": to not in team["chain"] + [me],
            "team.depth.within": "depth" not in lim or team["depth"] + 1 <= lim["depth"],
            "team.fanout.within": "fanout" not in lim or team["fanned"] + 1 <= lim["fanout"],
            "team.handoff.declared": carried is not None and isinstance(items, list) and all(
                isinstance(i, dict) and i.get("kind") in carried for i in items)})
    for f in team["forbids"]:
        if req["action"] in f["actions"]:
            other = next(a for a in f["actions"] if a != req["action"])
            facts[f"team.forbids.{f['id']}"] = other not in taken
    taken.add(req["action"])
    return dict(req, facts=facts)


def check_actions(step, policy):
    """Refuse a step's actions unless each is a request the policy can decide."""
    actions = step.get("actions")
    if actions is None:
        return
    sid = step["id"]
    if not isinstance(actions, list) or not actions:
        raise EngineError(f"step '{sid}': actions must be a non-empty list")
    for req in actions:
        if not isinstance(req, dict) or not isinstance(req.get("action"), str):
            raise EngineError(f"step '{sid}': each action needs an action name")
        for key in sorted(set(req) - set(REQUEST_KEYS)):
            raise EngineError(f"step '{sid}': unknown field '{key}' in action {req['action']}")
        for key, kind in REQUEST_KEYS.items():
            if key in req and not isinstance(req[key], kind) and not REF.fullmatch(str(req[key])):
                raise EngineError(f"step '{sid}': {key} of action {req['action']} must be a {kind.__name__}")
        if req["action"] not in policy["vocabulary"]:
            raise EngineError(f"step '{sid}': action '{req['action']}' isn't in {policy['name']}'s vocabulary")


def check_step(step, workers, contracts_dir, policy, delegation=False):
    """Refuse a step the engine couldn't run: a bad approval flag, an unknown worker, a
    budget or actions that don't check, or a compensate step that doesn't. Only a
    delegation (Engine.delegate) has the delegate worker."""
    if not isinstance(step.get("approval", False), bool):
        raise EngineError(f"step '{step['id']}': approval must be true or false")
    if not isinstance(step.get("literal", False), bool):
        raise EngineError(f"step '{step['id']}': literal must be true or false")
    if (step["worker"] == DELEGATE) != delegation:
        raise EngineError(f"step '{step['id']}': only Engine.delegate adds a step that starts a delegate")
    if step["worker"] not in workers and not delegation:
        raise EngineError(f"step '{step['id']}': unknown worker '{step['worker']}'")
    check_budget(step, contracts_dir)
    check_actions(step, policy)
    comp = step.get("compensate")
    if comp is None:
        return
    if not isinstance(comp, dict) or not isinstance(comp.get("worker"), str) \
            or not isinstance(comp.get("input"), dict):
        raise EngineError(f"step '{step['id']}': compensate must be a step with a worker and an input object")
    for key in sorted(set(comp) - {"worker", "input", "actions", "approval", "budget"}):
        raise EngineError(f"step '{step['id']}': unknown field '{key}' in compensate")
    check_step(dict(comp, id=f"compensate-{step['id']}"), workers, contracts_dir, policy)


def load_plan(name, workflows_dir, workers, contracts_dir, policy):
    path = workflows_dir / name / "workflow.json"
    if not path.is_file():
        raise EngineError(f"workflow not found: {path}")
    plan = json.loads(path.read_text())
    for step in plan["steps"]:
        check_step(step, workers, contracts_dir, policy)
    return plan


def new_step_state(run_id, sid):
    return {"status": "not_started", "attempt": 1, "idempotencyKey": f"{run_id}:{sid}",
            "output": None, "cost": {"usd": 0.0, "tokens": 0}, "startedAt": None, "endedAt": None}


def cut_off(state):
    """Record that the process running a step or turn died part way: what that attempt spent
    and did is unknown, whatever becomes of the next one."""
    state.update(status="interrupted", cost=None, effect="unknown")


def keep_cut_off(state):
    """Move an attempt that was cut off to the step's or turn's history before the call is made
    again under the same key, so the new attempt's outcome settles only itself. An approval
    stays with the step."""
    kept = {k: state[k] for k in ("status", "attempt", "idempotencyKey", "cost", "effect", "startedAt", "endedAt",
                                  "seconds") if k in state}
    state.setdefault("history", []).append(kept)
    state.pop("effect", None)
    state.pop("seconds", None)
    state.update(cost={"usd": 0.0, "tokens": 0}, endedAt=None)


def may_have_started(state):
    """Whether a step's worker may have started since the step was last rolled back: in this
    attempt, or in one cut off before it."""
    return bool(state["startedAt"]) or any(old.get("effect") == "unknown" and old.get("attempt") == state["attempt"]
                                           for old in state.get("history", []))


def lookup(ref, run):
    parts = ref.strip().split(".")
    if parts[0] == "inputs":
        value = run["inputs"]
        rest = parts[1:]
    elif parts[0] == "steps" and len(parts) >= 3 and parts[2] == "output":
        value = run["steps"][parts[1]]["output"]
        rest = parts[3:]
    else:
        raise ValueError(f"bad reference: ${{{ref}}}")
    for key in rest:
        value = value[key]
    return value


def resolve(value, run):
    """Substitute ${...} references. A string that is one whole reference keeps its type."""
    if isinstance(value, dict):
        return {k: resolve(v, run) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve(v, run) for v in value]
    if isinstance(value, str):
        whole = REF.fullmatch(value)
        if whole:
            return lookup(whole.group(1), run)
        return REF.sub(lambda m: str(lookup(m.group(1), run)), value)
    return value


def add_cost(total, cost):
    total["usd"] = round(total["usd"] + cost.get("usd", 0), 6)
    total["tokens"] += cost.get("tokens", 0)


def usable_cost(cost):
    """Whether a budget can count cost's usd and tokens: each a finite number that isn't
    negative, tokens a whole one, also when written as 1200.0. One left out counts as 0."""
    return isinstance(cost, dict) and usable(cost.get("usd", 0)) and usable(cost.get("tokens", 0)) \
        and cost.get("tokens", 0) == int(cost.get("tokens", 0))


def usable(figure):
    """Whether figure is a finite number that isn't negative."""
    return isinstance(figure, (int, float)) and not isinstance(figure, bool) and 0 <= figure <= sys.float_info.max


def whole_tokens(cost):
    """A usable cost with its tokens, if it has any, as an int."""
    return dict(cost, tokens=int(cost["tokens"])) if "tokens" in cost else cost


class UnusableCost(Exception):
    """A call returned, but with a cost no budget can count (usable_cost), such as one that isn't
    a number. What it spent is unknown, so its step or turn fails rather than count it as free."""


def counted(result):
    """A call's (output, cost), refused if the cost isn't usable."""
    output, cost = result
    if not usable_cost(cost):
        raise UnusableCost(f"it returned the cost {cost!r}; its usd must be a number and its tokens a whole "
                           "number, neither below 0")
    return output, whole_tokens(cost)


class OverBudget(Exception):
    pass


class NotInvoked(Exception):
    """Raised by a worker or a model call that refused before it did or spent anything, so its
    step or turn fails with nothing to find out. It speaks for the whole call: one that paid
    for anything first must not let it out."""


class NoTimeLeft(OverBudget, NotInvoked):
    """A step whose time was already gone, so its worker never started."""


def charge_of(e):
    """What a call that raised e spent: nothing when it never ran (NotInvoked), what it says
    it measured when e carries that as its cost ({"usd", "tokens"}), and otherwise None,
    unknown: it may have started, and nothing settled says what it used."""
    if isinstance(e, NotInvoked):
        return {"usd": 0.0, "tokens": 0}
    cost = getattr(e, "cost", None)
    return whole_tokens(cost) if usable_cost(cost) and set(cost) == {"usd", "tokens"} else None


class Interrupted(Exception):
    """A stop ended a worker's process part way. What it did outside the system, and what
    it spent, are unknown."""


def call_worker(worker, inp, key, cap, stopping=None):
    """Run a worker with its cap. With a seconds cap it runs in a child process, which is
    stopped if it runs past the cap; the cap includes the child's start-up time. stopping,
    if given, is asked every STOP_POLL seconds while that process runs, and a true answer
    ends the process and raises Interrupted. A worker without a seconds cap runs in this
    process and can't be interrupted (cancellation, below)."""
    if "seconds" not in cap:
        return worker(inp, key, cap)
    if cap["seconds"] <= 0:
        raise NoTimeLeft("had no time left to start in")
    try:
        ForkingPickler.dumps((worker, (inp, key, cap)))
    except Exception as e:  # as the child process would be sent it, so it never starts
        raise NotInvoked(f"the worker can't be sent to a process of its own ({type(e).__name__}: {e})") from None
    with multiprocessing.get_context("spawn").Pool(1) as pool:  # leaving the block stops it
        job = pool.apply_async(worker, (inp, key, cap))
        deadline = time.monotonic() + cap["seconds"]  # real time, as the process runs in it
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                unit = "second" if cap["seconds"] == 1 else "seconds"
                raise OverBudget(f"ran past its budget of {seconds(cap['seconds'])} {unit}")
            try:
                return job.get(timeout=min(left, STOP_POLL) if stopping else left)
            except multiprocessing.TimeoutError:
                if stopping and stopping():
                    raise Interrupted("stopped part way by a stop request") from None


def cancellation(worker, cap):
    """What a stop can do to a step while its worker runs: {"interruptible": bool,
    "within": seconds or None}. A step with a seconds cap runs in a process the engine ends
    within STOP_POLL seconds of a stop. Any other worker runs in the engine's process, so
    the engine can't interrupt it; it may declare, as its stop_within attribute, the seconds
    within which it returns on its own once its run is stopped, else that is unknown."""
    if "seconds" in cap:
        return {"interruptible": True, "within": STOP_POLL}
    return {"interruptible": False, "within": getattr(worker, "stop_within", None)}


def monotonic():
    """The clock steps and turns are timed by, in seconds; tests can replace it."""
    return time.monotonic()


def took(began):
    """The seconds since began, a monotonic() reading, to the millisecond."""
    return round(monotonic() - began, 3)


def seconds(figure):
    """A figure of seconds as text: whole if it is whole, else to the millisecond."""
    return f"{figure:.0f}" if figure == int(figure) else f"{figure:.3f}".rstrip("0").rstrip(".")


def end_unrun(state, status):
    """End a step without running its worker. An attempt its process died in keeps its start,
    but nobody measured it, and what came next, such as the wait for a person who then
    declines the step, isn't work: so the step took no time but what was measured."""
    state.update(status=status, endedAt=now(), seconds=state.get("seconds", 0))


def took_seconds(state):
    """The seconds a step or turn took: as measured, else from its timestamps, as a record
    written before steps and turns were timed has them, else none."""
    if "seconds" in state:
        return state["seconds"]
    if state.get("startedAt") and state.get("endedAt"):
        return (parse_time(state["endedAt"]) - parse_time(state["startedAt"])).total_seconds()
    return 0


def check_counts(run):
    """Refuse a run record whose costs, times, budget or earlier attempts can't be read, as one
    edited by hand may have: what the run spent and worked can't be counted from it, or held to
    its budget."""
    whose = "the run its job started with" if run.get("parent") else "the run"

    def refuse(what):
        raise EngineError(f"run {run.get('runId')}'s record is damaged: {what}, so what it spent and worked can't be "
                          f"counted; restore it from a copy, or cancel {whose}")
    if not usable_cost(run.get("cost")) or not {"usd", "tokens"} <= set(run["cost"]):
        refuse("its cost isn't usable")
    budget = run.get("budget")
    if budget is not None and not (isinstance(budget, dict) and all(usable(v) for v in budget.values())):
        refuse("its budget isn't usable")
    for part, label in (("steps", "step"), ("turns", "turn")):
        for name, state in (run.get(part) or {}).items():
            if not isinstance(state, dict) or not isinstance(state.get("history", []), list):
                refuse(f"{label} {name} or its history isn't what the engine writes")
            for attempt in [state, *state.get("history", [])]:
                if not isinstance(attempt, dict):
                    refuse(f"{label} {name} has an earlier attempt that isn't what the engine writes")
                if attempt.get("cost") is not None and not usable_cost(attempt["cost"]):
                    refuse(f"{label} {name} has a cost that isn't usable")
                try:
                    timed = usable(took_seconds(attempt))
                except (TypeError, ValueError):  # its timestamps, in a record from before steps were timed
                    timed = False
                if not timed:
                    refuse(f"{label} {name} has a time that isn't usable")


def own_seconds(run):
    """The seconds run's own steps and turns took, its delegates' aside. Every attempt counts,
    also one that a rollback or a retry replaced: the time was worked, as its cost was spent."""
    return sum(took_seconds(attempt) for part in ("steps", "turns") for state in (run.get(part) or {}).values()
               for attempt in [state, *state.get("history", [])])


def over_cost(cost, cap):
    for key in ("usd", "tokens"):
        if key in cap and cost.get(key, 0) > cap[key]:
            return f"spent {cost[key]} {key}, over its budget of {cap[key]}"
    return None


class BadAction(Exception):
    pass


def verdict(policy, step, run):
    """Decide a step's actions with the policy, in order, up to the first one denied: a list
    of (request, decision, deciding rule or None, what a human's approval must present)."""
    decided = []
    actions = step.get("actions", [])
    team = policy.get("team")
    taken = set(team["taken"]) if team else None
    for req in (actions if step.get("literal") else resolve(actions, run)):
        for key, kind in REQUEST_KEYS.items():  # a reference can resolve to the wrong type
            if key in req and not isinstance(req[key], kind):
                raise BadAction(f"{key} of action {req['action']} resolved to a "
                                f"{type(req[key]).__name__}, not a {kind.__name__}")
        if req["action"] == "agent.delegate":  # whether the delegate is listed is the passport's to say
            listed = req.get("scope", {}).get("passport") in policy.get("delegates", ())
            req = dict(req, facts={**req.get("facts", {}), "delegate.listed": listed})
        if team:
            req = team_facts(team, req, step, taken)
        decision, rule, show = check_policy.decide(policy, req)
        grant = policy.get("grant")
        if grant and decision == "auto" and req["action"] in grant["approval"]:
            decision, rule, show = "human", grant["rule"], []
        decided.append((req, decision, rule, show))
        if decision == "deny":
            break
    return decided


def denial(policy, req, rule):
    if rule is None:
        return f"{req['action']} is denied: no mandate in {policy['name']} allows it"
    reason = next(p["reason"] for p in policy["prohibitions"] if p["id"] == rule)
    return f"{req['action']} is prohibited by {rule}: {reason}"


def call_digest(run, step, inp, req=None):
    """The digest of the exact call a step makes: its run, step, worker, resolved input and,
    for one action, the action as decided. An audit entry names the call by it, so the log
    can be matched to the run record without holding the call's arguments."""
    call = {"runId": run["runId"], "step": step["id"], "worker": step["worker"], "input": inp}
    if req is not None:
        call["action"] = req
    return check_audit.digest(call)


def presented(names, reqs):
    """Each item a human's approval must present, with its value from the gated actions'
    facts or scope, or None when no action gives it."""
    return {name: next((r[k][name] for r in reqs for k in ("facts", "scope") if name in r.get(k, {})), None)
            for name in names}


def approval_id(run, step, inp, reqs, rules, values):
    """The ID of a pending approval, as hosted Barry's approvals have: the digest of the run,
    the step, the exact call, its gated actions, the mandates that gate them and the values
    shown. An answer names it, so it answers only what was shown, and an approval whose
    digest no longer matches is void."""
    return check_audit.digest({"runId": run["runId"], "step": step["id"], "call": call_digest(run, step, inp),
                               "actions": reqs, "rules": rules, "present": values})


_inside = threading.local()  # the run this thread is inside, if any
_marks = {"count": 0, "before": None}  # how many threads are inside a run, and what the environment held
_marks_lock = threading.Lock()


@contextlib.contextmanager
def marked(run_id):
    """Mark the thread, and the environment any process it starts inherits, as inside run_id,
    for a step's worker or a model turn, so an answer to the queue from there is refused.

    The thread is marked on its own, so a server running several runs on threads can still
    take a person's answer on another thread. The environment is shared by every thread, so
    it holds a run ID while any thread is inside one, and goes back to what it held before
    once none is."""
    with _marks_lock:
        if _marks["count"] == 0:
            _marks["before"] = os.environ.get(RUN_ENV)
        _marks["count"] += 1
        os.environ[RUN_ENV] = run_id
    outer, _inside.run = getattr(_inside, "run", None), run_id
    try:
        yield
    finally:
        _inside.run = outer
        with _marks_lock:
            _marks["count"] -= 1
            if _marks["count"] == 0:
                if _marks["before"] is None:
                    os.environ.pop(RUN_ENV, None)
                else:
                    os.environ[RUN_ENV] = _marks["before"]


def outside_runs():
    """Refuse a person's answer from inside an engine run, where only an agent could be: on a
    thread inside one, or in a process an engine run started."""
    with _marks_lock:
        inherited = _marks["before"] if _marks["count"] else os.environ.get(RUN_ENV)
    inside = getattr(_inside, "run", None) or inherited
    if inside:
        raise EngineError(f"refusing to answer from inside run {inside}: an agent never "
                          "answers its own queue")


def answering_here(via="cli"):
    """Refuse a human's answer from where an agent would give one: inside an engine run, or,
    on the command line, without an interactive terminal. Neither is a lock; on one machine
    an agent with a shell can get around both, so the audit log's via and by are evidence.
    The engine refuses an answer from inside a run on its own, too."""
    outside_runs()
    if via == "cli" and not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise EngineError("refusing to answer without an interactive terminal: a person answers the "
                          "queue, at a terminal or through an MCP client that asks them")


def actor_id(by):
    """by, if it can stand for a person in the record: an opaque ID, never a name or email."""
    if not by:
        raise EngineError("an answer or cancel needs an actor ID: pass --by, or set WORKFLOWS_HIVE_ACTOR")
    if not check_audit.opaque(by):
        raise EngineError(f"{by!r} isn't an actor ID: use an opaque identifier, never a name or "
                          "email address (letters, digits and ._:@/+-, no spaces)")
    return by


class Engine:
    """The engine as a library: the CLI's commands, plus open runs that grow.

    workers maps a worker name to a function from (input, idempotency key, cap) to
    (output, cost); the default is the demo workers. A step with a seconds cap runs its
    worker in a spawned child process, so that worker must be a module-level function.
    audit is the audit log's path (default: audit.jsonl beside state_dir), queue the review
    queue's directory (default: queue/ beside state_dir), and actor the opaque ID recorded
    for an answer or cancel that names no one else. clock returns the current UTC time, for
    expiry. log receives each progress line the CLI prints. tracer receives a span for each
    run, step and turn as it ends (observability-hive's signals.Tracer); by default it comes
    from the environment, and with nothing configured there is none and nothing is emitted.
    """

    def __init__(self, state_dir=DEFAULT_STATE_DIR, workflows_dir=WORKFLOWS_DIR,
                 contracts_dir=CONTRACTS_DIR, workers=None, log=print, audit=None, actor=None,
                 passports_dir=PASSPORTS_DIR, queue=None, clock=None, tracer=False, teams_dir=TEAMS_DIR,
                 approvers=signed_answers.KEYS_FILE):
        self.state_dir = Path(state_dir).expanduser()
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.workflows_dir = Path(workflows_dir).expanduser()
        self.contracts_dir = Path(contracts_dir).expanduser()
        self.passports_dir = Path(passports_dir).expanduser()
        self.teams_dir = Path(teams_dir).expanduser()
        self.approvers = Path(approvers).expanduser()  # the keys people sign answers with
        self.audit_path = Path(audit).expanduser() if audit else self.state_dir.parent / "audit.jsonl"
        self.queue_dir = Path(queue).expanduser() if queue else self.state_dir.parent / "queue"
        self.queue_dir.mkdir(parents=True, exist_ok=True)
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.actor = actor
        self.workers = dict(WORKERS if workers is None else workers)
        self.log = log
        self.tracer = signals.from_env("workflows-hive/engine", SOURCE_VERSION) if tracer is False else tracer

    # Records

    def record_path(self, run_id):
        return self.state_dir / f"{run_id}.json"

    def cancel_path(self, run_id):
        return self.state_dir / f"{run_id}.cancel"

    @staticmethod
    def write(path, obj):
        """Write obj as JSON atomically: a new file, flushed to disk, then renamed. The new file
        has a name nobody can guess, and mode x refuses one that exists, a link included, so
        nothing put in the folder beforehand can send what is written to another file."""
        tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
        f = open(tmp, "x")
        try:
            with f:
                json.dump(obj, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise

    def save(self, run):
        """Write the run record atomically. A run that ends with a stop requested hands the
        stop to its delegates first: the request is for the whole job, so a delegate still
        open goes on being stopped after its delegator has ended."""
        run["updatedAt"] = now()
        self.write(self.record_path(run["runId"]), run)
        if run["status"] in TERMINAL:  # a cancel that lands as the run ends has nothing left to stop here
            request = self.stop_request(run["runId"])
            if request:
                self.propagate(run, request)
            self.cancel_path(run["runId"]).unlink(missing_ok=True)

    def audit(self, run, kind, **fields):
        """Append an entry about run to the audit log, and anchor the run record to it. The
        caller saves the record next, so the log never falls behind the record."""
        entry = {"kind": kind}
        if run.get("agent"):
            entry["agent"] = run["agent"]
        entry["runId"] = run["runId"]
        entry.update((k, v) for k, v in fields.items() if v is not None)
        written = self.append_audit(entry)
        run["audit"] = {"seq": written["seq"], "hash": written["hash"]}
        if self.tracer:
            try:
                self.trace(run, kind, fields)
            except Exception:  # best effort: a span never stops the run it describes
                self.tracer.dropped += 1

    def trace(self, run, kind, fields):
        """A span for what an audit entry ends: a run, a step or a turn, from the times and
        cost in its record. IDs come from the run's own, so a resumed run continues its trace
        and a step's outgoing calls can name its span as their parent. Content-free: no
        input, output, message or reason goes in."""
        if kind not in SPAN_KINDS:
            return
        t, rid = self.tracer, run["runId"]
        agent = run.get("agent") or {}
        corr = {"runId": rid, "agent": agent.get("passport"), "agentVersion": agent.get("version"),
                "passportSha256": agent.get("sha256")}
        base = {"gen_ai.agent.name": agent.get("passport"),
                "gen_ai.agent.version": str(agent["version"]) if agent.get("version") else None}
        base = {k: v for k, v in base.items() if v is not None}
        trace, root = t.trace_id(rid), t.span_id(rid)

        def cost(c):
            if c is None:  # unknown, which a reader shows as such when the figures are absent, never as zero
                return {}
            return {"io.werkrbee.cost.usd": float(c.get("usd", 0.0)), "io.werkrbee.usage.tokens": int(c.get("tokens", 0))}

        if kind in ("run.completed", "run.failed", "run.cancelled", "run.expired"):
            t.emit("io.werkrbee.run", trace=trace, span=root, start=run["createdAt"], end=now(), correlation=corr,
                   attributes={**base, "gen_ai.operation.name": "invoke_agent", **cost(run["cost"])},
                   error=None if kind == "run.completed" else kind)
        elif fields.get("step") and kind in ("step.ran", "step.failed", "budget.refused"):
            state = run["steps"].get(fields["step"]) or {}
            if kind == "budget.refused" and state.get("status") != "failed":
                return  # the step ended already, and its span with it
            end = state.get("endedAt") or now()
            t.emit("io.werkrbee.step", trace=trace, span=t.span_id(state.get("idempotencyKey", rid)), parent=root,
                   start=state.get("startedAt") or end, end=end, correlation={**corr, "step": fields["step"]},
                   attributes={**base, "io.werkrbee.step.status": state.get("status", "failed"),
                               **cost(state.get("cost", {}))},
                   error=None if kind == "step.ran" else kind)
        elif fields.get("turn") and kind in ("turn.completed", "turn.failed"):
            state = run.get("turns", {}).get(fields["turn"]) or {}
            n = re.fullmatch(r"t?(\d+)", str(fields["turn"]))
            end = state.get("endedAt") or now()
            t.emit("io.werkrbee.turn", trace=trace, span=t.span_id(state.get("idempotencyKey", rid)), parent=root,
                   start=state.get("startedAt") or end, end=end,
                   correlation={**corr, "turn": int(n.group(1)) if n else None},
                   attributes={**base, **cost(state.get("cost", {}))},
                   error=None if kind == "turn.completed" else kind)

    def append_audit(self, entry, verified=None):
        """Append entry, with verified, an answer's proof (check_audit.logged_proof), if there is one."""
        if verified is not None:
            entry = dict(entry, verified=verified)
        try:
            return check_audit.append(self.audit_path, entry)
        except (check_audit.AuditError, OSError) as e:  # nothing goes on that the log can't hold
            raise EngineError(f"audit log {self.audit_path}: {e}") from None

    def append_anchored(self, entry, verified=None):
        """Append a package, team or quality entry (check_audit.ANCHORED_KINDS) and move the
        approval anchor beside the log to it, so a log cut short before it shows. Refused
        while the log fails its check, the anchor included: a new entry would chain onto a cut
        and move the anchor past it, hiding what was cut off. verified is as in append_audit."""
        if verified is not None:
            entry = dict(entry, verified=verified)
        try:  # check_audit.append_anchored holds the log's lock across the check and both writes
            return check_audit.append_anchored(self.audit_path, entry)
        except (check_audit.AuditError, OSError) as e:
            raise EngineError(f"audit log {self.audit_path}: {e}") from None

    def end(self, run, status, **fields):
        """End the run with status (completed or failed), audited, and save it."""
        run.update(status=status, **fields)
        self.audit(run, f"run.{status}")
        self.save(run)
        return run

    def load(self, run_id):
        path = self.record_path(run_id)
        if not path.is_file():
            raise EngineError(f"run not found: {path}")
        return json.loads(path.read_text())

    def passport_of(self, run):
        """The passport the run started under, refused if it has changed since."""
        agent = run.get("agent")
        if not agent:
            return None
        passport, sha = load_passport(agent["passport"], self.passports_dir)
        if sha != agent["sha256"]:
            raise PassportChanged(f"run {run['runId']} started under passport {agent['passport']} version "
                                  f"{agent['version']}, which has changed since (it is now version "
                                  f"{passport['version']}); a run keeps the passport it started under")
        return passport

    def team_of(self, run):
        """The team the run's job runs as, refused if its configuration has changed since
        the job started: the approval covered that configuration and no other."""
        t, tm = run["team"], team_module()
        with reading(f"run {run['runId']}'s job runs as team {t['team']}, whose configuration"):
            try:
                team = tm.load_team(t["team"], self.teams_dir, self.passports_dir)
                parts = tm.parts(team, ENFORCED_LIMITS, self.passports_dir)
            except tm.TeamError as e:
                raise EngineError(f"run {run['runId']}'s job runs as team {t['team']}: {e}")
            config, now_ = tm.digest(parts), tm.named(parts)
        if config != t["config"]:
            was = t.get("parts") or {}  # a job from before parts were kept has none
            changed = sorted(k for k in {**was, **now_} if was.get(k) != now_.get(k)) if was else []
            raise EngineError(f"run {run['runId']}'s job started as team {t['team']} on configuration "
                              f"{t['config']}, which has changed since (it is now {config}"
                              + (f"; what changed: {', '.join(changed)}" if changed else "") + "); a job keeps the "
                              "configuration it was approved for")
        self.team_policy(team, str(run.get("policy", CHARTER_POLICY)))  # a null one isn't the default
        return team

    def team_policy(self, team, policy=None):
        """The policy team's job runs under: its lead's, the default. Any other is refused,
        since the approval doesn't cover it."""
        with reading(f"team {team['team']}'s configuration"):
            theirs = team_module().job_policy(team, self.passports_dir)
        if policy not in (None, theirs):
            raise EngineError(f"team {team['team']}'s use is approved under its lead's policy, {theirs}, not {policy}")
        return theirs

    def still_approved(self, run):
        """Refuse run's next worker, delegation or model call, or its result, once its job's
        team is no longer the configuration that was approved (team_of). Nothing is invoked,
        and the run stays open with what it did and spent; a delegation asked for stays in it
        as a step not started. It goes on if the configuration is put back, and it can be
        cancelled."""
        if run.get("team"):
            self.team_of(run)

    def team_gate(self, name, use, tenant):
        """The team named name, and its configuration's digest, once its use is approved for
        tenant: the team is valid, every limit it requires is enforced here, its latest check
        on this configuration passed, its evaluated members are promotable and a person
        approved this use for this tenant. Otherwise refused, with what holds it. It reads
        only the team, its results and the queue: no telemetry can open it."""
        if not all(isinstance(v, str) and v.strip() for v in (use, tenant)):
            raise EngineError("a team's job names the use it is approved for and its tenant")
        tm = team_module()
        with reading(f"team {name}'s configuration"):
            try:
                team = tm.load_team(name, self.teams_dir, self.passports_dir)
                config = tm.config(team, ENFORCED_LIMITS, self.passports_dir)
            except tm.TeamError as e:
                raise EngineError(str(e))
        held = tm.approval(team, config, use, tenant, self.items(None), ENFORCED_LIMITS, self.teams_dir,
                           audit=self.audit_path, passports_dir=self.passports_dir, keys=self.approvers)
        if held:
            raise EngineError(f"team {name} isn't approved for {use!r} for tenant {tenant}: " + "; ".join(held))
        if team["approval"]["identity"] == "verified":
            self.log(f"team {name}'s approval is verified: {signed_answers.LIMIT}")
        return team, config

    def as_team(self, run, team, config, use, tenant):
        """Make run the lead of team's job: its passport must be the lead's, and its budget
        the tighter of its passport's and the team's limits."""
        if (run.get("agent") or {}).get("passport") != team["lead"]:
            raise EngineError(f"team {team['team']}'s job starts under its lead, {team['lead']}")
        tm = team_module()
        with reading(f"team {team['team']}'s configuration"):
            try:
                parts = tm.parts(team, ENFORCED_LIMITS, self.passports_dir)
            except tm.TeamError as e:
                raise EngineError(str(e))
            if tm.digest(parts) != config:
                raise EngineError(f"team {team['team']}'s configuration changed while its job was starting; start it again")
            named, budget = tm.named(parts), tm.budget(team, load_passport(team["lead"], self.passports_dir)[0])
        run.update(team={"team": team["team"], "version": team["version"], "config": config, "use": use,
                         "tenant": tenant, "lead": run["runId"], "depth": 0, "chain": [],
                         "parts": named},
                   budget=budget)

    def job_actions(self, run):
        """Every action a step in run's job has started with, in any run down its tree from
        the lead, run's own included: an action counts once its step starts, whatever came of it."""
        lead = run["team"]["lead"]
        root = run if lead == run["runId"] or not self.record_path(lead).is_file() else self.load(lead)
        runs = {r["runId"]: r for r in self.walk(root)}
        runs[run["runId"]] = run
        return sorted({a for r in runs.values() for state in r["steps"].values() for a in state.get("taken", ())})

    def plan_of(self, run):
        """The run's plan, and its policy under its passport. An open run carries its plan in
        its record."""
        policy = load_policy(run.get("policy", CHARTER_POLICY))
        passport = self.passport_of(run)
        if passport:
            policy = dict(under_passport(policy, passport), delegates=passport["delegates"])
        if run.get("grant"):
            policy = under_grant(policy, run["grant"], passport["passport"])
        if run.get("team"):
            team = self.team_of(run)
            policy = under_team(policy, team, {"passport": passport["passport"], "depth": run["team"]["depth"],
                                               "chain": run["team"]["chain"]})
        if run.get("open"):
            return run["plan"], policy
        return load_plan(run["workflow"], self.workflows_dir, self.workers, self.contracts_dir, policy), policy

    def new_run(self, plan, policy_rel, inputs, passport=None):
        run_id = f"run_{uuid.uuid4().hex[:16]}"
        agent = budget = None
        if passport is not None:
            p, sha = load_passport(passport, self.passports_dir)
            agent, budget = {"passport": p["passport"], "version": p["version"], "sha256": sha}, dict(p["budget"])
        return {
            "runId": run_id,
            "workflow": plan["name"],
            "workflowVersion": plan["version"],
            "policy": policy_rel,
            "agent": agent,
            "budget": budget,
            "status": "working",
            "inputs": inputs,
            "next": plan["steps"][0]["id"] if plan["steps"] else None,
            "steps": {s["id"]: new_step_state(run_id, s["id"]) for s in plan["steps"]},
            "pending": None,
            "cost": {"usd": 0.0, "tokens": 0},
            "result": None,
            "error": None,
            "unanswered": [],
            "audit": None,
            "createdAt": now(),
        }

    # Planned runs

    def start(self, workflow, inputs=None, policy=None, crash_after=None, passport=None,
              team=None, use=None, tenant=None):
        """Start a run of the plan named workflow, under passport if one is named, and execute it.
        With team, the run leads that team's job, for use and tenant, once its use is approved
        (team_gate), under its lead's passport and policy. Without one, policy is the Charter's
        unless another is named."""
        approved = self.team_gate(team, use, tenant) if team is not None else None
        if approved:
            passport = passport or approved[0]["lead"]
            policy = self.team_policy(approved[0], policy)
        elif policy is None:  # an empty one is refused, not replaced
            policy = CHARTER_POLICY
        plan = load_plan(workflow, self.workflows_dir, self.workers, self.contracts_dir, load_policy(policy))
        inputs = dict(inputs or {})
        missing = [k for k in plan["inputs"].get("required", []) if k not in inputs]
        if missing:
            raise EngineError(f"missing required input: {', '.join(missing)}")
        if crash_after and crash_after not in [s["id"] for s in plan["steps"]]:
            raise EngineError(f"--crash-after: no step '{crash_after}'")
        run = self.new_run(plan, policy, inputs, passport)
        if approved:
            self.as_team(run, *approved, use, tenant)
        self.audit(run, "run.started", team=(run.get("team") or {}).get("config"))
        self.save(run)  # the run exists before its ID is handed out
        self.log(f"start {run['runId']} ({plan['name']} v{plan['version']})")
        return self.execute(run, crash_after)

    def decide(self, run, step, policy, inp):
        """Decide the step's actions and audit each decision. Returns (denial message or None,
        the pending approval when the step must wait for a human, else None). Once a human
        has approved exactly what the step would now do, only a denial is audited again: the
        answer was the decision. An approval of anything else is void, and the step waits again."""
        sid, state = step["id"], run["steps"][step["id"]]
        if policy.get("team"):
            before = [s["id"] for s in (run.get("plan") or {}).get("steps", [])]
            before = before[:before.index(sid)] if sid in before else before
            fanned = sum(1 for s in run["plan"]["steps"] if s["id"] in before and s["worker"] == DELEGATE) \
                if run.get("open") else 0
            policy = dict(policy, team=dict(policy["team"], taken=self.job_actions(run), fanned=fanned))
        decided = verdict(policy, step, run)
        gated = [(req, rule, show) for req, decision, rule, show in decided if decision == "human"]
        reqs, rules, names = [req for req, _, _ in gated], [rule for _, rule, _ in gated], []
        for _, _, show in gated:
            names += [x for x in show if x not in names]
        # approval: true adds a pause; approval: false can't remove one the policy requires.
        pause = bool(step.get("approval") or rules) and not (decided and decided[-1][1] == "deny")
        values = presented(names, reqs)
        pid = approval_id(run, step, inp, reqs, rules, values) if pause else None
        given = state.get("approval") or {}
        approved = pause and given.get("decision") == "approved" and given.get("id") == pid
        for req, decision, rule, show in decided:
            word = {"auto": "allowed", "human": "paused", "deny": "denied"}[decision]
            if decision == "deny" or not approved:
                self.audit(run, "step.decided", step=sid, action=req["action"], decision=word,
                           rules=[rule] if rule else [], call=call_digest(run, step, inp, req),
                           item=pid if decision == "human" else None)
            if decision == "deny":
                return denial(policy, req, rule), None
        if not approved and (not decided or (pause and not rules)):  # a decision no action records
            self.audit(run, "step.decided", step=sid, decision="paused" if pause else "allowed",
                       rules=[], call=call_digest(run, step, inp), item=pid)
        if not pause or approved:
            return None, None
        return None, {"id": pid, "kind": "approval", "step": sid, "rules": rules, "present": names,
                      "values": values, "actions": reqs}

    def execute(self, run, crash_after=None):
        """Run every step that isn't completed, checkpointing after each one. A run being
        rolled back finishes its rollback instead, and stops there."""
        if run["status"] != "working":  # an ended or paused run never runs another step
            raise EngineError(f"run {run['runId']} is {run['status']}; only a working run executes")
        plan, policy = self.plan_of(run)
        if run["workflowVersion"] != plan["version"]:
            raise EngineError(f"run {run['runId']} started on version {run['workflowVersion']}, "
                              f"but the plan is now version {plan['version']}")
        self.keep_budget(run)
        if run.get("rollback"):
            return self.compensate(run, plan, policy, crash_after) or run
        ids = [s["id"] for s in plan["steps"]]
        for i, step in enumerate(plan["steps"]):
            sid = step["id"]
            if run["steps"][sid]["status"] in ("completed", "declined"):
                self.log(f"skip  {sid} ({run['steps'][sid]['status']})")
                continue
            if self.cancel_requested(run):
                return run
            if run["steps"][sid]["status"] == "rolledBack":
                self.retry(run, sid)
            stopped = self.run_step(run, step, policy, ids[i + 1] if i + 1 < len(ids) else None, crash_after)
            if stopped:
                return stopped
        if run.get("open"):  # an open run ends only when its owner finishes it
            run["next"] = None
            self.save(run)
            return run
        self.still_approved(run)
        try:
            result = resolve(plan["output"], run)
        except Exception as e:
            return self.end(run, "failed", error={"step": None, "message": f"output: {type(e).__name__}: {e}"})
        return self.end(run, "completed", next=None, result=result)

    def run_step(self, run, step, policy, after, crash_after=None):
        """Run one step: resolve its input, decide its actions, wait for a person or run its
        worker, and checkpoint, with after as the run's next step once it completes. Returns
        the run if it has to stop here, because it ended or is waiting, else None."""
        self.passport_of(run)  # an earlier step, or the wait before this one, may have outlasted it
        self.still_approved(run)  # and its team's approval
        sid = step["id"]
        state = run["steps"][sid]
        run["next"] = sid
        if state["status"] == "working" and step["worker"] != DELEGATE:  # its process died; a delegation spends nothing
            cut_off(state)
        try:
            inp = step["input"] if step.get("literal") else resolve(step["input"], run)
        except Exception as e:  # an input that can't be resolved fails the step, as a worker would
            message = f"{type(e).__name__}: {e}"
            end_unrun(state, "failed")
            self.audit(run, "step.failed", step=sid)
            self.log(f"fail  {sid} ({message})")
            return self.end(run, "failed", error={"step": sid, "message": message})
        # A rollback's compensating steps aren't held to the run's budget: a person asked for what
        # the run did to be undone, and running out of money must not leave it half undone. What
        # undoing it costs still counts once the run goes on.
        held = not run.get("rollback")
        over = self.over_run_budget(run) if held and step["worker"] != DELEGATE else None  # a delegation spends nothing
        if over:  # already, as when it was rolled back: what was spent stays spent, so nothing more runs
            end_unrun(state, "failed")
            self.audit(run, "budget.refused", step=sid)
            self.log(f"fail  {sid} ({over})")
            return self.end(run, "failed", error={"step": sid, "message": over})
        try:
            denied, pending = self.decide(run, step, policy, inp)
        except EngineError:
            raise
        except Exception as e:  # the actions couldn't be decided, which fails the run too
            detail = str(e) if isinstance(e, BadAction) else f"{type(e).__name__}: {e}"
            message = f"actions: {detail}"
            self.audit(run, "step.failed", step=sid)
            self.log(f"fail  {sid} ({message})")
            return self.end(run, "failed", error={"step": sid, "message": message})
        if denied:  # a prohibition holds even after a human's approval
            self.log(f"deny  {sid} ({denied})")
            return self.end(run, "failed", error={"step": sid, "message": denied})
        if pending:
            # Pause before the step: nothing runs until a human approves it, through the queue.
            self.pause(run, pending)
            why = f" under {', '.join(pending['rules'])}" if pending["rules"] else ""
            show = f", showing {', '.join(pending['present'])}" if pending["present"] else ""
            self.log(f"wait  {sid} (needs approval{why}{show}; review_queue.py show {pending['id']})")
            return run
        if self.cancel_requested(run):  # an approved step of a stopped run never starts
            return run
        if state["status"] == "interrupted":
            keep_cut_off(state)
        state.update(status="working", startedAt=now())
        if run.get("team"):  # what the job has taken, for the actions its team forbids together
            state["taken"] = sorted({req["action"] for req in step.get("actions", [])})
        self.save(run)
        self.log(f"run   {sid}")
        cap = step.get("budget", {})
        left = self.seconds_left(run) if held else None
        shortened = left is not None and "seconds" in cap and left < cap["seconds"]
        if shortened:
            cap = dict(cap, seconds=left)  # a timed step stops where its run's time runs out
        began = monotonic()
        try:
            with marked(run["runId"]):
                if step["worker"] == DELEGATE:
                    output, cost = self.start_delegate(run, step, inp, state["idempotencyKey"])
                elif step["worker"] not in self.workers:
                    raise NotInvoked(f"this engine has no worker '{step['worker']}'")
                else:
                    output, cost = counted(call_worker(self.workers[step["worker"]], inp, state["idempotencyKey"], cap,
                                                       stopping=lambda: self.cancel_path(run["runId"]).is_file()))
        except Interrupted as e:  # ended part way: its effect and its cost are unknown, never undone or free
            state.update(status="interrupted", endedAt=now(), seconds=took(began), cost=None,
                         effect="unknown")
            self.audit(run, "step.failed", step=sid)
            self.log(f"stop  {sid} ({e}; its effect and cost are unknown)")
            self.cancel_requested(run)
            return run
        except Exception as e:  # a failed step fails the run, with the reason recorded
            if isinstance(e, Stopped) and step["worker"] == DELEGATE:
                # The delegation found the run stopped before it started its delegate. From a
                # worker it says nothing of this run: the worker had started.
                state.update(status="not_started", startedAt=None)
                self.cancel_requested(run)
                return run
            message = str(e) if isinstance(e, OverBudget) else f"{type(e).__name__}: {e}"
            state.update(status="failed", endedAt=now(), seconds=took(began))
            if isinstance(e, NotInvoked):
                state["startedAt"] = None  # so a rollback has nothing of this attempt to compensate
            elif step["worker"] != DELEGATE:  # its worker may have started
                state.update(cost=charge_of(e), effect="unknown")
                add_cost(run["cost"], state["cost"] or {})
            over = None if isinstance(e, OverBudget) else self.overran(run, state["cost"], cap, held)
            if over:  # it failed, and it is over a budget too
                message += f"; {over}"
            if isinstance(e, NoTimeLeft) and shortened:
                message += f" ({self.whose_budget(run)})"
            elif isinstance(e, OverBudget) and shortened:
                message = (self.over_run_budget(run)
                           or f"ran past the {seconds(left)} seconds it had left ({self.whose_budget(run)})")
            self.audit(run, "budget.refused" if over or isinstance(e, OverBudget) else "step.failed", step=sid)
            self.log(f"fail  {sid} ({message})")
            return self.end(run, "failed", error={"step": sid, "message": message})
        state["seconds"] = took(began)
        over = over_cost(cost, cap)
        if over:  # the cost was spent, so it is recorded and counted, but the run stops
            state.update(status="failed", cost=cost, endedAt=now())
            add_cost(run["cost"], cost)
            self.audit(run, "budget.refused", step=sid)
            self.log(f"fail  {sid} ({over})")
            return self.end(run, "failed", error={"step": sid, "message": over})
        state.update(status="completed", output=output, cost=cost, endedAt=now())
        add_cost(run["cost"], cost)
        run["next"] = after
        self.audit(run, "step.ran", step=sid)
        over = self.over_run_budget(run) if held else None
        if over:  # the step's work is done, but its run stops at its budget
            self.audit(run, "budget.refused", step=sid)
            self.log(f"fail  {sid} ({over})")
            return self.end(run, "failed", error={"step": sid, "message": over})
        self.save(run)
        if crash_after == sid:
            sys.stdout.flush()
            print(f"crash after {sid} (simulated); resume with: run.py resume {run['runId']}",
                  file=sys.stderr)
            os._exit(CRASH_EXIT)
        return None

    # Rollback

    def rollback(self, run_id, to, by=None, reason=None, via="cli"):
        """Roll a completed or failed run back to its step to, as a person decided, for
        reason. Each later step that had an effect outside the system is compensated first,
        newest first, by the compensate step its plan declares, decided by the policy like
        any other step, so one can wait for a person. Then each later step that ran is
        marked rolledBack, never deleted, and the run waits at the step after to, working,
        for resume. What was spent stays spent. Refused from inside a run."""
        outside_runs()
        run = self.load(run_id)
        if run["status"] not in ("completed", "failed"):
            raise EngineError(f"run {run['runId']} is {run['status']}; only a completed or failed run "
                              "can be rolled back")
        if via not in check_audit.VIA:
            raise EngineError(f"via must be one of {', '.join(check_audit.VIA)}")
        plan, _ = self.plan_of(run)
        if run["workflowVersion"] != plan["version"]:
            raise EngineError(f"run {run['runId']} started on version {run['workflowVersion']}, "
                              f"but the plan is now version {plan['version']}")
        ids = [s["id"] for s in plan["steps"]]
        if to not in ids or run["steps"][to]["status"] != "completed":
            raise EngineError(f"run {run['runId']} has no completed step '{to}' to roll back to")
        if not isinstance(reason, str) or not reason.strip():
            raise EngineError("a rollback needs a reason")
        by = actor_id(by or self.actor)
        check_counts(run)
        for state in [*run["steps"].values(), *(run.get("turns") or {}).values()]:
            if state["status"] == "working":  # its process died before the run ended
                cut_off(state)
        steps = {s["id"]: s for s in plan["steps"]}
        later = [sid for sid in ids[ids.index(to) + 1:]
                 if run["steps"][sid]["status"] not in ("not_started", "rolledBack", "declined")
                 or (run["steps"][sid]["status"] == "declined" and may_have_started(run["steps"][sid]))]
        # A step that failed before its worker started had no effect to compensate.
        effects = [sid for sid in later if has_effect(steps[sid]) and may_have_started(run["steps"][sid])]
        bare = [sid for sid in effects if "compensate" not in steps[sid]]
        if bare:
            raise EngineError(f"run {run['runId']} can't be rolled back past {', '.join(bare)}: "
                              f"{'it takes' if len(bare) == 1 else 'each takes'} an action with an effect "
                              "outside the system, and the plan declares no compensate step for it")
        undo = [[sid, compensation_id(sid, run["steps"][sid]["attempt"])] for sid in reversed(effects)]
        undo = [[sid, cid] for sid, cid in undo if run["steps"].get(cid, {}).get("status") != "completed"]
        clash = [cid for _, cid in undo if cid in steps]
        if clash:
            raise EngineError(f"the plan has a step named {clash[0]}, the name of a compensating step")
        record = {"to": to, "next": ids[ids.index(to) + 1] if ids.index(to) + 1 < len(ids) else None,
                  "compensate": undo, "rolledBack": later, "by": by, "via": via, "at": now(),
                  "reason": reason, "status": run["status"], "result": run["result"], "error": run["error"]}
        record["id"] = check_audit.digest(record)
        if run.get("rollback"):  # an earlier rollback that didn't finish; its record is kept
            run.setdefault("rollbacks", []).append(run["rollback"])
        for _, cid in undo:
            old = run["steps"].get(cid)
            run["steps"][cid] = new_step_state(run["runId"], cid)
            if old:  # a compensation that failed before is tried again, with its key
                run["steps"][cid]["history"] = old.pop("history", []) + [old]
        run.update(status="working", rollback=record, result=None, error=None, pending=None)
        self.audit(run, "rollback", step=to, by=by, via=via, record=record["id"])
        self.save(run)
        first = f", compensating {', '.join(sid for sid, _ in undo)} first" if undo else ""
        self.log(f"rollback {run['runId']} to {to}{first}")
        return self.execute(run)

    def compensate(self, run, plan, policy, crash_after=None):
        """Finish the run's rollback: run its compensating steps, newest first, then mark the
        later steps rolledBack and set next to the step after the target. Returns the run if
        it has to stop first, else None."""
        record = run["rollback"]
        steps = {s["id"]: s for s in plan["steps"]}
        for n, (sid, cid) in enumerate(record["compensate"]):
            if run["steps"][cid]["status"] == "completed":
                continue
            if self.cancel_requested(run):
                return run
            after = record["compensate"][n + 1][1] if n + 1 < len(record["compensate"]) else record["next"]
            stopped = self.run_step(run, dict(steps[sid]["compensate"], id=cid), policy, after, crash_after)
            if stopped:
                return stopped
        at = now()
        for sid in record["rolledBack"]:
            state = run["steps"][sid]
            state.update(status="rolledBack", undone={"status": state["status"], "at": at, "rollback": record["id"]})
        record["endedAt"] = at
        run.update(next=record["next"], rollback=None)
        run.setdefault("rollbacks", []).append(record)
        self.save(run)
        self.log(f"rolled back {run['runId']} to {record['to']}; resume with: run.py resume {run['runId']}")
        return None

    def retry(self, run, sid):
        """Start a rolled-back step over as a new attempt, with a new idempotency key so its
        effect happens again, and its earlier attempts kept in its history."""
        old = run["steps"][sid]
        attempt = old["attempt"] + 1
        state = new_step_state(run["runId"], sid)
        state.update(attempt=attempt, idempotencyKey=f"{run['runId']}:{sid}:{attempt}",
                     history=old.pop("history", []) + [old])
        run["steps"][sid] = state

    # Open runs

    def open(self, name, inputs=None, policy=None, passport=None, run_id=None, team=None, use=None,
             tenant=None):
        """Start an open run, under passport if one is named: no steps yet, grown with append
        and turn, ended with finish. run_id names the run, as a server's task ID does, when it
        is given; it must be new. With team, the run leads that team's job, as start's does.
        policy is as start's."""
        approved = self.team_gate(team, use, tenant) if team is not None else None
        if approved:
            passport = passport or approved[0]["lead"]
            policy = self.team_policy(approved[0], policy)
        elif policy is None:  # an empty one is refused, not replaced
            policy = CHARTER_POLICY
        load_policy(policy)
        if not isinstance(name, str) or not name:
            raise EngineError("an open run needs a name")
        if run_id is not None:
            if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id):
                raise EngineError(f"a run ID is letters, digits, _ and -, not {run_id!r}")
            if self.record_path(run_id).exists():
                raise EngineError(f"run {run_id} already exists")
        plan = {"name": name, "version": 1, "steps": []}
        run = self.new_run(plan, policy, dict(inputs or {}), passport)
        if run_id is not None:
            run.update(runId=run_id, steps={})
        run.update(open=True, plan=plan, turns={})
        if approved:
            self.as_team(run, *approved, use, tenant)
        self.audit(run, "run.started", team=(run.get("team") or {}).get("config"))
        self.save(run)
        self.log(f"start {run['runId']} ({name}, open)")
        return run

    def working_open_run(self, run, verb):
        if not run.get("open"):
            raise EngineError(f"run {run['runId']} follows the {run['workflow']} plan; "
                              f"only an open run can {verb}")
        if run["status"] != "working":
            raise EngineError(f"run {run['runId']} is {run['status']}; it can {verb} only while working")

    def append(self, run, step, delegation=False):
        """Add a step to an open run. It runs on the next execute, decided, budgeted and
        checkpointed like a planned step. A step with "literal": true has its input and
        actions taken as they are, with no ${...} references, for values a model chose."""
        self.working_open_run(run, "grow")
        if self.cancel_requested(run):
            raise Stopped(run, f"run {run['runId']} is cancelled")
        if not isinstance(step, dict) or not isinstance(step.get("id"), str) or not step["id"] \
                or not isinstance(step.get("worker"), str) or not isinstance(step.get("input"), dict):
            raise EngineError("a step needs an id, a worker and an input object")
        step = copy.deepcopy(step)  # the run keeps the step as it was checked
        if step["id"] in run["steps"]:
            raise EngineError(f"step '{step['id']}': run {run['runId']} already has a step with that id")
        check_step(step, self.workers, self.contracts_dir, load_policy(run.get("policy", CHARTER_POLICY)), delegation)
        run["plan"]["steps"].append(step)
        run["steps"][step["id"]] = new_step_state(run["runId"], step["id"])
        run["next"] = run["next"] or step["id"]
        self.save(run)  # the step is durable before it can run
        return run

    def amend(self, run, step_id, inp, actions):
        """Replace the input and actions of an open run's step that hasn't run yet, such as
        facts and presented values looked up again before an approved call runs. The step is
        checked as an appended one is, and decided afresh when it runs, so an approval of what
        it was before no longer matches and the run waits again."""
        if not run.get("open"):
            raise EngineError(f"run {run['runId']} follows the {run['workflow']} plan; only an open run's "
                              "steps can be amended")
        if run["status"] not in ("working", "input_required"):
            raise EngineError(f"run {run['runId']} is {run['status']}; its steps can't be amended")
        steps = run["plan"]["steps"]
        i = next((n for n, st in enumerate(steps) if st["id"] == step_id), None)
        if i is None or run["steps"][step_id]["status"] != "not_started" or steps[i]["worker"] == DELEGATE:
            raise EngineError(f"run {run['runId']} has no step '{step_id}' waiting to run that can be amended")
        step = copy.deepcopy(dict(steps[i], input=inp, actions=actions))
        check_step(step, self.workers, self.contracts_dir, load_policy(run.get("policy", CHARTER_POLICY)))
        steps[i] = step
        self.save(run)
        return run

    def turn(self, run, turn_id, call):
        """Take one model turn in an open run, or return the output it already recorded.

        call gets the turn's idempotency key and returns (output, cost). A completed turn
        is never called again, so a resumed loop replays its turns from the record. A turn
        whose process died before its reply was recorded is called again, and what the lost
        call spent stays unknown, in the turn's history. If call raises,
        the run fails, unless its cancel was requested meanwhile, as when call gave up
        waiting because of it: then the run is cancelled. Raises Stopped when the run has
        failed or been cancelled, and EngineError, without calling, when its passport or its
        job's team has changed (passport_of, still_approved), or its policy, or what it spent
        under a budget, can't be read. A run already over its budget fails without calling.
        What a call that raised spent is unknown, unless what it raised says (charge_of), and
        so is what one that returned an unusable cost spent, which fails the run too.
        """
        if run["status"] != "working" or self.cancel_requested(run):
            raise Stopped(run, f"run {run['runId']} is {run['status']}")
        self.working_open_run(run, "take a turn")
        recorded = run["turns"].get(turn_id)
        if recorded and recorded["status"] == "completed":
            self.log(f"skip  turn {turn_id} (completed)")
            return recorded["output"]
        self.passport_of(run)
        self.still_approved(run)
        load_policy(run.get("policy", CHARTER_POLICY))  # no turn is paid for under one that can't be read
        self.keep_budget(run)
        over = self.over_run_budget(run)
        if over:
            self.stop_over(run, turn_id, over)
        state = {"status": "working", "idempotencyKey": f"{run['runId']}:turn:{turn_id}", "output": None,
                 "cost": {"usd": 0.0, "tokens": 0}, "startedAt": now(), "endedAt": None}
        if recorded:  # taken again: what the earlier attempt spent or left unknown is kept, as a step's is
            if recorded["status"] == "working":  # its process died
                cut_off(recorded)
            state["history"] = recorded.pop("history", []) + [recorded]
        run["turns"][turn_id] = state
        self.save(run)
        self.log(f"turn  {turn_id}")
        began = monotonic()
        try:
            with marked(run["runId"]):
                output, cost = counted(call(state["idempotencyKey"]))
        except Exception as e:
            message = f"{type(e).__name__}: {e}"
            state.update(status="failed", endedAt=now(), seconds=took(began), cost=charge_of(e))
            add_cost(run["cost"], state["cost"] or {})
            self.audit(run, "turn.failed", turn=turn_id)
            over = self.overran(run, state["cost"])
            if over:  # it failed, and it is over a budget too
                message += f"; {over}"
                self.audit(run, "budget.refused", turn=turn_id)
            if self.cancel_requested(run):
                raise Stopped(run, f"run {run['runId']} is cancelled") from e
            self.end(run, "failed", error={"step": None, "turn": turn_id, "message": message})
            self.log(f"fail  turn {turn_id} ({message})")
            raise Stopped(run, message) from e
        state.update(status="completed", output=output, cost=cost, endedAt=now(), seconds=took(began))
        add_cost(run["cost"], cost)
        self.audit(run, "turn.completed", turn=turn_id)
        over = self.over_run_budget(run)
        if over:
            self.stop_over(run, turn_id, over)
        self.save(run)
        return output

    def stop_over(self, run, turn_id, over):
        """Fail run at its turn turn_id, since it is over its budget, as over says."""
        self.audit(run, "budget.refused", turn=turn_id)
        self.end(run, "failed", error={"step": None, "turn": turn_id, "message": over})
        self.log(f"fail  turn {turn_id} ({over})")
        raise Stopped(run, over)

    def finish(self, run, result):
        """Complete an open run with its result, once every step has completed."""
        if self.cancel_requested(run):
            return run
        self.working_open_run(run, "finish")
        unfinished = [sid for sid, s in run["steps"].items() if s["status"] not in ("completed", "declined")]
        if unfinished:
            raise EngineError(f"run {run['runId']} has steps that haven't completed: {', '.join(unfinished)}")
        self.still_approved(run)
        return self.end(run, "completed", next=None, result=result)

    def fail(self, run, message):
        """Fail an open run, as its owner's loop decided, with message as its error."""
        self.working_open_run(run, "fail")
        return self.end(run, "failed", error={"step": None, "message": message})

    def escalate(self, run, ask_id, question, values=None):
        """Ask a person in an open run, as the Charter requires on an ambiguous decision,
        missing credentials or repeated failure. The run waits in input_required with an
        escalation in the review queue. Returns the person's answer once there is one, else
        None, so a resumed loop asks each question once."""
        answered = run.get("answers", {}).get(ask_id)
        if answered:
            return answered["text"]
        pending = run.get("pending") or {}
        if run["status"] == "input_required" and pending.get("ask") == ask_id:
            return None
        if not isinstance(ask_id, str) or not ask_id or not isinstance(question, str) or not question.strip():
            raise EngineError("an escalation needs an id and a question")
        if self.cancel_requested(run):
            raise Stopped(run, f"run {run['runId']} is {run['status']}")
        self.working_open_run(run, "escalate")
        values = dict(values or {})
        pid = check_audit.digest({"runId": run["runId"], "ask": ask_id, "question": question, "values": values})
        self.audit(run, "escalation.raised", item=pid)
        self.pause(run, {"id": pid, "kind": "escalation", "ask": ask_id, "question": question, "values": values})
        self.log(f"ask   {ask_id} (review_queue.py show {pid})")
        return None

    # Delegation

    def delegate(self, run, step_id, passport, context, whole_context=False):
        """Hand work to the agent whose passport is named passport, as step step_id of the
        open run. The approval policy decides agent.delegate with that passport as its
        scope, and the step waits for a person or fails the run as any step's would. context
        is the list of items passed, never the whole conversation: whole_context says
        whether it is, and the policy refuses it if so.

        Returns the delegate's run: an open run under the delegate's passport, narrowed by
        this run's grant, with a budget carved out of what this run has left. Returns None
        while the delegation waits for a person, or once a person declined it (the step's
        approval holds their direction), and the run once it is completed when called again
        with the same step_id. Raises Stopped when the run has failed or been
        cancelled, a denied delegation among them."""
        if step_id not in run["steps"]:
            self.working_open_run(run, "delegate")
            parent = self.passport_of(run)
            if parent is None:
                raise EngineError(f"run {run['runId']} runs under no passport, so there is nothing to narrow "
                                  "a delegate's grant from")
            if passport == parent["passport"]:
                raise EngineError(f"{passport} is run {run['runId']}'s own passport: a clone runs as its parent, "
                                  "inside this run, so take its steps and turns here")
            if not isinstance(passport, str) or not isinstance(context, list) or not isinstance(whole_context, bool):
                raise EngineError("a delegation names a passport, passes its context as a list of items and says "
                                  "whether that is the whole context")
            self.append(run, {"id": step_id, "worker": DELEGATE, "input": {"passport": passport, "context": context},
                              "actions": [{"action": "agent.delegate", "scope": {"passport": passport},
                                           "facts": {"context.whole": whole_context}}]}, delegation=True)
        elif not any(s["id"] == step_id and s["worker"] == DELEGATE for s in (run.get("plan") or {}).get("steps", [])):
            raise EngineError(f"step '{step_id}' of run {run['runId']} isn't a delegation")
        if run["steps"][step_id]["status"] != "completed" and run["status"] == "working":
            run = self.execute(run)
        state = run["steps"][step_id]
        if state["status"] == "completed":
            return self.load(state["output"]["runId"])
        if run["status"] in ("failed", "cancelled"):
            raise Stopped(run, (run.get("error") or {}).get("message") or f"run {run['runId']} is {run['status']}")
        return None

    def start_delegate(self, run, step, inp, key):
        """The work of a delegation step: start the delegate's run, once, and log the
        delegation. Returns (output, cost) as a worker does."""
        child_id = "run_" + check_audit.digest(key)[7:23]  # the same run, should the step run again
        if self.record_path(child_id).is_file():
            child = self.load(child_id)
        elif self.stop_request(run["runId"]):  # a stopped run starts no delegate
            raise Stopped(run, f"run {run['runId']} is being stopped")
        else:
            parent = self.passport_of(run)
            passport, _ = load_passport(inp["passport"], self.passports_dir)
            grant = narrow(run.get("grant") or parent["permissions"], passport["permissions"])
            budget = self.carve(run, passport)
            child = self.new_run({"name": passport["passport"], "version": 1, "steps": []},
                                 run.get("policy", CHARTER_POLICY), {"context": inp["context"]}, passport["passport"])
            child.update(runId=child_id, open=True, plan={"name": passport["passport"], "version": 1, "steps": []},
                         turns={}, grant=grant, budget=budget, parent={"runId": run["runId"], "step": step["id"]})
            if run.get("team"):  # the delegate works on the same job, one step further from its lead
                child["team"] = dict(run["team"], depth=run["team"]["depth"] + 1,
                                     chain=run["team"]["chain"] + [parent["passport"]])
            self.audit(run, "delegation", step=step["id"], delegate=child["agent"], grant=check_audit.digest(grant),
                       context=[check_audit.digest(item) for item in inp["context"]])
            self.audit(child, "run.started", team=(child.get("team") or {}).get("config"))
            self.save(child)
            self.log(f"start {child_id} ({passport['passport']}, delegated by {run['runId']})")
            request = self.stop_request(run["runId"])  # a stop that landed while the child was made
            if request and self.mark(child, request):
                self.log(f"cancel requested; delegate {child_id} of {run['runId']} stops too")
        if child_id not in run.setdefault("delegations", []):
            run["delegations"].append(child_id)
        output = {"runId": child_id, "passport": child["agent"]["passport"], "version": child["agent"]["version"],
                  "grant": check_audit.digest(child["grant"]), "budget": child["budget"]}
        return output, {"usd": 0.0, "tokens": 0}

    def budget_of(self, run):
        """What run may spend: the budget its record keeps, which is what it was delegated, its
        team's or its passport's. A run recorded before runs kept their passport's has that
        one, and a run under no passport has none (None)."""
        if run.get("budget"):
            return run["budget"]
        passport = self.passport_of(run)
        return passport["budget"] if passport else None

    def keep_budget(self, run):
        """Give a run recorded before runs kept their passport's budget that budget, before its
        next call. Read then, a passport that has changed refuses the call, not its outcome."""
        if not run.get("budget"):
            run["budget"] = self.budget_of(run)

    @staticmethod
    def whose_budget(run):
        """What set the budget run is held to, for a message."""
        return ("the budget it was delegated" if run.get("parent") else
                "its team's budget" if run.get("team") else "its passport's budget")

    def spent(self, run):
        """What run has spent, counting each delegate it started: what an open one holds in
        reserve, and what an ended one spent. An ended delegate with a charge it never
        recorded (unknown_charges) keeps holding its whole reserve: unknown isn't free. One
        known to have spent more than its reserve counts as what it spent."""
        check_counts(run)
        total = {"usd": run["cost"]["usd"], "tokens": run["cost"]["tokens"]}
        for child_id in run.get("delegations", []):
            child = self.load(child_id)
            settled = child["status"] in TERMINAL and not self.unknown_charges(child)
            part = self.spent(child)
            for k in total:
                total[k] += part[k] if settled else max(part[k], child["budget"].get(k, 0))
        total["usd"] = round(total["usd"], 6)
        return total

    def unknown_charges(self, run):
        """The steps and turns of run whose charge was never recorded: one cut short by a stop
        or its time limit, or that failed without saying what it spent (its cost is None), or,
        once run has ended, one still marked working, as when its process died. What each did
        outside the system is unknown too. Earlier attempts count: resuming, or rolling back and
        running a step or turn again, settles nothing."""
        check_counts(run)
        out = []
        for part, label in (("steps", "step"), ("turns", "turn")):
            for name, state in (run.get(part) or {}).items():
                if state.get("cost", {}) is None or (run["status"] in TERMINAL and state.get("status") == "working"):
                    out.append(f"{label} {name}")
                out += [f"{label} {name} (attempt {n})" for n, old in enumerate(state.get("history", []), 1)
                        if old.get("cost", {}) is None]
        return out

    def worked(self, run):
        """The seconds run has worked: the time its steps and turns took, at every attempt, and the
        time each delegate it started has worked, counted down the tree. Waiting on a person or
        on its delegator isn't work."""
        check_counts(run)
        total = own_seconds(run) + sum(self.worked(self.load(child_id)) for child_id in run.get("delegations", []))
        return round(total, 3)

    def seconds_left(self, run):
        """What run has left of its budget's seconds, or None when nothing limits them."""
        limit = (run.get("budget") or {}).get("seconds")
        return None if limit is None else max(limit - self.worked(run), 0)

    def carve(self, run, passport):
        """The budget for a delegate under passport: each figure of its passport's, cut to
        what run has left of its own. Time a delegate works is the delegator's time too, so
        its seconds is what the delegator has left, and a delegate's delegate is held to
        the lowest limit down the chain. Raises OverBudget when nothing is left."""
        limit = self.budget_of(run) or {}
        spent = dict(self.spent(run), seconds=self.worked(run))
        if run.get("team"):  # in a team's job, time is held in reserve too, so parallel helpers split it
            spent["seconds"] += self.time_reserved(run)
        left = {k: limit[k] - spent[k] for k in ("usd", "tokens", "seconds") if k in limit}
        empty = [k for k, v in left.items() if v <= 0]
        if empty:
            raise OverBudget(f"nothing is left of run {run['runId']}'s {' or '.join(empty)} to delegate")
        budget = {}
        for k in ("usd", "tokens", "seconds"):
            figures = [x for x in (passport["budget"].get(k), left.get(k)) if x is not None]
            if figures:
                budget[k] = min(figures) if k == "tokens" else round(min(figures), 6 if k == "usd" else 3)
        return budget

    def time_reserved(self, run):
        """The seconds run's open delegates hold and haven't worked yet: what each was
        delegated less what it has worked (its work is already counted in run's)."""
        held = 0
        for child_id in run.get("delegations", []):
            child = self.load(child_id)
            if child["status"] not in TERMINAL and "seconds" in (child.get("budget") or {}):
                held += max(child["budget"]["seconds"] - self.worked(child), 0)
        return held

    def over_run_budget(self, run):
        """Why run is over its budget, or None."""
        if not run.get("budget"):
            return None
        over = over_cost(self.spent(run), run["budget"])
        if over and run.get("delegations"):  # what a delegate holds counts too, though it may not be spent
            over = over.replace("spent", "spent or reserved for its delegates", 1)
        limit = run["budget"].get("seconds")
        if not over and limit is not None and self.worked(run) > limit:
            over = f"worked {seconds(self.worked(run))} seconds, over its budget of {seconds(limit)}"
        return f"{over} ({self.whose_budget(run)})" if over else None

    def overran(self, run, cost, cap=None, held=True):
        """Why a call that failed is over its step's cap, by the cost it reported, or took its
        run over its own budget, if it is held to that, or None. A cost that is unknown (None)
        counts for nothing here."""
        over = over_cost(cost or {}, cap or {})
        if over:
            return f"it {over}"
        over = self.over_run_budget(run) if held else None
        return f"its run {over}" if over else None

    # The review queue

    def item_path(self, item_id):
        """The queue file of the item item_id. Only a whole ID names one: a file in the queue can
        say its ID is anything, such as a path to a run's record."""
        if not isinstance(item_id, str) or not check_audit.DIGEST.fullmatch(item_id):
            raise ItemUnreadable(f"{item_id!r} isn't an item ID")
        return self.queue_dir / f"{item_id.split(':', 1)[1]}.json"

    @staticmethod
    def read_item(path):
        """The queue file at path, read as JSON. Others can write the queue folder, so what
        isn't a regular file is refused, not waited on (check_audit.read_regular)."""
        return json.loads(check_audit.read_regular(path))

    @classmethod
    def named_item(cls, path):
        """The item in the queue file at path: only one that says it is the item its file is
        named for (check_audit.misnamed)."""
        item = cls.read_item(path)
        if (problem := check_audit.misnamed(item, path)) is not None:
            raise ItemUnreadable(problem)
        return item

    @staticmethod
    def waiting_item(run):
        """The open queue item for what run waits on, its pending approval or escalation: what
        pause writes, and what an item in the queue is held to (changed)."""
        pending = run["pending"]
        if pending["kind"] == "approval":
            source = {"runId": run["runId"], "step": pending["step"]}
            present = {k: pending[k] for k in ("actions", "rules", "values")}
        else:
            source = {"runId": run["runId"], "ask": pending["ask"]}
            present = {"question": pending["question"], "values": pending["values"]}
        return {"id": pending["id"], "kind": pending["kind"], "source": source, "agent": run.get("agent"),
                "present": present, "createdAt": pending["createdAt"], "expiresAt": pending["expiresAt"],
                "status": "open", "answer": None}

    def pause(self, run, pending):
        """Put the run in input_required on pending, which expires in seven days, and put it
        in the review queue. The run record is saved first: it is the source of truth."""
        created = self.clock()
        pending.update(createdAt=stamp(created), expiresAt=stamp(created + EXPIRY))
        run.update(status="input_required", pending=pending)
        self.leave_unanswered(run, pending)
        self.save(run)
        self.write(self.item_path(pending["id"]), self.waiting_item(run))
        self.cancel_requested(run)  # a stop that landed as it paused cancels it now, closing the item

    @staticmethod
    def leave_unanswered(run, pending):
        """Keep in run's record that no person has answered pending, until answer() says one did.
        A step rolled back and run again can ask under the same ID, and this is what tells its
        new ask, once that is cancelled or expires, from the one a person answered (given)."""
        if pending.get("id") and pending["id"] not in Engine.unanswered(run):
            run["unanswered"].append(pending["id"])

    @staticmethod
    def unanswered(run):
        """The run's list of what it asked that no person has answered since. A run from before
        runs kept one starts with what its steps' earlier attempts were approved for, unless the
        step now holds that approval: whether it was asked again since can't be told, so that
        approval settles nothing. A new answer does, or the run's being cancelled or expiring."""
        if "unanswered" not in run:
            held, past = set(), set()
            for step in run["steps"].values():
                for n, state in enumerate(Engine.attempts(step)):
                    approval = state.get("approval")
                    if isinstance(approval, dict) and isinstance(approval.get("id"), str):
                        (past if n else held).add(approval["id"])
            run["unanswered"] = sorted(past - held)
        return run["unanswered"]

    @staticmethod
    def attempts(step):
        """A step's state, then each earlier attempt at it, the latest first. A part that isn't
        what the engine writes, as in a record edited by hand, keeps its place, as an attempt whose
        approval can't be read."""
        history = step.get("history", []) if isinstance(step, dict) else []
        found = [step, *(reversed(history) if isinstance(history, list) else [history])]
        return [state if isinstance(state, dict) else {"approval": "unreadable"} for state in found]

    @contextlib.contextmanager
    def queue_locked(self):
        """Hold the lock on queue/.lock. Failing to take it, such as a folder that can't be
        written or a Windows lock that gave up waiting, is an EngineError naming the file. A
        lock that is a symbolic link is refused, since opening it could create another file. So
        is one that is another file too, by a hard link: were that the audit log, whose lock is
        taken while this one is held, this would wait on itself forever. The log is also told by
        what it is, since a link can be gone again by the time its count is read."""
        path = self.queue_dir / ".lock"

        def opener(name, flags):
            fd = os.open(name, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0), 0o666)
            found = os.fstat(fd)  # Windows has neither flag above
            log = os.stat(self.audit_path) if self.audit_path.exists() else None
            if not stat.S_ISREG(found.st_mode) or found.st_nlink > 1 or (log and os.path.samestat(found, log)):
                os.close(fd)
                raise OSError("it isn't a file of its own; remove it, and the queue makes a new one")
            return fd

        with contextlib.ExitStack() as stack:
            try:
                stack.enter_context(check_audit.locked(stack.enter_context(open(path, "a+b", opener=opener))))
            except OSError as e:
                raise EngineError(f"queue lock {path}: {e}") from None
            yield

    def new_item(self, kind, source, present, agent, audit):
        """Put a new item of kind in the queue, one that no run waits on, and return it. Its ID
        is the digest of its kind, source, presentation and creation time, so an item edited
        later no longer gives its own ID. The time is to the second, so the same request
        made twice in one second would get one ID and its item would overwrite the first,
        an answered one included. Instead it takes the next second no item holds, so each
        request keeps an item of its own, and its createdAt runs one second ahead of the
        clock for each earlier same request made in that second. audit(item_id) writes the
        entry naming the item, before the item, so the log never falls behind the queue. A
        lock on queue/.lock is held while it picks the second and writes the entry and the
        item, so two processes can't take the same second. present must be a JSON object:
        what a person needs to judge the item."""
        if not isinstance(present, dict):
            raise EngineError(f"a {kind} item presents what a person needs to judge it, as an object, "
                              f"not {type(present).__name__}")
        with self.queue_locked():
            at = self.clock().replace(microsecond=0)
            while True:
                created = stamp(at)
                item_id = check_audit.digest({"kind": kind, "source": source, "present": present,
                                              "createdAt": created})
                if not self.item_path(item_id).exists():
                    break
                at += timedelta(seconds=1)
            audit(item_id)
            item = {"id": item_id, "kind": kind, "source": source, "agent": agent, "present": present,
                    "createdAt": created, "expiresAt": None, "status": "open", "answer": None}
            self.write(self.item_path(item_id), item)
        return item

    def drift(self, agent, result, present, finding="drift"):
        """Put what the trust evaluation found in the review queue. agent is {passport,
        version, sha256}, result the id of the results.jsonl entry that records the runs, and
        present what a person needs to judge it. finding is drift (the agent's runs fell below
        its baseline, which holds promotion until a person answers), or a flag that doesn't
        hold it: unconfirmed-miss (a critical case missed once), cost (a run cost more than
        twice its baseline's per case) or not-run (the eval didn't answer every case; the
        trust evaluation holds promotion after several in a row). None expires."""
        if finding not in FINDINGS:
            raise EngineError(f"a trust evaluation finds one of {', '.join(FINDINGS)}, not {finding!r}")
        source = {"passport": agent["passport"], "version": agent["version"], "result": result, "finding": finding}
        return self.new_item("drift", source, present, agent, lambda item_id: self.append_audit(
            {"kind": "drift" if finding == "drift" else "eval.flagged", "agent": agent, "item": item_id,
             "result": result, "finding": finding}))

    def team_request(self, team, config, use, tenant, present):
        """Ask a person to approve team's use for tenant on configuration config, through the
        queue. present names the owner, the approvers, the use, the limits, the evidence and
        the review for the person to judge. It doesn't expire: a change to the configuration voids it."""
        if not all(isinstance(v, str) and v.strip() for v in (use, tenant)):
            raise EngineError("a team's approval names the use it covers and its tenant")
        source = {"team": team["team"], "version": team["version"], "config": config, "use": use, "tenant": tenant}
        return self.new_item("team", source, present, None, lambda item_id: self.append_anchored(
            {"kind": "team.requested", "team": config, "item": item_id}))

    def quality_request(self, quality, config, use, present):
        """Ask an adopter to accept a quality evaluation's use on configuration config,
        through the queue (agents-hive's quality.py). present names the owner, the outcome,
        the use, the adopters, the evidence, the review and a plain report. It doesn't
        expire: a change to the configuration voids it."""
        if not isinstance(use, str) or not use.strip():
            raise EngineError("a quality acceptance names the use it covers")
        source = {"quality": quality["quality"], "version": quality["version"], "config": config, "use": use}
        return self.new_item("quality", source, present, None, lambda item_id: self.append_anchored(
            {"kind": "quality.requested", "quality": config, "item": item_id}))

    def package_request(self, package, config, use, scope, audience, present):
        """Ask a person to approve a package's use for an audience on configuration config,
        through the queue (plugins-hive's package_approval.py). present names the owner, the
        target, the components, the access it needs, what enforces the audience, the evidence
        and the review. It doesn't expire: a change to the configuration voids it."""
        if not all(isinstance(v, str) and v.strip() for v in (use, scope, audience)):
            raise EngineError("a package's approval names the use it covers, its scope and its audience")
        source = {"package": package["name"], "version": package["version"], "config": config, "use": use,
                  "scope": scope, "audience": audience}
        return self.new_item("package", source, present, None, lambda item_id: self.append_anchored(
            {"kind": "package.requested", "package": config, "item": item_id}))

    def package_revoke(self, config, record, by=None, via="cli"):
        """Record a person's revocation of the package release on configuration config. record
        is the digest of the release record that keeps the reason; the log never holds it.
        Revoking stops new use and touches nothing installed or connected."""
        outside_runs()
        by = actor_id(by or self.actor)
        self.append_anchored({"kind": "package.revoked", "package": config, "record": record, "by": by, "via": via})
        self.log(f"revoke package {config}")
        return by

    def read_log(self):
        """The audit log, read live, for showing the queue (LogRead). It never raises, and an
        unreadable log gives no entries: what decides reads the log itself, and holds on it."""
        try:
            entries, problems = check_audit.chained_entries(self.audit_path)
        except Exception:  # noqa: BLE001 - showing the queue mustn't stop at the log
            entries, problems = None, []
        trouble = "there's no readable audit log" if entries is None else \
            f"the audit log fails its check ({problems[0]})" if problems else None
        return LogRead(entries or [], frozenset(e["item"] for e in entries or [] if e.get("kind") in REQUESTED
                                                and isinstance(e.get("item"), str)), trouble)

    @classmethod
    def unasked(cls, item, log):
        """What a person is told of an open item that waits on no run when log (read_log()) has
        no request for it, or None. The engine logs each request before it writes the item, so
        one the log doesn't name may have been put in the queue by anyone, and no gate counts an
        approval of it. It is a warning, not a refusal: an item from before the log was archived
        isn't named either. A log that is missing or broken is what a person has to look at first."""
        if malformed(item) is not None or item["status"] != "open" or item["kind"] in ("approval", "escalation") \
                or cls.edited(item) is not None:
            return None
        if item["id"] in log.asked:
            return None
        if log.trouble is not None:
            return (f"{log.trouble}, so whether anyone asked for this item can't be told: have a person look at the log "
                    "with knowledge-hive's check_audit.py before you answer")
        return ("the audit log has no request for this item, so nothing shows that anyone asked for it, and approving "
                "it opens nothing: find out who asked before you answer")

    def revocations(self, log=None):
        """{configuration: its latest package.revoked entry} from the unbroken part of the audit
        log, read live, for showing the queue (#542). The log is the source of truth held()
        reads; a package item presents a revocation only as it stood when it was asked. Only
        for showing. log is the log when the caller has read it (read_log())."""
        return {e["package"]: e for e in (self.read_log() if log is None else log).entries
                if e.get("kind") == "package.revoked" and isinstance(e.get("package"), str)}

    @staticmethod
    def revocation(item, revoked):
        """What the audit log says about the open package item item's configuration, from
        revoked (revocations()), as a sentence, or None. A revocation is of a release for one
        use, scope and audience, and the log names only the configuration, so it says which
        command tells whether it holds this one."""
        source = item.get("source") if isinstance(item, dict) else None
        if not isinstance(source, dict) or item.get("kind") != "package" or item.get("status") != "open":
            return None
        entry = revoked.get(source.get("config")) if isinstance(source.get("config"), str) else None
        if entry is None:
            return None
        by, at, seq = (json.dumps(entry.get(k)) for k in ("by", "at", "seq"))  # #558: log values, escaped
        return (f"the audit log records that {by} revoked a release of this configuration at {at} (entry {seq}), "
                "for one use, scope and audience, which may not be this request's: package_approval.py status "
                "says whether it holds this one, and a revoked one is never released, whatever the answer")

    def close_item(self, item_id, status, answer=None):
        """Settle the item's file, and return the item as written, or None if it has no file."""
        path = self.item_path(item_id)
        if not path.is_file():
            return None
        item = self.named_item(path)
        item.update(status=status, answer=answer)
        self.write(path, item)
        return item

    def close_for_run(self, item_id, status, answer=None):
        """close_item for an item whose run's record already holds the outcome. The record is the
        source of truth, so a queue file that can't be brought up to date with it is logged, and
        doesn't stop the run, or a cancel before it reaches the run's delegates."""
        try:
            problem = None if self.close_item(item_id, status, answer) else "it has no file of its own in the queue"
        except (OSError, ValueError, RecursionError) as err:
            problem = err
        if problem is not None:
            self.log(plain(f"queue item {item_id} couldn't be marked {status} ({problem}); its run's record has the "
                           "outcome"))

    def expire_if_due(self, run):
        """Fail the run if its approval or escalation has waited past its expiry. Returns
        whether it did."""
        pending = run.get("pending") or {}
        if run["status"] != "input_required" or not pending.get("expiresAt"):
            return False
        try:
            due = parse_time(pending["expiresAt"])
        except (TypeError, ValueError):  # #558: refused, not a crash; cancel doesn't read it
            raise ExpiryUnreadable(f"run {run['runId']}'s pending {pending.get('kind', 'item')} has an expiry time "
                                   f"that can't be read ({pending['expiresAt']!r}), so it can't be answered: fix "
                                   f"the run record, or cancel the run (run.py cancel {run['runId']})") from None
        if self.clock() < due:
            return False
        self.leave_unanswered(run, pending)
        run.update(status="failed", pending=None, error={
            "step": pending.get("step"), "message": f"the {pending['kind']} expired unanswered at {pending['expiresAt']}"})
        self.audit(run, "run.expired", step=pending.get("step"), item=pending["id"])
        self.save(run)
        self.close_for_run(pending["id"], "expired")
        self.log(f"expire {run['runId']} ({pending['kind']} unanswered since {pending['createdAt']})")
        return True

    def settle(self, path, item):
        """Bring an open item, read from the queue file path, up to date with its run, the
        source of truth: expire it when it is due, and close it if the run answered it some
        other way, such as by a cancel."""
        if item["status"] != "open" or item["kind"] in ("drift", "team", "quality", "package"):
            return item
        if self.item_path(item["id"]).name != path.name:  # closing it would write another item's file
            raise ValueError("its ID isn't the one its file is named for")
        run_id = item["source"]["runId"]
        if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id):  # a path elsewhere, say
            raise ValueError("its source names no run")
        run = self.run_of(item)
        if run is None:
            return item
        if (run.get("pending") or {}).get("id") == item["id"]:
            if self.expire_if_due(run):
                item.update(status="expired")
                return self.keep_up(item, ("expired", None), item)
            return item
        outcome = self.outcome(run, item)
        if outcome[0] == "open":
            return item
        return self.keep_up(item, outcome, self.close_item(item["id"], *outcome))

    def run_of(self, item):
        """The record of the run that asked item, an approval or an escalation, or None without one."""
        path = self.record_path(item["source"]["runId"])
        if not path.is_file():
            return None
        run = json.loads(path.read_text())
        if run["runId"] != item["source"]["runId"]:  # what follows would act on the run the record names
            raise ValueError("its run's record is another run's")
        return run

    def outcome(self, run, item):
        """The status and answer run's record gives item: open while the run waits on it, or when
        the record holds no end to it."""
        if (run.get("pending") or {}).get("id") == item["id"]:
            return "open", None
        listed = "unanswered" in run  # before given() adds the list to a run from before runs kept one
        if given := self.given(run, item):
            return "answered", given
        # A cancel ends only what the run asked and nobody answered: any other item may be made up,
        # or have an answer the record lost.
        if run["status"] == "cancelled" and (not listed or item["id"] in run["unanswered"]):
            return "answered", self.cancelled(run)
        if run["status"] == "failed" and "expired unanswered" in (run.get("error") or {}).get("message", ""):
            return "expired", None
        return "open", None

    @staticmethod
    def cancelled(run):
        """The answer a cancelled run gives what it was waiting on: who cancelled it, when, and
        the run the stop started from. A run cancelled before its record kept them names nobody."""
        error = run["error"] if isinstance(run.get("error"), dict) else {}
        return {"decision": "cancelled", "by": error.get("by"), "at": error.get("at") or run.get("updatedAt"),
                "root": error.get("stoppedWith") or run["runId"]}

    def keep_up(self, item, outcome, written):
        """Read item's run again after its file was written with outcome, and write what the run
        says now until the two agree. Its owner may have gone on meanwhile, to ask again under the
        same ID and have that ask end, and an old outcome written last would hide the new one. The
        owner writes its record before the file, so whoever writes last has seen the last record.
        Returns the item as written, or item if it has no file (written is None)."""
        while written is not None:
            run = self.run_of(item)
            latest = outcome if run is None else self.outcome(run, item)
            if latest == outcome:
                break
            outcome = latest
            if outcome[0] == "open" and (run.get("pending") or {}).get("id") == item["id"]:
                written = self.waiting_item(run)
                self.write(self.item_path(item["id"]), written)
            else:
                written = self.close_item(item["id"], *outcome)
        return written or item

    def put_back(self, run):
        """Put what run waits on in the queue as its record has it, when the queue doesn't: the
        process can stop between the two writes of pause, or the file can be lost or damaged."""
        pending = run["pending"]
        try:
            path, item = self.item_path(pending["id"]), self.waiting_item(run)
            try:
                if json.dumps(self.read_item(path), sort_keys=True) == json.dumps(item, sort_keys=True):  # as changed
                    return
            except (OSError, ValueError, RecursionError):  # missing or damaged: the record has it whole
                pass
            self.write(path, item)
            self.keep_up(item, ("open", None), item)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as err:
            self.log(plain(f"what run {run['runId']} waits on couldn't be put back in the queue "
                           f"({type(err).__name__}: {err})"))
        else:
            self.log(f"put {pending['id']} back in the queue, as its run's record has it")

    @staticmethod
    def given(run, item):
        """The answer run's record holds to item, or None. A step can be asked about more than
        once, as when it is amended or rolled back, so its earlier approvals are looked at too:
        an item whose file couldn't be updated when it was answered is still settled by its own.
        One asked again since, under the same ID, and not answered then has none. When a later
        approval can't be read, it may be the item's own and a denial, so an earlier one doesn't
        settle the item: that is a ValueError."""
        kept = [run.get("answers", {}).get(item["source"].get("ask"))]
        for state in Engine.attempts(run["steps"].get(item["source"].get("step"), {})):
            earlier = state.get("earlierApprovals", [])
            earlier = reversed(earlier) if isinstance(earlier, list) else [None]
            kept += [state.get("approval"), *("unreadable" if a is None else a for a in earlier)]  # never written as null
        if item["id"] in Engine.unanswered(run):
            return None
        unread = False
        for answer in kept:  # the latest first
            if answer is None:
                continue
            if not isinstance(answer, dict) or not isinstance(answer.get("id"), str) \
                    or not check_audit.DIGEST.fullmatch(answer["id"]):
                unread = True
            elif answer["id"] == item["id"]:
                if unread:
                    raise ValueError("its run's record holds a later approval that can't be read")
                return answer
        return None

    def settled(self, path, item):
        """settle(path, item) for what decides on the item, or shows it alone. A run record or an item it can't
        make sense of is refused with the file's name, and never a crash."""
        try:
            return self.settle(path, item)
        except OSError as err:  # a folder that can't be written, say: the error names the path
            raise ItemUnreadable(f"queue file {plain(path.name)} can't be brought up to date with its run: "
                                 f"{err}") from None
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError) as err:
            why = err if type(err) in (ValueError, ItemUnreadable) else type(err).__name__
            raise ItemUnreadable(f"queue file {plain(path.name)} can't be brought up to date with its run "
                                 f"({why}): fix the file, or its run's record") from None

    def items(self, status="open"):
        """The queue's items with status (all of them for None), oldest first, each brought
        up to date with its run. Raises ItemUnreadable at a file that isn't an item."""
        found = []
        for path in sorted(self.queue_dir.glob("*.json")):
            try:
                item = self.named_item(path)
                # A status that isn't text is no reason to stop: the audit log's answer decides (#549).
                if not all(k in item for k in ("kind", "status")) or not isinstance(item.get("createdAt"), str):
                    raise ValueError("it has no kind or status, or no createdAt as text")
                if item["status"] == "open" and item["kind"] not in tuple(ITEM_SOURCE):
                    raise ValueError("it is open, and its kind isn't one the queue knows")
                if item["kind"] in ("approval", "escalation") and (
                        not isinstance(item.get("source"), dict) or not isinstance(item["source"].get("runId"), str)):
                    raise ValueError("its source names no run")
            except (OSError, ValueError, RecursionError) as err:  # a folder, no permission, or nested too deep
                err = err if isinstance(err, ValueError) else type(err).__name__
                raise ItemUnreadable(f"queue file {plain(path.name)} can't be read as an item ({err}), and it may hold a "
                                     f"denial: {CAUTION}") from None
            item = self.settled(path, item)
            if status is None or item["status"] == status:
                found.append(item)
        return sorted(found, key=lambda i: i["createdAt"])

    def readable_items(self, status="open"):
        """The queue as a person reads it: (items, unreadable). Like items(), but a file that
        can't be read as an item, such as invalid JSON or one missing its status, doesn't stop
        the rest: it goes in unreadable, as {file, problem}, for the caller to show. Only for
        showing the queue; what decides on items (held(), approvals) reads items(), which
        stops at such a file, so a corrupt answer is never read as a missing one."""
        found, unreadable = [], []
        for path in sorted(self.queue_dir.glob("*.json")):
            try:
                item = self.named_item(path)
                if not all(isinstance(item.get(k), str) for k in ("kind", "status", "createdAt")):
                    raise ValueError("it has no kind, status or createdAt as text")
                item = self.settle(path, item)
            except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError, ExpiryUnreadable) as err:
                problem = str(err) if isinstance(err, (ValueError, EngineError)) else f"{type(err).__name__}: {err}"
                unreadable.append({"file": path.name, "problem": problem})
                continue
            if status is None or item["status"] == status:
                found.append(item)
        return sorted(found, key=lambda i: i["createdAt"]), unreadable

    def item(self, ref):
        """The item whose ID is ref: in full, or the start of its hex digits (8 at least)."""
        hexes = ref.split(":", 1)[1] if ref.startswith("sha256:") else ref
        if not re.fullmatch(r"[0-9a-f]{8,64}", hexes):
            raise EngineError(f"{ref!r} isn't an item ID: give sha256:<hex>, or its first 8 or more hex digits")
        paths = sorted(self.queue_dir.glob(f"{hexes}*.json"))
        if len(paths) != 1:
            raise EngineError(f"no item {ref} in the queue" if not paths else f"{ref} names more than one item")
        try:
            item = self.named_item(paths[0])
        except ItemUnreadable as err:
            raise ItemUnreadable(f"queue file {paths[0].name} isn't a queue item: {err}. {CAUTION.capitalize()}") from None
        except ValueError as err:
            raise EngineError(f"queue file {paths[0].name} isn't valid JSON: {err}") from None
        except (OSError, RecursionError) as err:
            raise EngineError(f"queue file {paths[0].name} can't be read ({type(err).__name__})") from None
        return self.settled(paths[0], item) if malformed(item) is None else item  # show prints a malformed one as it is

    def answer_item(self, ref, decision, by=None, reason=None, text=None, via="cli", direction=None,
                    sign=None):
        """Answer the queue item ref. decision is approved or denied for an approval or
        drift, and answered (with text) for an escalation. An approval in an open run can
        carry direction (see answer). A team, quality or drift item that presents its approvers
        takes an answer from no one else (refuse_unnamed). sign takes what the answer's
        signature must cover and returns the signature (signed_answers.py), and an item that
        needs proof of who answers it takes no answer without one."""
        outside_runs()
        item = self.item(ref)
        if (problem := malformed(item)) is not None:
            raise EngineError(f"item {item.get('id', ref)} is malformed ({problem}), so it can't be answered "
                              f"here: {self.advice_for(item, ref)}")
        if item["status"] != "open":
            raise EngineError(f"item {item['id']} is {item['status']}; only an open item can be answered"
                              + self.stale(item))
        kind = item["kind"]
        if sign is not None and f"{kind}.answered" not in check_audit.VERIFIABLE:
            raise EngineError(f"an answer to {kind} isn't signed; answer it without a key")
        if kind not in ("drift", "team", "quality", "package"):
            self.genuine(item, ref, whole=False)
            return self.answer(item["source"]["runId"], decision, by, reason, item["id"], via, text, direction)
        if decision not in ("approved", "denied"):
            raise EngineError(f"{kind} is answered with approve or deny")
        if direction is not None:
            raise EngineError(f"{kind} has no run to steer, so it takes no direction")
        by, reason = actor_id(by or self.actor), self.reason_for(decision, reason)
        self.genuine(item, ref, whole=sign is not None)
        if kind != "package" and "approval" in item["present"]:  # one asked before approvers were named has none
            self.refuse_unnamed(item, decision, by, via, signing=sign is not None)
        verified = self.signed(item, decision, by, reason, via, sign) if sign is not None else None
        answer = {"decision": decision, "by": by, "at": now(), "via": via, **({"reason": reason} if reason else {}),
                  **({"verified": verified} if verified else {})}
        proof = check_audit.logged_proof(verified)
        if kind == "drift":
            self.append_audit({"kind": "drift.answered", "agent": self.agent_asked_about(item), "item": item["id"],
                               "decision": decision, "by": by, "via": via}, verified=proof)
        else:
            self.append_anchored({"kind": f"{kind}.answered", kind: item["source"]["config"], "item": item["id"],
                                  "decision": decision, "by": by, "via": via}, verified=proof)
        closed = self.close_item(item["id"], "answered", answer)
        what = item["source"].get("finding", "drift") if kind == "drift" else f"{kind} {item['source'][kind]}"
        self.log(plain(f"{'approve' if decision == 'approved' else 'deny'} {what} {item['id']}"))
        return closed or dict(item, status="answered", answer=answer)

    @staticmethod
    def edited(item):
        """What a person is told of an item that waits on no run and isn't as the engine wrote
        it, or None (changed is this for every kind). Its ID is a digest of what it asks and
        presents, so when it no longer gives it, what it says isn't what was asked, and a
        signature covers only the ID. The ID leaves out the other fields, so those are held to
        what new_item writes: no more of them, the agent the source names and nothing else in
        it, and no expiry, or answer while it is open. One digest in the agent put for another
        isn't seen here: an answer's entry takes the agent from the audit log."""
        if not isinstance(item, dict) or item.get("kind") not in ("drift", "team", "quality", "package"):
            return None
        if not check_audit.intact(item):
            what = "its contents no longer give its ID"
        elif extra := sorted(set(item) - ITEM_WRITTEN):
            what = f"it has fields the queue doesn't write ({', '.join(map(ascii, extra))})"
        elif item.get("expiresAt") is not None:
            what = "it has an expiry, which the queue never gives it"
        elif item.get("status") == "open" and item.get("answer") is not None:
            what = "it is open and has an answer"
        else:
            agent, source = item.get("agent"), item.get("source")
            if item["kind"] != "drift":
                same = agent is None
            else:
                same = check_audit.passport_ref(agent) and isinstance(source, dict) and all(
                    agent[k] == source.get(k) for k in ("passport", "version"))
            if same:
                return None
            what = "its agent isn't the one it asks about, as the queue writes it"
        return f"{what}, so it was edited after it was written: don't go by what it says"

    def changed(self, item):
        """What a person is told, wherever the queue is shown, of an item that isn't as the
        engine wrote it, or None. An approval or an escalation is held to its run, the source
        of truth: answering it acts on what the run waits on, so an open one must say exactly
        that, in every field. One that isn't open is marked only while its run still waits on
        it, since the run no longer holds what a settled one asked. Any other kind is held to
        its ID (edited). It only reads, and never raises."""
        if not isinstance(item, dict) or item.get("kind") not in ("approval", "escalation"):
            return self.edited(item)
        is_open = item.get("status") == "open"
        run_id = item["source"].get("runId") if isinstance(item.get("source"), dict) else None
        if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id):
            return "it names no run, so nothing waits on it: don't go by what it says" if is_open else None
        try:
            run, waits = self.waited_on(item)
            # As text: to Python, true equals 1 and 1 equals 1.0, but a person reads them apart.
            same = waits and json.dumps(self.waiting_item(run), sort_keys=True) == json.dumps(item, sort_keys=True)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            return ("its run's record can't be read, so what it says can't be checked: don't go by it"
                    if is_open else None)
        if waits:
            return None if same else ("it doesn't say what its run waits on, so it was edited after it was written: "
                                      "don't go by what it says")
        return "its run isn't waiting on it, so an answer to it does nothing: don't go by what it says" if is_open else None

    def waited_on(self, item):
        """The run record a well-formed approval or escalation item names, and whether that run
        waits on it. Raises when the record can't be read or made sense of."""
        run_id = item["source"]["runId"]
        run = json.loads(self.record_path(run_id).read_text())
        return run, run["runId"] == run_id and (run["pending"] or {}).get("id") == item.get("id")

    def genuine(self, item, ref, whole):
        """Refuse an answer to item, the one ref names, unless it still says what was
        asked. The queue folder can be written by those an answer is meant to stop: they could
        show a person one request and have them answer another. whole, for a signed answer,
        takes nothing short of the whole ID: another item can be made that starts the same."""
        if (note := self.changed(item)) is not None:
            raise EngineError(f"item {item['id']} can't be answered: {note}. What to do: {self.advice_for(item, ref)}")
        hexes = ref.split(":", 1)[-1]
        if whole and len(hexes) != 64:
            raise EngineError(f"{ref} is the start of an ID, and another item can be made to start the same: to sign, "
                              "give the whole ID of the item you read, as review_queue.py show prints it")

    def advice_for(self, item, ref):
        """What a person can do about the item ref names, which is malformed or was edited."""
        drift = item.get("kind") == "drift"
        if malformed(item) is not None and (not drift or check_audit.intact(item)):
            return advice(item)
        if item["kind"] in ("approval", "escalation"):
            try:
                waits = self.waited_on(item)[1]
            except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
                waits = False
            return advice(item) if waits else (f"see what its run waits on, if anything, with run.py status "
                                               f"{item['source']['runId']}, and answer that; removing this file drops "
                                               "nothing, since a run holds what it waits on")
        # An edited ID could name another item, so the log is asked only about the one ref names.
        named = isinstance(item.get("id"), str) and item["id"].split(":", 1)[-1].startswith(ref.split(":", 1)[-1])
        return edited_advice(item, self.drift_entry(item) if drift and named else None)

    def agent_asked_about(self, item):
        """The agent a drift item is about, for its answer's entry: as the audit log named it
        when it was asked, since the item's own copy isn't covered by its ID. An item the log
        doesn't name keeps its own, and its answer counts for nothing anyway."""
        entry = self.drift_entry(item)
        return item["agent"] if entry is None else entry["agent"]

    def drift_entry(self, item):
        """The audit log's first entry that asks about the drift item item, or None."""
        entries, _ = check_audit.chained_entries(self.audit_path)
        return next((e for e in entries or [] if e.get("item") == item["id"]
                     and e.get("kind") in ("drift", "eval.flagged") and "agent" in e), None)

    def signed(self, item, decision, by, reason, via, sign):
        """An answer's proof of who gave it, {method, key, signature}, from the signature sign
        makes. The person is told what they sign, from the same item that was just checked
        (genuine). The proof is checked before anything is recorded, and one that falls short
        is refused when the item needs it."""
        self.log(f"signing {decision} of {item['kind']} {item['id']}: {json.dumps(item['source'])}")
        try:
            msg = signed_answers.message(item["id"], decision, by, reason)
            signature = sign(msg)
        except signed_answers.SignatureError as err:  # nobody answered: a cancelled touch, say
            raise EngineError(f"nothing was signed, so {item['id']} isn't answered: {err}") from None
        asks = item["present"].get("approval")
        try:
            verified = signed_answers.verify(msg, signature, by, self.approvers)
            short = None if asks is None else check_audit.refusal(asks, by, verified["method"])
            problem = short and signed_answers.weak(verified["method"])
        except signed_answers.SignatureError as err:
            verified, short, problem = None, check_audit.refusal(asks, by), str(err)
        if short is not None and asks is not None:
            self.refused(item, decision, by, via, short, problem)
        if verified is None:
            raise EngineError(f"{item['id']} isn't answered: {problem}. It takes an answer without a key")
        if self.item(item["id"])["status"] != "open":  # a person can take a while to touch a key
            raise EngineError(f"item {item['id']} was answered or closed while you signed; only an open item can be "
                              "answered")
        return verified

    def refuse_unnamed(self, item, decision, by, via, signing=False):
        """Refuse an answer to item, an approval or a denial, unless what it presents under
        approval ({approvers, identity}) lets by give it: log answer.refused, which answers
        nothing, and raise. The item stays open for the right person. The list is the item's
        own, covered by its ID; the check of the use (team.py, quality.py, trust_eval.py)
        reads the definition's, and is the one that decides. An answer about to be signed
        (signing) is judged on its proof next, by signed."""
        why = check_audit.refusal(item["present"]["approval"], by)
        if why is None or (signing and why == "not-verified"):
            return
        self.refused(item, decision, by, via, why, "it isn't signed. Answer it with review_queue.py and --key")

    def refused(self, item, decision, by, via, why, problem):
        """Log an answer to item that is refused, and raise: the item stays open."""
        self.append_audit({"kind": "answer.refused", "item": item["id"], "decision": decision, "by": by, "via": via,
                           "why": why})
        raise EngineError(f"refused: {by} isn't one of those who may answer {item['id']} (show lists them); it stays open, "
                          "and the audit log has the refusal" if why == "not-named" else
                          f"refused: {item['id']} needs proof of who answers it: {problem}. It stays open, and the "
                          "audit log has the refusal")

    def stale(self, item):
        """What to do about an approval or an escalation that isn't open, from its run, the
        source of truth, as a clause to add to the refusal: its run may still be waiting on it,
        when its status is stale (#551), or hold its outcome. It only reads, and never raises:
        "" for any other kind, a run ID that isn't one, or a run record it can't read, so the
        refusal stays a refusal."""
        run_id = (item.get("source") or {}).get("runId") if isinstance(item.get("source"), dict) else None
        if item.get("kind") not in ("approval", "escalation") or not isinstance(run_id, str) \
                or not RUN_ID.fullmatch(run_id):
            return ""
        try:
            run = json.loads(self.record_path(run_id).read_text())
        except (OSError, ValueError, RecursionError):  # RecursionError: a record nested past the parser's depth
            return ""
        pending = run.get("pending") if isinstance(run, dict) else None
        if not isinstance(pending, dict) or pending.get("id") != item.get("id"):
            return f"; its run already holds its outcome (run.py status {run_id})" if isinstance(run, dict) else ""
        try:
            expired = bool(pending.get("expiresAt")) and self.clock() >= parse_time(pending["expiresAt"])
        except (TypeError, ValueError):  # #558: not "still waiting": the run can't say when it stops waiting
            return (f", and its run's expiry time for it can't be read ({pending['expiresAt']!r}), so it can't be "
                    f"answered: fix the run record, or cancel the run (run.py cancel {run_id})")
        if expired:  # expire_if_due writes; a refusal only reads, so the run fails when it's next read
            return (f", and its run's wait on it ran out at {pending['expiresAt']}, so it can't be answered: the "
                    f"run fails as expired when it's next read (run.py status {run_id})")
        return f", but its run is still waiting on it, so its status is stale: {advice(dict(item, status='open'))}"

    @staticmethod
    def reason_for(decision, reason):
        if decision != "denied":
            return None
        if not isinstance(reason, str) or not reason.strip():
            raise EngineError("deny needs a reason")
        return reason

    # Commands on a run by its ID

    def resume(self, run_id):
        run = self.load(run_id)
        if (run["status"] not in TERMINAL and self.cancel_requested(run)) or self.expire_if_due(run):
            return run
        if run["status"] in TERMINAL:
            self.log(f"run {run['runId']} is already {run['status']}")
            return run
        if run["status"] == "input_required":  # resuming never answers an approval
            self.put_back(run)
            pending = run["pending"]
            what = f"approval of {pending['step']}" if pending.get("kind") != "escalation" \
                else f"an answer to {pending['ask']}"
            self.log(f"run {run['runId']} is waiting for {what}")
            return run
        self.log(f"resume {run['runId']} at {run['next']}")
        return self.execute(run)

    def answer(self, run_id, decision, by=None, reason=None, item_id=None, via="cli", text=None, direction=None):
        """Record a person's answer to what a run is waiting on. An approval is approved (the
        step runs) or denied (the run fails); an escalation is answered with text, which its
        open run's loop reads back from escalate. item_id, when given, must be the pending
        approval ID, so an answer only answers what was shown. Refused from inside a run.

        An approval in an open run can carry direction: what the person wants done, kept on
        the step's approval for the run's loop to give its model with the call's result. A
        denial with direction declines the step, which never runs, and the run carries on
        rather than failing. Direction approves nothing: each step the model asks for next
        is decided by the policy like any other. A planned run takes no model turn, so it
        refuses direction rather than ignore it."""
        outside_runs()
        run = self.load(run_id)
        if self.expire_if_due(run):
            raise EngineError(f"run {run['runId']} waited too long: {run['error']['message']}")
        if run["status"] not in TERMINAL and self.cancel_requested(run):  # a late answer revives nothing
            raise EngineError(f"run {run['runId']} was cancelled; there is nothing left to answer")
        pending = run.get("pending")
        if run["status"] != "input_required" or not pending:
            raise EngineError(f"run {run['runId']} isn't waiting for an answer (it is {run['status']})")
        if item_id is not None and item_id != pending.get("id"):
            raise EngineError(f"{item_id} isn't what run {run['runId']} is waiting on, which is "
                              f"{pending.get('id')}; an answer answers only what was shown")
        if via not in check_audit.VIA:
            raise EngineError(f"via must be one of {', '.join(check_audit.VIA)}")
        kind = pending.get("kind")
        if kind == "escalation":
            if decision != "answered" or not isinstance(text, str) or not text.strip():
                raise EngineError("an escalation is answered with text (review_queue.py answer ID --text ...)")
            if direction is not None:
                raise EngineError("an escalation's answer is its text; it takes no direction besides")
        elif decision not in ("approved", "denied"):
            raise EngineError(f"run {run['runId']} is waiting for an approval: approve or deny it")
        if direction is not None:
            if not isinstance(direction, str) or not direction.strip() or len(direction) > DIRECTION_MAX:
                raise EngineError(f"direction is text of 1 to {DIRECTION_MAX} characters")
            if not run.get("open"):
                raise EngineError(f"run {run['runId']} follows the {run['workflow']} plan, which takes no model "
                                  "turn to give direction to; approve or deny it without direction")
        reason = self.reason_for(decision, reason)
        by = actor_id(by or self.actor)
        record = {"decision": decision, "by": by, "at": now(), "via": via}
        if pending.get("id"):
            record["id"] = pending["id"]
        if reason:
            record["reason"] = reason
        if direction is not None:
            record["direction"] = direction
        run["pending"] = None
        run["unanswered"] = [i for i in self.unanswered(run) if i != pending.get("id")]
        if kind == "escalation":
            record["text"] = text
            run.setdefault("answers", {})[pending["ask"]] = record
            run["status"] = "working"
            self.audit(run, "escalation.answered", item=pending["id"], by=by, via=via)
            self.save(run)
            self.close_for_run(pending["id"], "answered", record)
            self.log(f"answer {pending['ask']}")
            return run
        sid = pending["step"]
        state = run["steps"][sid]
        if state.get("approval"):  # of what the step did before it was amended
            state.setdefault("earlierApprovals", []).append(state["approval"])
        state["approval"] = record
        self.audit(run, "approval.answered", step=sid, decision=decision, by=by, item=pending.get("id"), via=via,
                   direction=check_audit.digest(direction) if direction is not None else None)
        if decision == "denied" and direction is not None:  # declined: the run carries on without the step
            end_unrun(run["steps"][sid], "declined")
            run["status"] = "working"
            self.save(run)
            if pending.get("id"):
                self.close_for_run(pending["id"], "answered", record)
            self.log(f"decline {sid} (with direction)")
            return self.execute(run)
        if decision == "denied":
            self.log(f"deny  {sid}")
            run = self.end(run, "failed", error={"step": sid, "message": f"approval denied by {by}: {reason}"})
            if pending.get("id"):
                self.close_for_run(pending["id"], "answered", record)
            return run
        run["status"] = "working"
        self.save(run)  # the approval is durable before the step runs
        if pending.get("id"):
            self.close_for_run(pending["id"], "answered", record)
        self.log(f"approve {sid}")
        return self.execute(run)

    def approve(self, run_id, by=None, item_id=None, via="cli", direction=None):
        return self.answer(run_id, "approved", by, None, item_id, via, direction=direction)

    def deny(self, run_id, reason, by=None, item_id=None, via="cli", direction=None):
        return self.answer(run_id, "denied", by, reason, item_id, via, direction=direction)

    def cancel(self, run_id, by=None):
        """Cancel a run and every delegate down its tree: the whole job. A paused run is
        cancelled at once. A working one stops before its next step, turn or delegation, in
        whichever process runs it, or when it is resumed. Cancelling a delegate stops it and
        its own delegates, not its delegator. Asking again changes nothing already asked; a
        run whose job has ended with a delegate still open can be cancelled to stop it."""
        run = self.load(run_id)
        if run["status"] in TERMINAL and not any(r["status"] not in TERMINAL for r in self.walk(run)[1:]):
            raise EngineError(f"run {run['runId']} is already {run['status']}")
        by = actor_id(by or self.actor)
        request = {"by": by, "at": now(), "root": run["runId"]}
        if run["status"] not in TERMINAL:
            self.mark(run, request)
            run = self.settle_stop(self.load(run_id))
        else:
            self.log(f"run {run['runId']} is already {run['status']}; stopping its open delegates")
        self.propagate(run, request)
        return self.load(run_id)

    def stop_request(self, run_id):
        """The stop requested for run_id, {by, at, root}, or None."""
        path = self.cancel_path(run_id)
        if not path.is_file():
            return None
        request = json.loads(path.read_text())
        request.setdefault("root", run_id)  # a request written before stops reached delegates
        return request

    def mark(self, run, request):
        """Request a stop of run, once: a request already there is kept, so a second stop
        changes nothing. A file of its own, so a save of the record can't overwrite it."""
        path = self.cancel_path(run["runId"])
        if path.is_file():
            return False
        tmp = path.with_suffix(".cancel.tmp")
        tmp.write_text(json.dumps(request))
        os.replace(tmp, path)
        return True

    def settle_stop(self, run):
        """Act on run's stop where nothing else will: a paused run is cancelled at once, and a
        run that ended meanwhile has nothing left to stop. A working run stops at its next
        boundary in whichever process drives it."""
        if run["status"] in TERMINAL:
            self.cancel_path(run["runId"]).unlink(missing_ok=True)
            self.log(f"run {run['runId']} ended ({run['status']}) before the cancel")
        elif run["status"] == "input_required":
            self.cancel_requested(run)
        else:
            self.log(f"cancel requested; {run['runId']} stops before its next step")
        return run

    def children(self, run):
        """run's delegates whose records name run as their delegator: (child records, links
        refused). A link is refused when its run ID isn't one, its record is missing, or the
        record names another delegator, such as a run of another tenant's; a stop never
        follows it, and the job tree reports it."""
        found, refused = [], []
        for child_id in run.get("delegations", []):
            if not isinstance(child_id, str) or not RUN_ID.fullmatch(child_id):
                refused.append({"runId": child_id, "reason": "not a run ID"})
            elif not self.record_path(child_id).is_file():
                refused.append({"runId": child_id, "reason": "no record"})
            else:
                child = self.load(child_id)
                if (child.get("parent") or {}).get("runId") != run["runId"]:
                    refused.append({"runId": child_id, "reason": "its record names another delegator"})
                else:
                    found.append(child)
        return found, refused

    def walk(self, run):
        """run and every delegate down its tree, by links that agree both ways, run first."""
        out, seen, todo = [], set(), [run]
        while todo:
            r = todo.pop(0)
            if r["runId"] in seen:
                continue
            seen.add(r["runId"])
            out.append(r)
            todo.extend(self.children(r)[0])
        return out

    def propagate(self, run, request, seen=None):
        """Request the stop of each of run's delegates that hasn't ended, down the tree, each
        before its own delegates are read, so a delegate started meanwhile is caught by its
        own check of its delegator (start_delegate)."""
        seen = seen if seen is not None else {run["runId"]}
        for child in self.children(run)[0]:
            if child["runId"] in seen:
                continue
            seen.add(child["runId"])
            if child["status"] not in TERMINAL and self.mark(child, request):
                self.log(f"cancel requested; delegate {child['runId']} of {run['runId']} stops too")
                self.settle_stop(self.load(child["runId"]))
            self.propagate(self.load(child["runId"]), request, seen)

    def tree(self, run_id):
        """The job tree from run_id down, read from the run records alone: for each run its
        state (finished, failed, stopped, stopping, waiting or active), what it spent, the
        reserve it still holds as an open delegate, its unknown charges, the calls running in
        it and whether a stop can interrupt them, what needs doing next, and any link to a
        delegate refused because the two records disagree. The records stay the source of
        truth; this is a view of them."""
        return self.node(self.load(run_id), set())

    def node(self, run, seen):
        seen.add(run["runId"])
        kids, refused = self.children(run)
        status, stopping = run["status"], self.stop_request(run["runId"]) is not None
        if status in TERMINAL:
            state = {"completed": "finished", "failed": "failed", "cancelled": "stopped"}[status]
        elif stopping:
            state = "stopping"
        else:
            state = "waiting" if status == "input_required" else "active"
        unknown = self.unknown_charges(run)
        active = []
        if status not in TERMINAL:
            steps = {st["id"]: st for st in (run.get("plan") or {}).get("steps", [])}
            if not steps and not run.get("open"):
                try:
                    steps = {st["id"]: st for st in self.plan_of(run)[0]["steps"]}
                except EngineError:
                    steps = {}
            for sid, st in run["steps"].items():
                if st["status"] == "working":
                    step = steps.get(sid, {})
                    worker = self.workers.get(step.get("worker"))
                    active.append(dict(call=f"step {sid}", **cancellation(worker, step.get("budget", {}))))
            for tid, st in (run.get("turns") or {}).items():
                if st["status"] == "working":
                    active.append({"call": f"turn {tid}", "interruptible": False, "within": None})
        held = run.get("parent") and run.get("budget") and (status not in TERMINAL or unknown)
        if state == "stopping":
            nxt = "stops at its next step, turn or delegation; resume it if no process is driving it"
            if any(not c["interruptible"] for c in active):
                nxt += ", once its running call returns"
        elif state == "waiting":
            nxt = f"waiting on {run['pending']['id']}: answer it, or cancel the job"
        elif unknown:
            nxt = f"find out what {', '.join(unknown)} did and spent outside the system; the engine can't tell"
        else:
            nxt = None
        return {"runId": run["runId"], "workflow": run["workflow"], "agent": (run.get("agent") or {}).get("passport"),
                "status": status, "state": state, "spent": dict(run["cost"]),
                "reserved": dict(run["budget"]) if held else None, "unknown": unknown, "active": active,
                "next": nxt, "refused": refused,
                "children": [self.node(c, seen) for c in kids if c["runId"] not in seen]}

    def cancel_requested(self, run):
        """If the run's cancel has been requested, cancel it now and return True."""
        request = self.stop_request(run["runId"])
        if not request:
            return False
        pending = run.get("pending") or {}
        self.leave_unanswered(run, pending)
        run.update(status="cancelled", pending=None,
                   error={"step": run.get("next"), "message": f"cancelled by {request['by']}",
                          "by": request["by"], "at": request.get("at")})
        if request["root"] != run["runId"]:
            run["error"]["stoppedWith"] = request["root"]
        self.audit(run, "run.cancelled", step=run.get("next"), by=request["by"])
        self.save(run)
        if pending.get("id"):  # a cancel answers what the run was waiting on, so a late answer finds nothing
            self.close_for_run(pending["id"], "answered", self.cancelled(run))
        self.log(f"cancel {run['runId']}")
        return True


def describe(node, depth=0):
    """The job tree as lines of text, a run per line, delegates indented under it."""
    usd = node["spent"]["usd"]
    line = f"{'  ' * depth}{node['runId']} ({node['agent'] or node['workflow']}): {node['state']}, spent ${usd:.4f}"
    if node["reserved"]:
        line += f", holding ${node['reserved'].get('usd', 0):.4f} in reserve"
    if node["unknown"]:
        line += f"; unknown charges: {', '.join(node['unknown'])}"
    for call in node["active"]:
        within = "the engine ends it within " + seconds(call["within"]) + "s" if call["interruptible"] else (
            f"returns within {seconds(call['within'])}s on its own" if call["within"] else "can't be interrupted")
        line += f"; running {call['call']} ({within})"
    if node["next"]:
        line += f"; next: {node['next']}"
    lines = [line] + [f"{'  ' * (depth + 1)}refused link {r['runId']}: {r['reason']}" for r in node["refused"]]
    for child in node["children"]:
        lines += describe(child, depth + 1)
    return lines


def tally(node):
    """Totals for the job tree: runs in each state, the reserve still held, and every
    unknown charge, named by run."""
    totals = {"finished": 0, "failed": 0, "stopped": 0, "stopping": 0, "waiting": 0, "active": 0,
              "reserved": {"usd": 0.0, "tokens": 0}, "unknown": [], "refused": []}
    def add(n):
        totals[n["state"]] += 1
        for k in ("usd", "tokens"):
            totals["reserved"][k] += (n["reserved"] or {}).get(k, 0)
        totals["unknown"] += [f"{n['runId']} {u}" for u in n["unknown"]]
        totals["refused"] += [f"{n['runId']} -> {r['runId']}" for r in n["refused"]]
        for c in n["children"]:
            add(c)
    add(node)
    totals["reserved"]["usd"] = round(totals["reserved"]["usd"], 6)
    return totals


def report(run):
    print(json.dumps({k: run[k] for k in ("runId", "status", "pending", "result", "error", "cost")}, indent=2))
    if run["status"] == "completed":
        return 0
    return WAITING_EXIT if run["status"] == "input_required" else 1


def policy_arg(value):
    """--policy as a path from the repo root, the form an extends uses."""
    path = Path(value).expanduser().resolve()
    try:
        rel = path.relative_to(check_policy.REPO_ROOT).as_posix()
    except ValueError:
        rel = ""
    if not rel.startswith("hives/"):
        raise EngineError(f"--policy must be a policy in this repo, under hives/: {value}")
    return rel


def cmd_start(args, engine):
    policy = policy_arg(args.policy) if args.policy else None
    bad = [kv for kv in args.input if "=" not in kv]
    if bad:  # a plan that can't load is reported first
        load_plan(args.workflow, engine.workflows_dir, engine.workers, engine.contracts_dir,
                  load_policy(policy or CHARTER_POLICY))
        raise EngineError(f"--input must be KEY=VALUE: {', '.join(bad)}")
    inputs = dict(kv.split("=", 1) for kv in args.input)
    return report(engine.start(args.workflow, inputs, policy, args.crash_after, args.passport,
                               args.team, args.use, args.tenant))


def cmd_rollback(args, engine):
    answering_here()
    run = engine.rollback(args.run_id, args.to, args.by, args.reason)
    return 0 if run["status"] == "working" else report(run)


def cmd_tree(args, engine):
    node = engine.tree(args.run_id)
    totals = tally(node)
    if args.json:
        print(json.dumps({"tree": node, "totals": totals}, indent=2))
    else:
        print("\n".join(describe(node)))
        counts = ", ".join(f"{totals[k]} {k}" for k in ("finished", "failed", "stopped", "stopping", "waiting",
                                                         "active") if totals[k])
        line = f"totals: {counts}; ${totals['reserved']['usd']:.4f} still held in reserve"
        if totals["unknown"]:
            line += f"; unknown charges: {', '.join(totals['unknown'])}"
        if totals["refused"]:
            line += f"; refused links: {', '.join(totals['refused'])}"
        print(line)
    return 0 if not (totals["stopping"] or totals["waiting"] or totals["active"]) else 1


def cmd_status(args, engine):
    run = engine.load(args.run_id)
    engine.expire_if_due(run)
    requested = " (cancel requested)" if engine.cancel_path(run["runId"]).is_file() else ""
    print(f"{run['runId']}: {run['status']}{requested}, next: {run['next']}")
    return report(run)


COMMANDS = {
    "start": cmd_start,
    "resume": lambda args, engine: report(engine.resume(args.run_id)),
    "status": cmd_status,
    "approve": lambda args, engine: answering_here() or report(engine.approve(args.run_id, args.by, args.id)),
    "deny": lambda args, engine: answering_here() or report(engine.deny(args.run_id, args.reason, args.by, args.id)),
    "cancel": lambda args, engine: report(engine.cancel(args.run_id, args.by)),
    "tree": cmd_tree,
    "rollback": cmd_rollback,
}


def main():
    ap = argparse.ArgumentParser(description="Run a workflows-hive workflow with durable checkpoints.")
    ap.add_argument("--state-dir", default=str(DEFAULT_STATE_DIR), help="Where run records live")
    ap.add_argument("--workflows-dir", default=str(WORKFLOWS_DIR), help="Where plans live")
    ap.add_argument("--contracts-dir", default=str(CONTRACTS_DIR),
                    help="Where execution contracts live, to check step budgets against")
    ap.add_argument("--audit", metavar="PATH",
                    help="The audit log to append to (default: audit.jsonl beside --state-dir)")
    sub = ap.add_subparsers(dest="command", required=True)
    start = sub.add_parser("start", help="Start a new run")
    start.add_argument("workflow", help="Workflow name under workflows/")
    start.add_argument("--input", action="append", default=[], metavar="KEY=VALUE")
    start.add_argument("--policy", metavar="PATH",
                       help="Approval policy for the steps' actions (default: the Charter's; "
                            "a team's job runs under its lead's and no other)")
    start.add_argument("--passport", metavar="NAME",
                       help="Run under this agent's passport (agents-hive's passports/NAME)")
    start.add_argument("--team", metavar="NAME",
                       help="Lead this agent team's job (agents-hive's teams/NAME), once its use is approved")
    start.add_argument("--use", metavar="TEXT", help="With --team: the use the team's approval covers")
    start.add_argument("--tenant", metavar="ID", help="With --team: the tenant the team's approval covers")
    start.add_argument("--crash-after", metavar="STEP", help="Exit right after STEP checkpoints (to test resume)")
    for name, help_text in (("resume", "Resume a run from its next step"), ("status", "Show a run")):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("run_id")
    tree = sub.add_parser("tree", help="Show a run and every delegate down its tree: what finished, stopped "
                                       "or is still active, reserves held and unknown charges")
    tree.add_argument("run_id")
    tree.add_argument("--json", action="store_true", help="Print the tree and its totals as JSON")
    for name, help_text in (("approve", "Approve the step a run is waiting on, and continue"),
                            ("deny", "Deny the step a run is waiting on, which fails the run"),
                            ("cancel", "Cancel a run and its delegates: each now if it is paused, else "
                                       "before its next step")):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("run_id")
        p.add_argument("--by", metavar="ACTOR-ID",
                       help=f"Who {'cancelled' if name == 'cancel' else 'answered'}, as an opaque ID, "
                            "never a name or email (default: $WORKFLOWS_HIVE_ACTOR)")
        if name == "deny":
            p.add_argument("--reason", required=True, help="Why, recorded as the run's error")
        if name != "cancel":
            p.add_argument("--id", metavar="APPROVAL-ID",
                           help="The approval ID being answered (run.py status shows it); refused "
                                "if the run is waiting on anything else")
    rollback = sub.add_parser("rollback", help="Roll a completed or failed run back to an earlier step")
    rollback.add_argument("run_id")
    rollback.add_argument("--to", required=True, metavar="STEP", help="The step to roll back to; it stays done")
    rollback.add_argument("--reason", required=True, help="Why, kept in the run record")
    rollback.add_argument("--by", metavar="ACTOR-ID",
                          help="Who rolled it back, as an opaque ID (default: $WORKFLOWS_HIVE_ACTOR)")
    args = ap.parse_args()

    try:
        engine = Engine(args.state_dir, args.workflows_dir, args.contracts_dir, audit=args.audit,
                        actor=os.environ.get("WORKFLOWS_HIVE_ACTOR"))
        sys.exit(COMMANDS[args.command](args, engine))
    except EngineError as e:
        sys.exit(plain(str(e)))


if __name__ == "__main__":
    main()
