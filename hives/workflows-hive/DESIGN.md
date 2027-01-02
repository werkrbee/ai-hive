# workflows-hive design note

Status: accepted for P0. This note defines how workflows are exposed, what runs them,
and what gets persisted. The resumable spike that follows builds against it.

## The problem

An agent product needs work that outlives a single request: several steps, an approval
in the middle, a crash or a deploy somewhere along the way. Without a durable record of
where a run is, a restart loses the run, and a retry repeats side effects that already
happened. `docs/interface-independence.md` sets the bar: one workflow, started from any
interface, that pauses for approval, survives a restart, finishes safely, and reports
its result and its cost.

## Interface: MCP Tasks

Workflows are exposed through the official MCP Tasks extension
(`io.modelcontextprotocol/tasks`), on the 2026-07-28 spec that mcp-hive targets. Tasks
already describe the lifecycle a workflow needs, so we adopt them rather than invent a
protocol.

A workflow server offers one tool per workflow. When a client that declared the Tasks
extension calls it, the server returns a `CreateTaskResult` (`resultType: "task"`) with
a `taskId`, instead of blocking until the run ends. The client then polls `tasks/get`
until the task reaches a terminal status, and the final `result` is what the tool would
have returned synchronously. An approval step moves the task to `input_required` and
surfaces the request in `inputRequests`; the client answers through `tasks/update` and
the run continues. `tasks/cancel` asks the run to stop; cancellation is cooperative, so
a run may still finish.

The run ID is the task ID. The spec requires a task to be durably created before the
server responds, which lines up with our first rule below: the run record is written
before the `CreateTaskResult` goes out. A client that restarts resumes polling with the
same ID.

Run statuses use the Tasks values unchanged: `working`, `input_required`, `completed`,
`failed`, `cancelled`. The last three are terminal.

A client without the Tasks extension still works. The server must not return a task to
it, so the tool runs synchronously and returns the result directly, with no resume if
the connection drops. An approval is never skipped on this path: the server asks through
the core spec's multi round-trip pattern (an `input_required` result, answered when the
client retries the call), and if the client can't answer, the run fails before the step
runs.

## Engine: Temporal evaluated

[Temporal](https://docs.temporal.io/evaluate/understanding-temporal) is the reference
for durable execution, and the engine we measured against. A Temporal workflow runs to
completion "whether that takes a second or a year". The Temporal Service keeps an event
history of every run, and after a crash a worker replays the workflow code against that
history to rebuild its state. Side effects live in activities, which retry on their own.
Workflows receive signals and updates while they run, which covers approvals. It is open
source (the server and most SDKs are MIT, the Java SDK Apache-2.0), with SDKs for .NET,
Go, Java, PHP, Python, Ruby, Rust and TypeScript, and it runs self-hosted or as Temporal
Cloud.

What it costs us: a Temporal Service to run (or a Cloud account) before the first
workflow executes. Every other hive installs with Bash or Python and nothing else.
Workflow code must also be deterministic, because Temporal replays it, and that code is
tied to a Temporal SDK. The portable artifact this hive ships has to be data that any
engine can run, not Temporal code.

**Decision.** The portable contract is the plan and the run record defined below, and
the engine sits behind them. For P0, the reference engine is a small runner written
against the Python standard library that writes the run record to disk. That is enough
to prove checkpoint, restart, resume and cost, and it keeps the hive installable with no
service. Temporal is the production engine target: one generic Temporal workflow that
interprets a plan, with each step as an activity, approvals as updates, and the run
record kept current from the workflow. We adopt it when a product needs what the
reference engine doesn't do well: many concurrent runs across worker processes, long
timers, or retries we would otherwise rebuild by hand. Because both engines read the
same plan and write the same record, the switch doesn't change the workflows or the
interface.

## Plan shape

A plan is the portable definition of a workflow, kept at
`workflows/<name>/workflow.json`:

```json
{
  "name": "summarize-url",
  "version": 1,
  "description": "Fetch a page, then summarize it.",
  "inputs": {
    "type": "object",
    "properties": { "url": { "type": "string" } },
    "required": ["url"]
  },
  "steps": [
    { "id": "fetch", "worker": "fetch-page", "input": { "url": "${inputs.url}" } },
    { "id": "summarize", "worker": "summarize", "input": { "text": "${steps.fetch.output}" },
      "approval": true, "budget": { "usd": 0.05 } }
  ],
  "output": "${steps.summarize.output}"
}
```

Steps run in order. `inputs` is a JSON Schema, and it becomes the tool's `inputSchema`.
`${…}` references read the run's inputs and the outputs of earlier steps. `worker` names
the capability that does the step; agents-hive's execution contract for that capability
defines what the worker accepts, returns, may spend and may do. `approval: true` pauses
before the step runs, and `budget` caps what the step may spend. A plan that changes in a
way an in-flight run can't absorb bumps `version`, and a run always finishes on the
version it started with.

A step can also list the `actions` it takes, each a request in rules-hive's approval
policy shape: an `action` from the execution-contract permission vocabulary (or a
product policy's own namespaced actions), and the `scope`, `trigger` and `facts` its
mandates' constraints need. The `scope`, `trigger` and `facts` values can be `${…}`
references. The run is decided against one policy, the Charter's `policy.json` by default
or a product policy that `extends` it, and the run record keeps which one. An agent team's
job is decided against its lead's passport's policy and no other. The record keeps the
policy's path, not its version, so a policy edited while a run is paused decides the
step when it is approved; an agent team's job stops instead, since the edit changes the
configuration that was approved. Just before the step runs, each action is decided in
rules-hive's order. A prohibition fails the run, even after a human's approval, and the
step never runs. An open mandate lets it run. A closed mandate pauses the run for
approval, and `pending` names the mandates and the `present` items the approval request
must show. Anything else is denied, which fails the run. `approval: true` adds a pause
the policy doesn't require, but `approval: false` can't remove one it does.

```json
{ "id": "push", "worker": "git-push", "input": { "ref": "${inputs.ref}" },
  "actions": [{ "action": "vcs.push", "scope": { "remote": "origin" } }] }
```

A step whose actions have an effect outside the system, any action but `fs.read`, can
declare a `compensate` step: a `worker`, an `input` and optionally `actions`, `approval`
and `budget`, checked like the step itself. Its input can read the step's own output, so
it undoes what was done, such as a correction for a sent message. Rolling a run back past
the step runs it (below).

## Run record (the checkpoint)

Each run persists one record, keyed by its run ID:

```json
{
  "runId": "run_01J9Z…",
  "workflow": "summarize-url",
  "workflowVersion": 1,
  "policy": "hives/rules-hive/rules/queen-charter/policy.json",
  "agent": { "passport": "barry", "version": 3, "sha256": "…" },
  "budget": { "usd": 5, "tokens": 2000000, "seconds": 3600 },
  "status": "input_required",
  "inputs": { "url": "https://example.com" },
  "next": "summarize",
  "steps": {
    "fetch": {
      "status": "completed",
      "attempt": 1,
      "idempotencyKey": "run_01J9Z…:fetch",
      "output": "…page text…",
      "cost": { "usd": 0.0, "tokens": 0 },
      "startedAt": "2026-10-08T14:02:11Z",
      "endedAt": "2026-10-08T14:02:12Z"
    }
  },
  "pending": { "id": "sha256:9c1e…", "kind": "approval", "step": "summarize",
               "rules": [], "present": [], "values": {}, "actions": [],
               "createdAt": "2026-10-08T14:02:12Z", "expiresAt": "2026-10-15T14:02:12Z" },
  "cost": { "usd": 0.0, "tokens": 0 },
  "result": null,
  "error": null,
  "audit": { "seq": 41, "hash": "sha256:4be1…" },
  "createdAt": "2026-10-08T14:02:11Z",
  "updatedAt": "2026-10-08T14:02:12Z"
}
```

`next` is the step to run on resume. A step's `status` is `not_started`, `working`,
`completed`, `failed`, `rolledBack`, `interrupted` (cut short by a stop, or its process died and
it hasn't started again) or, in an open run, `declined`. Its `idempotencyKey` is the run ID and step ID, and
resuming after a crash doesn't change it; `attempt` counts deliberate retries, and a step
run again after a rollback is attempt 2 onward, with the attempt appended to its key.
`pending` is set only while the run waits on input, and it becomes one entry in
`inputRequests` on `tasks/get`, keyed by the step ID: an elicitation asking whether to run
the step. Its `id` is the approval ID: the digest of the run ID, the step, the exact call,
its gated `actions`, the mandates that gate them (`rules`) and the `values` of the items
they must present. The same pause is an item in the review queue, below, and it expires
seven days after `createdAt`, at `expiresAt`. The answer is kept on the step as
`approval`: `decision` (`approved` or `denied`), `by`, `at`, `via` (`cli`, `mcp` or
`a2a`), the `id` it answered, for a denial its `reason`, and any `direction`, below. When an
amended step is asked about again, its last answer moves to the step's `earlierApprovals`,
which only settles that answer's queue item: it approves nothing. The run's `unanswered`
lists the IDs of what it asked that no person has answered since. A step rolled back and run
again can ask under an ID it used before, and an ask on that list, once cancelled or expired,
isn't settled by the answer to the earlier one. A run from before the list was kept is settled
by its steps' latest attempts, or by being cancelled or expiring, not by an earlier attempt's approval.
When an approval in the record can't be read, an earlier one under the same ID doesn't settle the
item, since the later one may be a denial: the item is reported as one that can't be read. `by`
is an actor ID, which should be opaque. A step that needs approval runs only once its
`approval.decision` is `approved` and its `approval.id` is the approval ID the step would
pause on now, so resuming a paused run never runs it, and an approval of anything else is
void. A denied approval fails the run, with the denial as its error, and the step never
runs. A step stopped by its budget fails the run, with the reason as its error; a step
over its cost cap keeps the cost it reported. `cost` is the sum of the step costs,
including those, and is reported with the result. `result` or `error` is filled when the
run reaches a terminal status. `agent` is the passport the run is under, if any, as its
name, version and digest; the run keeps it, and its `never` actions are prohibitions.
`audit` is the `seq` and `hash` of the last audit log entry written for the run.

A person rolls a completed or failed run back to an earlier completed step, with a
reason. Nothing is deleted. `rollback` holds the rollback while it is under way: the
target (`to`), the step after it (`next`), the later steps with an effect to compensate,
newest first, each with its compensating step's ID (`compensate-<step>-<attempt>`), the
later steps that ran (`rolledBack`), who did it (`by`, `via`), when, why (`reason`), and
the run's status, result and error before it; its `id` is the digest of those. Each
compensating step runs as a step of the run, under that ID in `steps`, so it is decided,
paused, budgeted and audited like any other. When the last one completes, each step in
`rolledBack` gets `status: "rolledBack"` and `undone` (its status before, when, and the
rollback's `id`), the record moves to `rollbacks`, and `next` is the step after the
target; the run is `working`, waiting for resume. A rolled-back step runs again as a new
attempt, with its earlier attempts kept under `history`. An attempt lost with its process is
kept there too, under the same attempt number and key, and a turn has a `history` like a
step's. A compensating step that is
denied or fails fails the run with the rollback unfinished; rolling back again tries the
compensations that didn't complete, and keeps the unfinished record in `rollbacks`.
`cost` is never reduced.

The engine keeps these rules:

1. Write the record before acknowledging the run, so the task exists before its ID
   leaves the server.
2. Write the record atomically (write a new file, then rename) after every step and
   every status change, and before the next step starts.
3. On resume, load the record, skip completed steps, and run from `next`.
4. Pass a step's `idempotencyKey` to anything with an external effect. A step that
   crashed mid-flight runs again with the same key, so the effect happens once.
5. Stop a step that would exceed its budget, and fail the run with the reason. A step's
   budget may not exceed the per-call budget in its worker's execution contract. Hold a
   run under a passport to that passport's budget, or to the smaller one it was delegated or
   its team allows, kept in its record as `budget`: fail it when a step or turn takes it
   over, and start no other step or turn once it is over. A rollback's compensating steps
   are held only to their own caps, so a run that is over can still be undone.
6. Append every decision to the audit log before writing the record that follows it, and
   keep the last entry's `seq` and `hash` in the record. A run whose log can't be written
   doesn't go on.
7. Refuse an answer whose approval ID isn't what the run is waiting on, and an answer to
   a pause that has expired. Expiry fails the run.
8. Roll back by adding, never by deleting: compensate each later step with an effect
   outside the system, newest first, before marking any step `rolledBack`, and refuse a
   rollback past an effect with no compensation.

A cancelled run ends in `cancelled`, with who cancelled it and when as its `error` (`by`,
`at`), which its queue item is settled with. That is only an item the run asked and nobody
answered: one that names the run and isn't on its `unanswered` list stays open. The request
is kept apart from the record until a process applies it, so the save of a step in flight doesn't lose it: a paused run is
cancelled at once, and a working one before its next step, turn or delegation. The request
is for the whole job: it is written for the run first, then
for each delegate down the tree, and a run that ends with a request still on it hands the
request to its open delegates before dropping its own, so the stop reaches them even when
no one is driving the delegator. A delegate made while the request lands checks its
delegator after its record is saved, so the request and the new record can't miss each
other. A stop never claims an effect was undone: a call it cut short has an unknown effect
and an unknown charge, and so has one that ran past its time or raised after it may have
started, unless what it raised says what it spent or that it never ran. One that returned a
cost no budget can count, such as one that isn't a number, has an unknown charge too. The reference engine takes no lock on the record, so a cancel that lands at the
same moment as an approval in another process can still lose to it. It does lock the audit
log while it appends, so two processes never write the same entry.

## Open runs

An agent loop doesn't know its steps in advance, so the engine also keeps an open run.
It starts with no steps and grows: each tool call the loop makes is appended as a step
and decided, budgeted, checkpointed and resumed by the same rules as a planned step. The
record carries `open: true` and its own `plan`, the steps appended so far, since no
workflow file holds them. Steps run in the order they were appended. A server can name an
open run when it opens it, so a task ID and its run ID are the same.

A step a model chose can carry `"literal": true`. Its input and actions are then taken as
they are, with no `${…}` references, so an argument that happens to look like one, such as
a message that says `${inputs.goal}`, is sent as written and can't read the run's record.

The loop's model turns are kept in the record beside the steps, under `turns`, keyed by
turn ID:

```json
"turns": {
  "t1": {
    "status": "completed",
    "idempotencyKey": "run_01J9Z…:turn:t1",
    "output": "…the model's reply…",
    "cost": { "usd": 0.012, "tokens": 3100 },
    "startedAt": "2026-10-08T14:02:11Z",
    "endedAt": "2026-10-08T14:02:14Z"
  }
}
```

A turn is recorded as `working` before the model is called, and as `completed`, with its
output and cost, before the loop goes on. A resumed loop asks for the same turns again,
and the engine returns each completed one from the record without calling the model, so
a resumed run repeats neither a completed step nor a completed turn, and pays for
neither twice. A turn that was in flight when the process died is called again, with the
same idempotency key. Its cost counts in the run's `cost` with the steps'. An open run
ends when the loop finishes it with its result, which the engine allows only once every
step has completed, or fails it.

An open run under a passport can delegate (rules-hive's Charter, sub-agents and clones).
`delegate` appends a step whose worker is the engine's own `delegate`, which no plan or
appended step may name, taking `agent.delegate` with the delegate's passport as its
scope. The engine sets the request's `delegate.listed` fact from the delegator's passport,
overriding any the step carries, and the caller says whether the context passed is the
whole conversation, which the Charter's policy denies. Allowed, the step starts the
delegate's open run, whose id is derived from the step's idempotency key, so a step run
again finds the run it started. That record's `budget` is the one carved for it, and it
carries three more fields:

```json
"grant": { "granted": ["fs.read"], "approval": [], "never": ["agent.delegate", "…"] },
"budget": { "usd": 0.4, "tokens": 200000, "seconds": 600 },
"parent": { "runId": "run_01J9Z…", "step": "map" },
"inputs": { "context": ["Find where approvals are answered."] }
```

`grant` is the delegator's grant, or its passport's permissions, intersected with the
delegate's passport: each action takes the stricter treatment, and one either leaves out
is in no list. The engine decides the delegate's steps under the policy with the
delegate's `never` actions and every action outside `granted` and `approval` as
prohibitions, and with an action under `approval` paused even where the policy would let
it run. `budget` is the delegate's passport's budget cut to what the delegator has left:
its budget less its cost, the budget each open delegate holds and what each ended one
spent, counted down the tree. One that ended with an unknown charge goes on holding its
`usd` and `tokens`. The delegator's record lists its delegates' runs under
`delegations`. A delegate's run that spends past its `budget`'s `usd` or `tokens` fails
with `budget.refused`.

Its `seconds` is working time, not time on the clock. Each step and turn records the
`seconds` it took, measured on a monotonic clock, and a run has worked the sum of those
and of what each of its delegates has worked, counted down the tree. Waiting in
`input_required` for a person, or between calls for its delegator, isn't work. A record
written before steps and turns were timed counts each one from its timestamps. Because a
delegate's work is its delegator's time too, `budget.seconds` is the lower of the
delegate's passport's limit and what the delegator has left, so a delegate's delegate is
held to the lowest limit down the chain, and a delegation with no time left fails its
delegator's run. A step with its own `seconds` cap runs to whichever of that cap and the
delegate's time left is lower. Any other step, and every turn, is checked when it returns:
one that took the run past its `seconds` fails it with `budget.refused`, naming that step
or turn, and so does one that failed late, whatever it cost. An attempt lost with its
process counts no time, because nobody measured it. The A2A server's orchestrator counts a hosted run's working time on the same
principle, from its own steps and turns, without delegates.

Two limits remain. Outside an agent team's job, time isn't held in reserve the way `usd`
and `tokens` are, so two delegates open at once can each be given all the time their
delegator has left. Each is still held to its own `seconds`, and the delegator to its own
at its next step or turn. In a team's job each open
delegate's unworked `seconds` is held in reserve, so helpers in parallel split the job's
time rather than multiply it (agents-hive's teams). And the engine counts only time it
recorded: a step or turn whose process died part way counts no time and is run again, which
counts less time than was worked, never more. What such a lost attempt spent is kept as an
unknown charge. An attempt that a rollback replaced keeps its time, as it keeps its cost.

A person answering an open run's approval can steer it. The answer carries `direction`,
text of up to 4,000 characters saying what to do next or instead, kept on the step's
`approval` and in the queue item's answer; the audit entry keeps its digest, never the
text. The run's loop gives the direction to its model with the call's result on the next
turn. A denial with direction declines the step: it never runs, its status is
`declined`, and the run goes back to `working` rather than failing, so the loop carries
on. An open run finishes with declined steps, and a rollback passes over them, since
they did nothing, unless an attempt cut off before the answer may have. Such a step is
compensated and rolled back like any other, so resuming asks about it again. Direction
only narrows. It approves nothing: every step the model asks for next is decided by the
policy, and a gated one pauses again. It is untrusted text to the model, like the run's
other input. A planned run takes no model turn, so it refuses an answer with direction
rather than drop it, as do an escalation, whose answer is its
text already, and drift, which has no run.

## The review queue

The review queue holds everything that waits on a person, across runs and agents, as one
JSON file per item in a queue directory (`queue/` beside the state directory), written
atomically like a run record:

```json
{
  "id": "sha256:9c1e…",
  "kind": "approval",
  "source": { "runId": "run_01J9Z…", "step": "summarize" },
  "agent": { "passport": "barry", "version": 3, "sha256": "…" },
  "present": { "actions": [ … ], "rules": ["organizer.blast"],
               "values": { "message": "Game moved to 7pm.", "recipient count": 14 } },
  "createdAt": "2026-10-08T14:02:12Z",
  "expiresAt": "2026-10-15T14:02:12Z",
  "status": "open",
  "answer": null
}
```

`kind` is `approval`, `escalation` or `drift`. An approval's `source` is its run and step;
an escalation's is its run and the question's `ask` ID, and it presents the `question` and
any `values`; drift's is the passport, its version, the `results.jsonl` entry that
recorded the eval and its `finding`, and it presents what the trust evaluation gives it.
The finding is `drift`, or a flag that doesn't hold promotion: `unconfirmed-miss` (a
critical case missed in only one run), `cost` (a run that cost more than twice its
baseline's per case) or `not-run` (an eval the ceiling refused). `status` is `open`,
`answered` or `expired`, and `answer` is the answer as the run recorded it, or a cancel.
Drift has no `expiresAt`: it is `expired` only when it was asked about again and a newer
item replaced it.

A drift, team or quality item also presents `approval`, the `approvers` who may answer it
and the `identity` an answer must prove, copied from the passport, team or evaluation. Its
ID covers what it presents, so the engine reads the list there without knowing what the item
is for. It refuses anyone else and writes `answer.refused`; what the item is for checks the
answer again, against its own definition.

A signed answer has `verified`: the `method`, the key's fingerprint as `key`, and the
`signature` itself, whose digest is in the audit entry. The engine checks the signature
before it records anything, and looks again at the item's status after the person has signed,
since that can take a while. A cancelled touch records nothing. What is signed is canonical
JSON with the `item`, the `decision`, `by` and the digest of the `reason`, or `null`, in the
SSH signature namespace `queue-answer@ai-hive` (`scripts/signed_answers.py`).

An item no run waits on, drift or a team, quality or package request, takes its ID from
the digest of its kind, source, presentation and `createdAt`, so an edit to any of them
shows. `createdAt` is to the second, so the same request made twice in one second would
get one ID, and the second item would overwrite the first, an answered one included.
Instead the second takes the next second no item holds, so its `createdAt` runs one
second ahead of the clock for each earlier same request made in that second. The engine
holds a lock on `queue/.lock` while it picks the second and writes the audit entry and the
item, so two processes can't take the same second and the log stays in step with the
queue. A failure to take the lock is refused with the lock's path. Since `createdAt` can run
ahead of the clock, it doesn't say which of two requests came first; the order of their
audit entries does. A team or quality gate reads the whole log to find that order, so its
cost grows with the log, about 200 ms at 20,000 entries; only a person archives the log.

The run record stays the source of truth for an approval or an escalation. The engine
writes the item after the record, and reading the queue brings each open item up to date
with its run: an item whose pause is past its expiry expires its run, and one its run
answered some other way, such as by a cancel, is closed. A reader takes no lock: once it has
written an item it reads the run again, and writes what the run says now until the two agree.
Resuming a run that waits puts its item back when the queue doesn't have it as the record does,
as when the process stopped between the two writes. An escalation's answer is kept in
the record under `answers`, keyed by its `ask` ID, with `text`, `by`, `at`, `via` and the
item's `id`, and the run goes back to `working` for its loop. Answering drift writes a
`drift.answered` entry to the audit log and closes the item; the promotion check that
`deploy.sh` runs (agents-hive's `scripts/trust_eval.py`) counts an approval only when both
have it, and holds on the finding in `results.jsonl` until one does.

A step's worker and a model turn run with `WORKFLOWS_HIVE_RUN` set to the run's ID in
their environment, which processes they start inherit. The engine, and so the queue's
command and MCP server, refuse to answer when it is set, and the command also refuses
without an interactive terminal. Neither is a lock on one machine; the audit log records
each answer's `by` and `via` as evidence.

## Out of scope here

The reference engine (`scripts/run.py`) implements rules 1 to 8, approvals, policy-decided
actions, passports, cancel, rollback, open runs, delegation, escalations and the review
queue, with the two-step `word-count`, `approved-word-count` and `budgeted-word-count`
workflows. It is a command and a Python module (`Engine`); open runs are offered only
through the module. It applies rules-hive's own checker (`check_policy.py`), so the engine
and the policy's cases can't disagree, and it reads only policies inside this repo. Its
`approve` and `deny` commands stand in for `tasks/update`, and `cancel` for
`tasks/cancel`. It stops a step past its `seconds` while it runs, in a child process whose
start-up counts toward the cap, and stops only that process, not any it started. It checks
`usd` and `tokens` against what the step reports when it finishes, so a worker that calls
a model must keep itself within its cap. The MCP Tasks server comes later. Worker
execution contracts live in agents-hive. The Temporal engine is built when a product calls
for it, against this same contract.