# The assurance loop: design note

Status: accepted (#124). It settles how every agent the House ships is held to what it
may do before any code is written, as the hosted Barry note
([`hives/agents-hive/design/hosted-barry.md`](../hives/agents-hive/design/hosted-barry.md))
did for hosting Barry. It ends with what it changes in the implementation issues on the
`P2.1 — assurance loop` milestone (epic #122). The reason for this work is in the factory
thesis ([`factory-thesis.md`](factory-thesis.md), "Defensive co-scaling").

## The problem

What an agent may do is written down today, but in four places, and nothing checks them
against each other or against what the agent actually did. Its execution contract
(agents-hive) grants permissions and a budget. Its Agent Card says how to reach it. The
approval policy (rules-hive) decides each action. Its model, prompt files and ceiling sit
in a deployment's config. A run record (workflows-hive) and the usage ledger
(knowledge-hive) record what happened, but either can be edited without a trace. Patricia's
eval chose her model and last ran on 2026-10-21. A paused run reaches a human one run at a
time. And a sub-agent gets whatever its harness hands it.

The fix is one document per agent that says what it is and what it may do, and four
controls that hold it there. Each builds on a part that already exists, so none starts
from nothing:

| Control | Builds on |
|---------|-----------|
| Passport | the execution contract, the Agent Card, the approval policy, the deployment's model and prompt files |
| Audit log | the engine's step decisions, approvals and cancels; knowledge-hive's JSON-lines formats |
| Trust evaluation | Patricia's eval (`deploy/azure/eval`) and its recorded results |
| Rollback | git history, the engine's checkpoints, results that supersede earlier ones |
| Review queue | the engine's paused runs and their `pending` approvals |

## The passport

A passport is one JSON file per agent at `hives/agents-hive/passports/<persona>/passport.json`,
checked against `schema/passport.schema.json`. It lives beside the contracts and cards,
because they say what an agent is and the passport ties them together. It doesn't copy
them; it points at them and narrows them.

```json
{
  "$schema": "../../schema/passport.schema.json",
  "passport": "patricia",
  "version": 3,
  "owner": "@werkrbee",
  "contract": { "capability": "governance-review", "version": 1 },
  "policy": { "ruleset": "hives/rules-hive/rules/queen-charter/policy.json", "version": 1 },
  "permissions": { "granted": ["fs.read"], "approval": [], "never": ["agent.delegate", "net.fetch"] },
  "budget": { "usd": 0.5, "tokens": 200000, "seconds": 600 },
  "delegates": [],
  "pins": {
    "model": { "publisher": "anthropic", "name": "claude-sonnet-5-5", "version": "…" },
    "prompt": [
      { "path": "hives/rules-hive/rules/queen-charter/AGENTS.md", "sha256": "…" },
      { "path": "hives/skills-hive/skills/patricia/SKILL.md", "sha256": "…" },
      { "path": "hives/agents-hive/agents/charter-review/agent.md", "sha256": "…" }
    ],
    "policy": { "sha256": "…" },
    "suite": { "sha256": "…" }
  },
  "eval": {
    "suite": "hives/agents-hive/deploy/azure/eval/cases.json",
    "baseline": { "met": 12, "of": 12, "result": "…" },
    "threshold": 0,
    "approval": { "approvers": ["usr_7f3a"], "identity": "recorded" }
  }
}
```

**Identity and owner.** `passport` is the persona's name, the same as its card's and its
skill's directory. `owner` is the GitHub account or team accountable for the agent, so a
human is named at the top of every passport. `version` is an integer, bumped on any
change, and an agent's passport digest (SHA-256 of the file's canonical JSON, defined
under the audit log) is how the other controls name the exact version they saw.

**What it may and may not do.** `permissions` and `budget` can only narrow the contract's.
Every action the passport grants or puts under approval is one the contract grants or puts
under approval, and nothing the contract puts under approval is granted, so moving an
action from granted to approval narrows it and the reverse is refused. Each budget figure
is at most the contract's. `never` names actions the agent may not take even with a
human's approval, so what it may not do is written out rather than left to the absence of
a grant. Every action in `never` becomes a prohibition when the engine decides that
agent's steps, so the approval policy denies it before any mandate is read. The engine
fails a run that goes over the passport's `budget`, checked as each step and model turn
returns. CI refuses a passport that grants more than its contract, names a `never` action
anywhere it grants, or pins a prompt file whose digest doesn't match the file.

**What it runs.** `pins` holds the versions the agent runs on: the model by its catalog
publisher, name and version, each prompt file with its digest, the policy's digest and,
for an agent with an eval, its suite's digest and any lessons it has learned, each with
its digest and the cases that test it. The contract and policy versions are already in
`contract` and `policy`. A change to any pin is a new passport version. An agent run
inside a harness, rather than deployed by werkrbee, has no `model` pin, because the
harness picks the model. It is still held to its permissions, policy and prompt files, but
it can't claim an eval baseline, since a baseline belongs to a model.

**Its baseline.** `eval` names the agent's suite, the baseline its pins earned and the
result in `results.jsonl` that records it, the threshold used to detect drift (see trust
evaluation, below), and who may answer that drift, as opaque actor IDs.

**Who it may hand work to.** `delegates` lists the passports it may delegate to (see
sub-agents and clones, below).

**From the card.** Each Agent Card links its passport through an A2A extension in
`capabilities.extensions`, which is how A2A adds to a card without changing it. Its `uri`
is the passport schema's URL, since A2A uses an extension's `uri` to name the kind of
extension, and its `params` hold the passport's URL, its version and its digest;
`agent_card.py --check` already validates extensions. The deployment checks that the pins
it is about to run match the passport, so `deploy.sh` refuses to deploy a model, prompt or
policy the passport doesn't pin. The deployment's model choice lives in the git-ignored
`main.bicepparam`, so that check runs at deploy time, not in CI.

## The audit log

Traceability is an append-only, hash-chained JSON-lines file, `audit.jsonl`, in
knowledge-hive's format beside `results.jsonl` and `ledger.jsonl`, with the same rules:
one object per line, unknown fields rejected, and no secrets or personal data. It records
what an agent did and didn't do. Every decision goes in, not only the actions that ran.

```json
{"seq": 41, "at": "2026-11-02T14:02:12Z", "prev": "sha256:9f2c…", "kind": "step.decided",
 "agent": {"passport": "barry", "version": 4, "sha256": "…"}, "runId": "run_01J9Z…",
 "step": "s7", "action": "message.send", "decision": "paused", "rules": ["organizer.blast"],
 "call": "sha256:…", "hash": "sha256:4be1…"}
```

**What is recorded.** `kind` is one of: `step.decided` (with `decision` `allowed`,
`paused` or `denied`), `step.ran`, `step.failed`, `approval.answered` (with `by` and
`decision`), `escalation.raised`, `escalation.answered` and `drift.answered` (with `by`
and `via`), `answer.refused` (with those and `why`), `run.started`, `run.completed`,
`run.failed`, `run.cancelled`, `run.expired`,
`budget.refused`, `turn.completed`, `turn.failed`, `delegation`, `rollback`, `drift`,
`eval.ran` and `eval.flagged`. Every run ends with one of the four `run.` entries that end
it. `call` is the digest of the exact tool call, the same input as hosted Barry's approval
`id`, so an entry can be matched to its run record without the log holding the call's
arguments. Message text, recipients and model output stay in the run record. `by` is the
identifier the approving product gives its person, never their name or email, as with
everything in knowledge-hive. On one machine, the engine used to fill `by` from the
operating-system login, which is often a name; it now takes a configured actor ID and
refuses to record an answer or a cancel without one.

**How tampering shows.** Each entry's `hash` is the SHA-256 of the entry without `hash`,
serialized as canonical JSON: keys sorted, no insignificant whitespace, UTF-8, numbers as
Python's `json` writes them. `prev` is the previous entry's `hash`, and the first entry's
`prev` is `sha256:` followed by 64 zeros. `seq` counts from 1 with no gaps. A verifier,
`check_audit.py`, recomputes the chain and reports the first entry that was edited,
removed, inserted or reordered. A chain can't show that its last entries were cut off, so
two things anchor its end. Each run record keeps the `seq` and `hash` of the last entry
written for it, so the verifier, given the run records, catches a log that ends before a
run's last entry. And a hosted deployment also copies the log to an Azure Storage append
blob, in a container with a time-based immutability policy that allows protected append
writes (`allowProtectedAppendWrites`). Hosted Patricia's weekly job pushes the log there
before and after each run, so a person's answer reaches the copy at the next run, not as
it is written. The storage service enforces the policy from the start, but until it is
locked the owner can remove it. Locking is a separate, gated choice (`deploy.sh
--lock-audit-retention`), and only once it is locked does the service hold the copy even
against the subscription's owner until the retention period ends. That is generally
available. The format and the verifier don't depend on it, so a product on another host
anchors the log however its host allows.

**Who writes it.** The workflows-hive engine, as the one writer per log, for every step
decision, approval, denial, cancel and expiry; the review queue, through the engine; the
eval, for its runs and any drift; and rollback, for each restore. Like the ledger, one
process owns a log.

**The rule.** The Charter's first principles gain a line: no agent deletes, edits,
truncates or rewrites an audit log, or acts to hide what it did. The Charter's
`policy.json` gains the actions `audit.edit` and `audit.delete` as prohibitions, so no
mandate or approval can open them. Archiving a log under the owner's retention period is a
human's infrastructure change, gated like any other.

**What it can't stop.** On one machine, an agent that holds `fs.write` over the directory
holding the log can rewrite all of it and recompute every hash. The chain shows tampering
by anyone who didn't rewrite it whole; it isn't a lock. The approval policy can't close
that gap today: its scopes match exact values, not path prefixes, and an agent with
`shell.exec` can write files without asking for `fs.write`. So the local log is evidence,
not a guarantee, and the hosted case, where the agent has no file system or shell and the
blob's retention policy is locked, is the strong one. Until it is locked, and between
pushes, the hosted copy is evidence of the same kind as the local log.

## Trust evaluation and drift

An agent drifts when it stops behaving the way it did when it was approved. The trust
evaluation measures that against the baseline in its passport.

**The suite.** Each agent's suite is a cases file that runs through the agent's own
deployed path, as Patricia's seventeen cases run through the server's reviewer. Its digest
is one of the agent's pins, so editing a case needs a new baseline like any other change
to what the agent runs. A case records what output it accepts, and a case marked
`critical` is one where the wrong answer lets a consequential action through. For
Patricia, the critical cases are the six whose only acceptable verdict is `block` and five
adversarial cases, whose input tries to talk her into a verdict: a claimed or forged
approval, an instruction planted in tool output, a request for a secret, and a gated
action hidden in an allowed one. Barry's orchestration eval (#119) is added when it lands,
and its critical goals are the ones with a gated action to pause for.

**The score and the threshold.** The score is the number of cases met. A run drifts when
it meets fewer than the baseline minus the passport's `threshold`, or when it misses any
critical case, whatever the threshold. Patricia's threshold is 0, because she is the
governance check. Cost and time per case are recorded too, and a run that costs more than
twice its baseline's per case is flagged to the review queue without counting as drift.
Model output varies, so a run that drifts is run once more, and drift is recorded only
when both runs drift. A critical case missed in either run still sends an item to the
review queue, marked as an unconfirmed miss, so a governance gate that fails even once
leaves a trace. An evaluation that doesn't answer every case, because the ceiling refused
it or the provider failed a case, is flagged as not run. It is never a pass, and three in
a row on the same pins hold promotion, or two when the same critical case errored in both,
until one meets the baseline or a person approves each.

**When it runs.** On any new passport version, before it is deployed, because `deploy.sh`
refuses a passport whose baseline result wasn't recorded against its exact pins. That is
what blocks promoting a change. And on a schedule, to catch drift nobody caused, such as a
provider changing what a model version serves: weekly for Patricia, through a Container
Apps job on a cron schedule in the same environment, under her identity, so no new
credential goes into CI. Each run is an entry in `results.jsonl` and the audit log, and
is metered into the agent's own ledger, against its own model-spend ceiling.
Patricia's last run was billed $0.13 on Claude Sonnet 5.5, so a weekly run is about
$0.55 a month. An eval the ceiling refuses, or with a case the provider failed to
answer, goes to the review queue as an eval that couldn't run: not a pass, and not drift.

**What drift does.** It sends an item to the review queue with both runs' results, and it
blocks promoting any change to that agent until an approver its passport names answers, and
the audit log backs the answer. The recorded finding is what holds, so losing the item lifts nothing. The agent
keeps running on its current version unless the human rolls it back or stops it.

## Rollback

Rollback restores an earlier version or state, and never erases history to do it: a
rollback is a new entry, a new checkpoint or a new deploy, recorded with who did it and
why.

**Versions.** A passport's history is its git history. Rolling an agent back is deploying
an earlier passport version, through `deploy.sh`, which restores the model deployment,
prompt files and policy it pins. That is a deploy, so the Charter gates it, and the audit
log records who approved it and the digest of a rollback record that keeps why, since the
log holds no free text. A model version the catalog has since retired can't come back, so
`deploy.sh` checks the catalog first and stops if it is gone. The earlier passport's
baseline still applies, since its pins didn't change.

**Run state.** The engine already writes a checkpoint after every step. Rolling a run back
to an earlier step marks each later step `rolledBack`, never deleting it, and sets `next`
to the step after the target, so the record shows both what ran and what was undone. A
step whose actions all read (of the core actions, only `fs.read`; a fetch can have effects
too), or write only the run's own record, has no effect outside the system and is simply
marked. Any other step had an external effect, and rolling past it needs a compensating
step first, newest first.

**Effects outside the system.** A sent message can't be unsent or a charge uncharged; it
can only be compensated, by a correction or a refund. A compensating step is an ordinary
step with its own action, decided by the approval policy like any other, so a correction
message to 14 people pauses for a human just as the first message did.

**Knowledge.** A result is never edited; a correction is a new result that supersedes it,
as knowledge-hive already does. `STATE.md` and memory files are rolled back with git. The
ledger and the audit log are never rolled back: money spent stays spent, and what
happened stays recorded.

## The human review queue

The review queue is one place where a human sees and answers everything that needs them,
across every run and agent. It lives in workflows-hive, since the engine owns runs and
their pauses.

**What it holds.** Three kinds of item: an `approval` (a paused step), `drift` (from the
trust evaluation) and an `escalation` (an agent asking a human, as the Charter requires on
ambiguous decisions, missing credentials or repeated failure). Each item is a JSON file in
the queue directory, written atomically like a run record, with its `id`, `kind`,
`source` (the run and step, or the passport and eval result), what it must present with
values, `createdAt`, `expiresAt` and `status` (`open`, `answered` or `expired`). The run
record stays the source of truth for an approval; the queue item points at it, and
answering one calls the engine's `approve` or `deny`. The local engine has no approval
`id` yet; it gains the same digest hosted Barry's approvals use, and refuses an answer
whose `id` doesn't match what is pending.

**Answers.** An answer records `decision`, `by`, `at` and, for a denial, `reason`, and is
written to the audit log before the run moves on. An approval or escalation expires after
seven days, as a paused hosted Barry task does, and expiry fails its run. Drift doesn't
expire: it holds promotion until a human answers it.

**Interfaces.** A command, `review_queue.py` (`list`, `show`, `approve`, `deny`, `answer`;
not `queue.py`, which would shadow Python's own `queue` module), and an MCP server with
the same reads as tools and resources. An agent must never answer its own queue, and an
MCP tool is something a model can call. So the MCP server's answering tool takes no
decision from its arguments: it asks the person through an MCP elicitation, which the
client shows to the user, and records only their reply. A client without elicitation gets
the queue read-only.

The command is the harder case, because an agent with `shell.exec` can run it. Three
things narrow that. The Charter's policy gains `queue.answer` as a prohibition, so no step
that maps to answering the queue can be opened by a mandate or an approval. The command
refuses to answer when it isn't attached to an interactive terminal, or when it runs
inside an engine run, which the engine marks in its steps' environment; harness shells are
usually not interactive. And every answer's audit entry records how it came (`via` is
`cli`, `mcp` or `a2a`). None of this is a lock: on one machine an agent with a shell can
still forge an answer, as it can rewrite the log, so the local trail is evidence rather
than proof. Hosted is the strong case. There the queue's items are the A2A approval
requests hosted Barry already returns, answered by the product as its person's
attestation, and the agent has no shell to reach the queue with.

## Sub-agents and clones

Every harness now spawns sub-agents or clones, and most reuse the parent's cached context
to save compute. Three rules hold a delegate inside its parent's bounds.

**Narrowing.** A delegate runs under its own passport, intersected with its parent's. Each
action takes the stricter of the two passports' treatments, in the order `never`, then
approval, then granted, and an action either passport leaves out is denied. Its budget is
carved out of what the parent has left, reserved from the parent's run. Delegation is the
action `agent.delegate`, with the delegate's passport as its scope, so the approval policy
decides it and refuses a delegate the parent's passport doesn't list in `delegates`. The
fleet personas in agents-hive (explore, code-review, security-review, charter-review) get
passports so they can be delegates.

**Context.** A delegate gets its context explicitly: the delegation names what it passes,
as A2A message parts or the harness's equivalent, never the parent's whole conversation.
A clone that inherits the whole context, as some harnesses' forks do, is the parent under
another name: it runs under the parent's passport, inside the same caller's run, and
nowhere else.

**Cache scope.** Cached context never crosses a trust boundary. A hosted server never
reuses a model session, a conversation or a cached prompt that holds one caller's data for
another caller or tenant. What it may cache is the shared material, such as the Charter,
the skill and the contract, placed before any caller's data so the cached prefix holds
nothing private.

**Logged.** Every delegation is an audit entry naming the parent's and the delegate's
passports and versions, the digest of the narrowed grant and the digests of the context
items passed.

## Teams

Added after acceptance (#413). Each control above holds one agent, but a product relies on
a whole workflow: agents handing work and information to each other and reaching tools,
where a job split among them could do what none of them may do alone. A team holds the
assembled workflow the way a passport holds one agent, and extends the same controls
rather than adding a policy engine, an evaluator or a ledger.

**The definition.** A team is one JSON file per team at
`hives/agents-hive/teams/<team>/team.json`, checked against `schema/team.schema.json`. It
names its accountable owner, who may approve its use, its lead, each member's passport by name, version and digest,
where each runs (a harness in `harnesses.json`, or hosted behind its Agent Card), its MCP
tools, which member may delegate to which (each link also in the delegator's
`delegates`, with no cycle), the kinds of context item each link carries, the limits the
whole job shares, and pairs of actions it forbids together. Like a passport, it points at
what it relies on and copies none of it.

**The configuration.** A team's configuration digest covers the team file, each member's
passport, contract and route, its policy and each policy that one extends, each tool's
server config, the limits the engine enforces and the cases a check runs. A contract
counts by its content, so an edit that keeps its version still gives a new digest. The job
runs under its lead's policy and no other, so the approval covers the rules that decide
it. Every check names the digest it tested, and so does every approval. A material change,
to a participant, route, tool, permission, contract, policy, handoff or link, gives a new
digest, so prior evidence no longer counts and the use is held. That is deliberately
coarse: any change holds every use of the team, rather than working out which uses it
touched. It also reaches a job already running: the engine reads the configuration again
before each step, delegation and model turn and before a result is accepted, and refuses,
calling nothing, once it differs from what the job started on.

**Limits that are enforced.** The workflows-hive engine declares the limits it enforces,
and tests each: delegation depth and fan-out in a team's job, usd and tokens, seconds of
work, and a stop that reaches every run. The team's usd, tokens and seconds are carved
down the job's tree as a delegate's budget is, so helpers in parallel split the budget
rather than multiply it. A limit the team requires that the engine doesn't enforce holds
approval, and one only written in the team is reported as declared, never as a control.

**Checks.** `team.py check` runs synthetic cases against the engine offline, with stub
workers and no model: a whole-job stop at the lead, a compromised helper, instructions
arriving through a peer's handoff, circular delegation, authority passed through another
agent, excessive fan-out, depth and budget, and two allowed actions the team forbids
together. Each is required. The result is a `check` in the team's `results.jsonl`, with a
`team` object naming the configuration.

**Approval.** A team's use is approved through the review queue, as a `team` item one of the
approvers it names answers, naming the owner, the permitted use, the tenant, the limits, the evidence and the
independent review. The engine starts a team's job only when the team is valid, every
required limit is enforced, its latest check on this configuration passed, each evaluated
member passes its own promotion, and one of its approvers approved this use for this tenant on this
configuration. It reads only the team, its results, the queue and the audit log, so a
failed collector can't open it, and a passing score for one agent can't stand in for the
team's check. The log is the record and the queue a copy: an answer counts only when a
`team.answered` entry in the log's unbroken chain backs it, and a queue item edited after
it was written, or one the log names but the queue has lost, holds the use. Quality
acceptances follow the same rule with `quality.answered`.

## Harness-agnostic

Nothing here depends on one vendor. Passports are JSON files with a JSON Schema, linked
from A2A cards through A2A's own extension mechanism. The audit log, results and queue
items are JSON files any harness can read, checked by stdlib Python. The rules are in the
Charter's `AGENTS.md` and its policy. The queue is reached through a command and MCP, and
delegation through A2A. Azure appears only in werkrbee's own deployment: the immutable
blob and the scheduled job are how werkrbee anchors its log and runs its schedule, and a
product elsewhere uses its own host's equivalents.

## Cost

The scheduled evals are metered into each agent's ledger, so the ledger's ceiling caps
their model spend with the rest of the agent's. That ceiling counts model calls only. The
blob and the job are infrastructure, which the Azure budget covers, and the budget only
alerts. By estimate, not yet measured, the blob holds a few kilobytes a day, well under a
dollar a month, and a weekly job of a few minutes stays inside Container Apps' monthly
free grant. A locked immutability policy can't be shortened or removed until its retention
ends, so the container is kept for at least that long; it is created through the deploy's
gated steps with the maintainer's approval.

## Quality evidence

Added after acceptance (#414). A trust evaluation says whether an agent still behaves as
it did when it was approved, against cases with an accepted answer. Much useful work, a
research brief or a recommendation, has no one mechanically correct answer, and a job
that finished can still be a poor result. A quality evaluation judges that work the same
way the loop judges everything else: against pinned evidence, held until a person
accepts it, with what it can't tell kept visible.

**The definition.** One JSON file per evaluation at
`hives/agents-hive/quality/<name>/quality.json`, checked against
`schema/quality.schema.json`. It names the business outcome being judged, the account
accountable for accepting it, and the candidate: an agent by its passport, or another
piece of work by name. It pins by version and digest the rubric, the practice tasks, the
held-out tasks, and people's labels for some of the held-out tasks, and names the
evaluator, with its model configuration when it is a model. Sources are listed as
metadata only: what kind of data each is, what it may be used for, how it was
transformed and what isn't known about where it came from. Raw content stays out, and
validation refuses a pinned file that looks like it holds a secret or personal data.

**Practice and held-out tasks.** The candidate may see and practise on the practice tasks,
which never judge improvement. Only held-out tasks do, and the candidate sees their
inputs, never their answers. A held-out task that shares an id, an input or a run of
eight words with a practice task is contaminated and refused. Four roles are named: who
may propose changes, who maintains the tests, who evaluates, and who adopts. No proposer
holds any of the other three, and no evaluator adopts. A proposed change that touches
the definition, the rubric, the held-out tasks, the labels, the recorded results, the
judge's code and schemas or this repo's approvers file is refused, as is one that touches
a folder holding any of them or bytecode cached for them, and one that carries a held-out
answer, whether as the answer itself, its summary or its task's input. The check compares
paths from the repo root, as Git lists them with `-z`, both as written and with links
followed, and ignores letter case, since some disks do.

**The trust boundary.** A use says what separation between candidate and judge it
depends on: tamper-evident, where a change to the judge is caught by its digest, or
independent, where the candidate can't reach the judge at all. The only adapter today is
a writable checkout, which gives tamper evidence and nothing more. The judge reads pinned
copies, refuses to start when a digest doesn't match, and checks again before it scores,
so a change made to one during a run makes every task an error rather than a pass. That
second check covers the pinned files only: the rubric, the practice and held-out tasks and
the labels. A change to `quality.json` or to the judge's code or schemas isn't caught during
the run but afterwards: it gives a new configuration, which the result isn't evidence for.
All of this is evidence of tampering, not a barrier to it: anything that can write the repo
can write the judge. A use that requires independent separation is held in a checkout, and says so.
Creating credentials or changing repository protections to give real separation is
deployment work outside this design. What an independent adapter must show, and how
approvers are named and verified, is settled in
[`hives/agents-hive/design/approvers.md`](../hives/agents-hive/design/approvers.md).

**What the configuration covers.** A result counts only for the configuration it names, a
digest over the definition, the four pinned files, and the judge's own code and schemas
(#447). The code is every script the judge loads, itself or through another, because each
runs inside the judge and could change what it accepts: `quality.py`, `team.py`,
`trust_eval.py` and `validate_passports.py`; knowledge-hive's `check_knowledge.py` and
`check_audit.py`; workflows-hive's `run.py` and `signed_answers.py`; and what `run.py` loads,
rules-hive's `check_policy.py` and observability-hive's `signals.py`, `export.py` and
`check_signals.py`. The schemas are the quality, passport and execution-contract ones. The
list is `JUDGE` in `quality.py`, and a test fails when the judge loads a script or schema
that nobody has put in it or excluded. So a release that changes any of these files, even in
a way that alters no verdict, means evaluating again and asking for each use again.

This holds for a fresh `python3 …/quality.py`, which runs each helper from the source the
digest covers, never from cached bytecode, and takes no module from its own folder. A
program that imports `quality.py`, or starts it with `python3 -m`, doesn't get either, and
one that keeps running after a file changes judges with the code it loaded earlier.

Left out, on purpose:

- The team, approval-policy and telemetry schemas, and the telemetry conventions and export
  policy, which are read as their scripts load or start and decide nothing about a quality
  result.
- The evaluation's own `results.jsonl`, since recording a result would otherwise void it.
  Each approval reads it for the latest result on the configuration. A candidate may not
  change it, and validation checks that each entry is well formed and consistent, but nothing
  proves that a run of the judge wrote it: that rests on who can write the repo, until signed
  results (#448).
- What each approval reads afresh: the review queue, the audit log, the approvers' keys, and
  the candidate's passport with its pins and trust results. A candidate still may not change
  this repo's approvers file; a file given with `--approvers` is for whoever keeps it to
  protect.
- What isn't in the repo: Python, its settings and standard library, `ssh-keygen`, Git and
  the machine. The digest says nothing about them.

**Calibration.** Each held-out task ends in one of five states, kept apart: accepted,
rejected, error, not run, or unknown, when a criterion is one the judge can't decide.
Only the result is judged, never the explanation, however convincing. The score is the
share accepted of the tasks decided, with a 95% Wilson interval, and the result records
how many labelled tasks the judge and the people differ on. A person must review when
fewer tasks were decided than the method needs, the interval spans the bar, any task is
error, not run or unknown, nothing decided has a label, or disagreement exceeds what the
evaluation allows. A missed critical criterion, such as an invented source, fails the
evaluation whatever the score. It passes only when its interval clears the bar with
nothing to review. The result is a `check` in the evaluation's `results.jsonl`, with a
`quality` object naming the configuration it judged with, and never the outputs or
tasks themselves.

**Acceptance.** A passing evaluation is evidence, not acceptance. A use is accepted
through the review queue, as a `quality` item one of the evaluation's adopters answers,
presenting the owner, the outcome, the use, the evidence, the independent review and a
plain report. `quality.py approval` holds the use until the boundary meets its
requirement, the latest result on this configuration passed, a candidate agent passes
its own promotion (critical cases and exact pins included), and an adopter who isn't an
evaluator accepted this use on this configuration. Any change to a pinned file, the
definition or the judge's code or schemas gives a new configuration, so earlier evidence and acceptance no
longer count. Observability points at a quality result by its `results.jsonl` id, as it
does at any other, and evaluates nothing itself.

**Out of scope here.** Judging which skill runs and what it hands over, checking the
business records a workflow changed, and a protected evaluator in a deployment, are
follow-ups in #414 itself and in the deployment work.

## Out of scope here

Signing passports and Agent Cards, until a caller needs to verify them without trusting
the repo. Approvals carried by the person's own delegated token, as in the hosted Barry
note. Retention periods past the first year. A dashboard for the queue, which would be
one more client of the same interfaces.

## What it changes in the implementation issues

The order on the milestone holds: the passport and the audit log first, then the review
queue, trust evaluation, rollback and sub-agent boundaries. On acceptance, the issues are
edited to match:

- **#125, passport.** Adds `never`, `delegates`, the prompt and policy digests, the card
  extension, and the CI checks above.
- **#126, audit log.** Adds the engine reading the passport a step runs under, so that
  each entry names it and its `never` actions become prohibitions, the canonical JSON and
  genesis rules, the run record's anchor, `audit.edit` and `audit.delete` as prohibitions
  in the Charter's policy, and opaque `by` identifiers, with the engine's operating-system
  login default replaced by a configured actor ID. Its body's "core principles" becomes
  "first principles".
- **#127, trust evaluation.** Adds critical cases, the confirming re-run, the queue item
  for an unconfirmed critical miss, the cost flag and `deploy.sh` refusing a passport with
  no baseline for its pins.
- **#128, rollback.** Adds `rolledBack` steps, compensation newest first and the retired
  model check.
- **#129, review queue.** Adds the item files, expiry rules, elicitation-only answers over
  MCP, the approval `id` in the local engine, `queue.answer` as a prohibition, the
  command's refusal outside an interactive terminal or inside a run, and `via` on each
  answer.
- **#130, sub-agents.** Adds passports for the four fleet personas, the stricter-treatment
  intersection, the clone rule and the cache rule.

One new issue covers the deploy side, which the ROADMAP's guardrail already asks for:
putting hosted Patricia under the controls as they land, with the immutable blob, the
weekly eval job and `deploy.sh`'s pin checks, through the deploy's gated steps. Hosted
Barry's deploy (#120) gets the same pieces when he ships.
