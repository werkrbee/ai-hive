<p align="center">
  <img src="assets/workflows-hive-logo.svg" alt="workflows-hive — durable, resumable workflows, one hive, every harness" width="620">
</p>

# workflows-hive

> **Durable, resumable workflows.** Multi-step recipes written once as portable plans,
> run by a replaceable engine, and exposed to every harness through MCP Tasks.

*Part of the **[ai-hive](https://github.com/werkrbee/ai-hive)** family — werkrbee's House of Hives (skills · rules · tools · agents · and more).*

The **orchestration** layer of the House of Hives. Barry decomposes and coordinates work
at runtime; workflows-hive is the saved version of that work. A workflow is a plan of
steps that checkpoints as it runs, so it can survive a restart, pause for approval, and
report its result and its cost when it finishes.

[`DESIGN.md`](DESIGN.md) records the contract: MCP Tasks as the interface, the engine
decision (Temporal evaluated), and the shape of the persisted plan and checkpoint. The
reference engine, `scripts/run.py`, runs plans against it. The MCP Tasks server comes
later.

## Workflows

| Workflow | What it does |
|----------|--------------|
| [**word-count**](workflows/word-count/workflow.json) | Read a text file, then count its words and lines (the resumable spike) |
| [**approved-word-count**](workflows/approved-word-count/workflow.json) | The same, with the count waiting for a human's approval |
| [**budgeted-word-count**](workflows/budgeted-word-count/workflow.json) | The same, with each step held to a budget |

## Repository layout

```text
workflows-hive/
├── workflows/                    # WHAT workflows exist — portable plans
│   ├── word-count/workflow.json
│   ├── approved-word-count/workflow.json
│   └── budgeted-word-count/workflow.json
├── adapters/                     # WHERE they run — harness taxonomy & overrides
│   ├── claude-code/  grok-build/  codex/  gemini-cli/  goose/  opencode/
│   ├── devin-desktop/  kiro/  cline/
│   ├── databricks-genie-code/  snowflake-cortex-code/   # data workspaces
│   └── github-copilot/
├── scripts/
│   ├── run.py                    # reference engine: run, checkpoint, resume, approve, budget, cancel
│   ├── install.py                # place named plans in a product's workflows/, never overwriting
│   ├── review_queue.py           # the human review queue: list, show and answer
│   ├── signed_answers.py         # sign an answer, verify it, and check the approvers' keys
│   └── queue_mcp.py              # the review queue as an MCP server, answered by elicitation
├── tests/
│   ├── read-only-policy/         # a test approval policy for the engine's checks
│   ├── test_engine.py            # tests of the engine as a library
│   └── test_queue.py             # tests of the review queue, its command and its MCP server
├── DESIGN.md                     # the workflow contract and engine decision
├── LICENSE
└── README.md
```

Installing workflows-hive into a product means placing plans, not the engine: a product
runs `run.py` from its pinned copy of ai-hive and points it at its own plans with
`--workflows-dir`. `scripts/install.py --dir /path/to/product --workflow word-count`
copies each named plan to the product's `workflows/<name>/workflow.json`, and skips a
plan the product already has. `--dry-run` lists what it would write. A plugins-hive pack
that names `workflows` calls it. `werkrbee-core` names none, since the plans here are
demos and a product writes its own.

A workflow reaches a harness as an MCP server, so most harnesses need nothing beyond
their usual MCP config. The `adapters/` tree holds per-harness wiring if a harness ever
needs it, the same taxonomy every other hive uses.

## Run a workflow

The reference engine needs Python 3 and nothing else. It writes one run record per run to
`~/.local/state/workflows-hive/runs` (change it with `--state-dir`), after every step.

```bash
git clone https://github.com/werkrbee/ai-hive.git
cd ai-hive/hives/workflows-hive

# Run both steps
python3 scripts/run.py start word-count --input path=README.md

# Stop the process right after step 1 checkpoints, then pick the run back up
python3 scripts/run.py start word-count --input path=README.md --crash-after read
python3 scripts/run.py resume <run-id>     # skips step 1, runs step 2

python3 scripts/run.py status <run-id>
```

`--crash-after` exits right after a step's checkpoint is written, to stand in for a
crash or a deploy. A process killed in the middle of a step resumes by running that step
again with the same idempotency key. Every run ends by printing its result and its
cost. The demo workers don't call a model, so they meter an estimated token count at a
simulated price.

A step marked `approval: true` pauses the run before it, in `input_required`, and nothing
runs it until a person answers, usually through the [review queue](#the-review-queue).
`approve` continues the run from that step; `deny` fails the run, with the reason as its
error, and the step never runs. The record keeps who answered, when and how. Who is an
actor ID: `--by`, or `WORKFLOWS_HIVE_ACTOR` when `--by` is left out. Use an opaque one.
The engine refuses an answer or a cancel without one, and one with a space or the shape of
an email address, but it can't tell a name from an ID. `resume` never answers for you: a
run restarted while paused stays paused. It does put what the run waits on back in the review
queue when its file is missing, damaged or out of date.

```bash
export WORKFLOWS_HIVE_ACTOR=usr_7f3a                                      # your opaque ID
python3 scripts/run.py start approved-word-count --input path=README.md   # pauses before count
python3 scripts/run.py approve <run-id>                                   # runs count, finishes
python3 scripts/run.py deny <run-id> --reason "not this file"             # or fails the run
```

`approve` and `deny` answer only at an interactive terminal, as the review queue does.
`--id`, which is optional here, names the approval ID being answered, which the pause
prints and `status` shows, and an answer whose ID isn't what the run is waiting on is
refused. Without it, the answer is for whatever the run is waiting on, and the record
still keeps that ID. `review_queue.py` always names the ID.

`cancel` stops the whole job: the run and every delegate down its tree. A paused run is
cancelled at once, its review item closed as cancelled, so an answer that arrives later
finds nothing to answer; a working one stops before its next step, turn or delegation, in
whichever process is running it, or when it's resumed. A cancelled run keeps who cancelled
it, and when, as its error, and the item it was waiting on says the same. A delegate stopped
with its job also names the run the stop started from (`stoppedWith`). Cancelling a delegate
stops it and its own delegates, not its delegator. Asking again changes nothing already
asked, and the request is a file beside the record, so it survives a restart.

```bash
python3 scripts/run.py cancel <run-id> --by you
python3 scripts/run.py tree <run-id>          # what finished, stopped or is still active
```

A stop reaches a run when something looks: the engine never claims a call was undone
because a stop was asked for. A step with a `seconds` cap runs in a child process, which
the engine ends within half a second of the stop; the step is `interrupted`, and what it did
and spent are unknown. Any other step, and every model turn, runs in the engine's own
process and can't be interrupted, so its run is still stopping until the call returns. A
worker can declare, as its `stop_within` attribute, the seconds within which it returns on
its own once its run is stopped. A step or turn a stop cut short, or one still marked
working when its run ended, as when its process died, is an unknown charge: never free.

So is one that failed after it may have started: a step stopped at its `seconds`, or a worker
or model call that raised. Its record has no cost rather than a cost of zero, a step's effect
is `unknown`, and `tree` lists it with what to do next. The engine knows better in three
cases. A step refused before its worker started, such as one with no time left or no such
worker, cost nothing. A worker or model call that refuses before it does or spends anything
can say so by raising `NotInvoked`. And one that measured what it spent can put it on what it
raises, as `cost` with its `usd` and `tokens`: that is recorded and counted, though a step's
effect is still unknown. Both speak for everything the call did, and the engine takes its word
for them, as it does for the cost a call returns. In both, `usd` is a number and `tokens` a
whole number, neither below 0. One left out of the cost a call returns counts as 0; one left
out of a raised cost makes the charge unknown. A call that returns anything else, such as a
cost that isn't a number, fails its run, and its charge is unknown, since a budget can't
count it. While a delegate has an unknown charge, its
delegator counts its whole reserve, or what it is known to have spent if that is more. A
delegate that handed all it had to its own delegate can then take no further turn that costs
anything: it fails as over its budget, on money "spent or reserved for its delegates".

Nothing in the engine settles an unknown charge later: resuming, cancelling, or rolling back
and running the step or turn again leaves it unknown, and settling one from a provider's or
destination's records is #492's work. That includes a call whose process died: the call is
made again when the run is resumed, and the lost attempt is kept in the step's or turn's
`history` as an unknown charge, even if the new attempt succeeds or never starts. So a
delegate that lost a call in a crash holds its whole reserve until the job ends. A rollback
compensates a step any attempt of which may have started.

`tree` shows each run in the job with its state (finished, failed, stopped, stopping,
waiting or active), what it spent, the reserve it still holds as an open delegate, its
unknown charges, the calls running in it and whether a stop can interrupt them, and what
needs doing next, such as resuming a run no process is driving so it can stop. It exits 0
when nothing in the job is still active, waiting or stopping. The run records stay the
source of truth (`--json` prints the same view as JSON). A record whose costs, times,
budget or earlier attempts can't be read, as after an edit by hand or, rarely, in a record
an earlier version wrote with a fraction of a token, is refused by name here
and by a rollback, and before the next step or turn of a run with a budget. Such damage
doesn't stop the run from being cancelled. While a delegate's record is damaged the runs
above it are refused too, so restore the record or cancel the run the job started with.

The commands exit 0 when the run completed, 2 when it's waiting for approval, and 1
otherwise.

A step's `budget` caps what it may spend, in `usd`, `tokens` and `seconds`, each
optional, and the engine passes it to the worker as its cap. A step that runs past its
`seconds` is stopped. A step that reports more `usd` or `tokens` than its cap fails the
run with the reason, and what it spent is still recorded and counted in the run's cost.
When the worker's capability has an execution contract in agents-hive, a step budget
above the contract's per-call budget is refused before the run starts. `--workflows-dir`
and `--contracts-dir` point the engine at other plans and contracts.

```bash
python3 scripts/run.py start budgeted-word-count --input path=README.md
```

A step can list the `actions` it takes, and rules-hive's
[approval policy](../rules-hive/README.md#approval-policy) decides each one just before
the step runs. A prohibited action fails the run without running the step, even after
approval. An action an open mandate allows runs on its own. One a closed mandate gates
pauses the run, and `pending` shows the mandates and what the approval request must
present. An action no mandate allows is denied. `approval: true` still forces a pause,
and `approval: false` can't skip one the policy requires. The policy is the Charter's
unless `start --policy` names a product policy in this repo, and the run keeps it.
Facts compare strictly, and an `--input` value is a string, so a fact that must be
`true` comes from the plan or an earlier step's output.

```json
{ "id": "notify", "worker": "send-message", "input": { "text": "${steps.draft.output}" },
  "actions": [{ "action": "message.send",
                "scope": { "channel": "sms", "audience": "group" },
                "facts": { "recipient.notifyOptIn": true } }] }
```

```bash
python3 scripts/run.py start <workflow> --policy ../rules-hive/examples/lineup-etiquette/policy.json
```

`start --passport <name>` runs the run under an agent's passport from agents-hive
(`passports/<name>/passport.json`), which the engine checks against its contract and pins
before the run starts. Each action in the passport's `never` is a prohibition, decided
before any mandate, so neither the policy nor an approval can open it. The run keeps the
passport's version and digest, and a run whose passport has changed since it started is
refused rather than resumed under the new one.

The passport's `budget` caps what the whole run spends, in `usd`, `tokens` and working
`seconds`, including what its delegates spent and worked, and the `usd` and `tokens` that
open ones still hold in reserve. It is checked each time a step or model turn returns: one
that took the run over fails it with `budget.refused`, and what it spent still counts. So
one call can go over, and a run already over starts no other. A step with its own `seconds`
is stopped where the run's time runs out. A rollback can still undo the steps of a run that
is over, but what was spent or worked stays so, so the run fails at its next step or turn.
If a rollback was cut off, resume the run to finish it before taking a turn: a turn of a
run that is over fails it, and a person then has to ask for the rollback again. Delegates
still open when a run fails on its budget can go on within their own; cancelling the run
stops them. A run under no passport has no budget of its own, only its steps' caps.

```bash
python3 scripts/run.py start <workflow> --passport patricia   # an fs.write step fails the run
```

## Roll a run back

A person can roll a completed or failed run back to an earlier step, and the engine does
it without erasing anything. Each later step that took an action with an effect outside
the system, anything but `fs.read`, is undone first by the `compensate` step its plan
declares, newest first. A compensating step is an ordinary step, decided by the policy
like any other, so correcting a message that needed approval waits for approval too. Then
each later step that ran is marked `rolledBack`, kept with its output, and the run waits
at the step after the target. `resume` runs those steps again, each as a new attempt with
a new idempotency key, keeping the earlier attempt in its history.

```json
{ "id": "notify", "worker": "send-message", "input": { "text": "${steps.draft.output}" },
  "actions": [{ "action": "message.send" }],
  "compensate": { "worker": "send-correction",
                  "input": { "message": "${steps.notify.output.id}" },
                  "actions": [{ "action": "message.send" }] } }
```

```bash
python3 scripts/run.py rollback <run-id> --to draft --reason "sent to the wrong group"
python3 scripts/run.py resume <run-id>
```

A rollback past a step with an effect and no `compensate` is refused, since a sent message
can't be unsent, only corrected. A step that lists no actions is taken to have none. The
run's cost isn't reduced: what was spent stays spent. Like an answer, a rollback needs an
actor ID and an interactive terminal, and is refused from inside a run. Its reason stays
in the run record, under `rollbacks`; the audit log's `rollback` entry has who did it and
the digest of that record. Model turns in an open run aren't rolled back.

## The review queue

The review queue is one place where a person sees and answers everything that needs them,
across every run and agent. It holds six kinds of item: an `approval` (a step a run
paused on), an `escalation` (a question an agent's run asked a person), `drift` (what
an agent's trust evaluation found: the agent below its baseline, or a flag for a person to
look at, which its `finding` names), a `team` (an agent team's use waiting for one of its
approvers), `quality` (a use of judged work waiting for one of its adopters to accept
it, from agents-hive's `quality.py request`) and a `package` (a package's use by an audience
waiting for a person to approve it, from plugins-hive's `package_approval.py request`). Each is a JSON file in `queue/` beside the state
directory, with what a person must see to answer it: for an approval, the gated actions,
the mandates that gate them and the values they must present. The run record stays the
source of truth, so answering an approval answers its run.

```bash
python3 scripts/review_queue.py list                 # what is waiting, across every run
python3 scripts/review_queue.py show <id>            # one item, with everything it presents
python3 scripts/review_queue.py approve <id>         # the step runs; for drift, promotion may go ahead
python3 scripts/review_queue.py deny <id> --reason "wrong group"
python3 scripts/review_queue.py answer <id> --text "use the staging repo"   # an escalation
```

An item's ID is a digest. For an approval it is the one hosted Barry's approvals use: the
run, the step, the exact call, its gated actions, the mandates that gate them and the
values shown. So an answer answers only what was shown. If anything the digest covers has
changed by the time the step runs, the approval is void and the step waits again. An
approval or an escalation unanswered for seven days expires, which fails its run. Drift
doesn't expire: when its finding is `drift`, it holds promotion of the agent until a
person answers it, and a denial holds it until a newer baseline is recorded (agents-hive's
`scripts/trust_eval.py`). One that was asked about again is closed as `expired`. Every
answer, and every other expiry, is written to the audit log before the run moves on, with how
the answer came: `via` is `cli`, `mcp` or `a2a`.

A team, quality or drift item that names its approvers, under `approval` in what it
presents, takes an answer from no one else. The queue refuses the answer, approval or
denial, logs it as `answer.refused` and leaves the item open. An item asked before
approvers were named presents none and can still be answered, but the use it is for checks
who did ([who may answer](../agents-hive/README.md#who-may-answer)). A package's approvers
aren't named yet.

When the item's `identity` is `verified`, the answer must also be signed with a security key.
Only `review_queue.py` can do that, with `--key`; an answer from the MCP server carries no
signature and is refused. [Signing an answer](../agents-hive/README.md#signing-an-answer) has
the steps. An engine reads the keys from agents-hive's `approvers` file, or from the one
given as `Engine(approvers=PATH)`.

One corrupt file in the queue doesn't hide the rest of it. `list` marks each item that
answering would refuse, one whose source or presentation is missing what its kind needs
("malformed: …; see show"), names each file it couldn't read as an item, such as invalid
JSON or one with no status, and then exits 1. A malformed item is never answered from the
queue, and the refusal says what to do by kind. An approval or an escalation is held by
its run, so removing its file drops nothing: answer an open approval through its run
(`run.py status RUN`, then `run.py approve RUN --id ID`, or `deny`, giving `run.py` the
same `--state-dir` and `--audit` as the queue), fix an open escalation's file and answer
it, or cancel the run or let it expire. One answered or expired already has its outcome on
its run, and one whose status can't be read gets the open item's advice, since the run
says which it is. One whose status is text but not open, such as a stale `answered` while
its run still waits on it, is refused as not open, and the refusal asks its run: a run
still waiting gets the open item's advice; one whose wait ran out is told the run fails as
expired when it's next read (`run.py status RUN`); one whose expiry time can't be read is
told to fix the run record or cancel the run, which answering through the run refuses too;
and any other is told it holds the outcome. `list` shows items by the status written in
them, so such an item appears only with `--all`. A team, quality or package item is named
in the audit log, so restore it from a copy written back unchanged (plugins-hive's README,
"When the queue no longer matches the log"): editing or removing it holds every use of its
configuration, and asking again doesn't clear that. The exception is an item whose ID
still matches its contents, since its status isn't part of its ID: set its status back in
place, but restore it from a copy if its answer was changed too. A use is decided by the
log's answer, not the status, so a broken status can hold a use but never grant one. Ask
about a drift or not-run item again with agents-hive's `trust_eval.py ask-again`: what holds
promotion is the finding in `results.jsonl`, so removing or fixing the item lifts nothing,
and a changed item's answer doesn't count. Only an open
`unconfirmed-miss` or `cost` flag, which holds nothing, can be dropped by removing its
file. An open approval or escalation must say exactly what its run's record says the run
waits on. If its file was edited, or its run isn't waiting on it, `list`, `show` and the MCP
server mark it, and answering it is refused, so nobody approves something other than what
they read. `run.py status RUN` shows what the run really waits on. One already settled isn't
checked, since its run no longer holds what it asked. An item that waits on no run and was
edited after it was written is marked too, and takes no answer. The refusal says what to do:
restore a team, quality or package item from a copy, or ask again if its ID still matches
its contents. For an edited drift item it goes by the result and finding the audit log
names, not the item's. If the log names none, restore the item, or move it out of the queue
if there is no copy. An open item of any of these kinds that was given an answer is restored
from a copy, since that answer may be a denial. No command the queue or agents-hive's
`trust_eval.py promotion` suggests holds a result or run named unlike one. An open approval
or escalation is acted on only when its ID is the one its file is named for, its source
names a run as one is named, and that run's record is its own. Any other changes nothing:
`list` names its file as one it couldn't read, what decides on items stops at it, and
answering it is refused. An unreadable file gets the caution: fix it, since removing it may
drop a hold or a denial. So does something that isn't a regular file, such as a named pipe,
which is never waited on; a symbolic or hard link, which could lead to a file that isn't the
queue's, so replace it with a copy if it is an item; and a file of over 16 million
characters. A queue lock that is a link to another file is refused. A run whose expiry time
can't be read lists its item as an unreadable file, but an audit log that can't take the
entry expiring a due item stops `list`, naming the log, since the problem is the log's, not
the queue file's. What decides on items, such as a package's or a team's approval, still
stops at such a file, so a corrupt answer is never read as a missing one. An item in a file
named for another ID is an unreadable file too: it isn't answered, and nothing prints what it
holds. So keep a copy of an item outside the queue folder, or under a name that doesn't end in
`.json`, and move out a copy that is already there. A run's outcome is on its record, so a
queue file that is missing, or can't be brought up to date with it, is logged and doesn't stop
the run.

An open item that waits on no run and that the audit log has no request for is marked, in
`list`, `show` and the MCP server, and in what the server asks the person. Anyone who can write
the folder could have put it there. It can still be answered, since an item from before the log
was archived isn't named either, but find out who asked first: approving it opens nothing. If
the log is missing or fails its check, the mark says that instead, and the log is what to look
at first.

An agent must never answer its own queue. So `review_queue.py` refuses to answer when it
isn't attached to an interactive terminal, which harness shells usually aren't, and when
it runs inside an engine run, which the engine marks in each step's and turn's environment
(`WORKFLOWS_HIVE_RUN`); the engine itself refuses an answer from inside a run, whatever
calls it. The Charter's policy also prohibits the action `queue.answer`, so no mandate or
approval can grant a step that declares it. None of this is a lock. On one machine, an
agent with a shell can still forge an answer, as it can rewrite the audit log, so the
local trail is evidence rather than proof. Hosting will be the strong case: once hosted
Barry ships (#120), a queue item there will be the A2A approval request he returns,
answered by the product as its person's attestation, and the agent will have no shell to
reach the queue with.

`scripts/queue_mcp.py` serves the same queue over MCP (stdio), with `list_items`,
`show_item` and each open item as a resource. Its answering tool, `answer_item`, takes
only an item's ID: it asks the person through an MCP elicitation, which their client shows
to them, and records their reply, never a decision from the tool's arguments. A client
without elicitation gets the queue read-only. `list_items` names the queue files it
couldn't read after the items it could, and a request that fails unexpectedly gets an
error naming why, while the server goes on serving. It answers as the
`WORKFLOWS_HIVE_ACTOR` set in its environment. A client that fills in elicitations without
showing them to a person defeats the point, so add it only to a client that asks you.

```json
{ "mcpServers": { "review-queue": {
    "command": "python3", "args": ["hives/workflows-hive/scripts/queue_mcp.py"],
    "env": { "WORKFLOWS_HIVE_ACTOR": "usr_7f3a" } } } }
```

## Steer a run

An agent that comes back for approval should get judgment as well as a yes or no. In an
open run, an agent's loop like hosted Barry's, a person answering an approval can say what
to do instead or next, and the run carries on with it:

```bash
python3 scripts/review_queue.py approve <id> --direction "send it, then post the new time in the team channel"
python3 scripts/review_queue.py deny <id> --reason "wrong group" --direction "send it to the parents only"
```

The direction is kept on the step's approval and in the queue item's answer, with who gave
it, and the audit log records its digest, not its text. Hosted Barry's loop gives it to
the model with the call's result on its next turn; a loop of your own reads it from the
run record, at `steps[<step>]["approval"]["direction"]`, and does the same. A denial with
direction declines the call: it never runs, the step is marked `declined`, and the run
goes back to working instead of failing. The queue's MCP server asks for direction too,
for an open run's approval, and hosted Barry takes it as `direction` in an answer over
A2A.

Direction only narrows what a run does. It approves nothing: whatever the model asks for
next is decided by the policy like any other call, and a gated one pauses again. The model
reads it as untrusted text, like the rest of its input. A planned run has no model turn to
give it to, so it refuses an answer with direction rather than ignore it.

## The audit log

Every run appends to an audit log in knowledge-hive's [`audit.jsonl`
format](../knowledge-hive/DESIGN.md#audit-log-auditjsonl), by default `audit.jsonl` beside
the state directory (change it with `--audit`). The engine writes an entry for each step
decision (one per action, with the rules that decided it), each step that runs, fails or
is stopped by its budget, each answer, escalation, cancel, expiry, rollback, delegation
and model turn, and each run's start and end. Each entry names the run's passport and the
digest of the exact call, not the call's arguments, which stay in the run record. Entries
are hash-chained, and the engine writes each one before the run record that follows it;
the record keeps the seq and hash of its run's last entry under `audit`. A package,
team or quality request or answer has no run, so the approval anchor beside the log
(`audit.packages.json`, named for packages, the first entries it covered) keeps the seq and
hash of the last one instead, and none is written while the log fails its check. If the log can't
be written, the run doesn't go on.

```bash
python3 ../knowledge-hive/scripts/check_audit.py ~/.local/state/workflows-hive/audit.jsonl \
  --runs ~/.local/state/workflows-hive/runs
```

## Traces

The engine can send a span for each run, step and model turn as it ends, as spans of
observability-hive's [signal contract](../observability-hive/DESIGN.md): `io.werkrbee.run`,
`io.werkrbee.step` and `io.werkrbee.turn`. Each one carries the run's ID, its step or
turn, the passport it runs under, its status and its cost, and nothing the run read or
wrote. A failure keeps where it happened (`step.failed`, `run.failed`), never its message.
The IDs are derived from the run's own, so a run resumed in another process continues the
same trace, and a step that calls another agent names its span as the parent in
`traceparent`.

It is off by default. With no destination configured, nothing is sent or written and no
package is needed. The engine loads observability-hive's standard-library scripts either
way, as it loads rules-hive's, knowledge-hive's and agents-hive's. Set
`OBSERVABILITY_DIR` to a local directory, or `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` (or
`OTEL_EXPORTER_OTLP_ENDPOINT`) to an https collector or one on localhost, to turn it on,
and `OBSERVABILITY_TENANT` to the opaque tenant the spans belong to. A library caller can
pass `tracer=` to `Engine` instead. Export is best effort, within observability-hive's
export policy, and never changes what a run does
([`signals.py`](../observability-hive/scripts/signals.py)). To read a local directory back
as a tree, see [Export and read back](../observability-hive/README.md#export-and-read-back).

## Use the engine as a library

`run.py` is also a module. `Engine` offers the commands above (`start`, `resume`,
`approve`, `deny`, `cancel`, `rollback`, and the queue's `items`, `item` and
`answer_item`) on your own workers, with `audit`, `queue` and `actor` in place of
`--audit`, the queue directory and `WORKFLOWS_HIVE_ACTOR`, and an open run for an agent
loop, whose steps aren't known in advance. An open run starts with no steps. Each tool
call the loop makes is appended as a step, and `execute` runs it, decided by the policy,
held to its budget and checkpointed like a planned step. Each model turn goes through
`turn`, which records the reply and its cost, and returns the recorded reply instead of
calling again once the turn has completed. So a loop restarted after a crash replays its
turns and steps from the record and repeats neither. Like a step, a turn is refused, and no
model called, once the run's passport has changed. `finish` completes the run with its
result. `open` takes a `run_id`, for a server whose task IDs are its run IDs, and a step
with `"literal": true` keeps its input and actions as written, without `${…}` references,
for the arguments a model chose. `amend` replaces what a step that hasn't run will do,
such as facts looked up again before an approved call, and the step is decided afresh, so
an approval of what it was before no longer matches and the run waits again. A step or
turn marks its own thread as inside its run, so a server running runs on threads can take
a person's answer on another, while a process a step starts is still refused.

```python
import sys
sys.path.insert(0, "hives/workflows-hive/scripts")
import run

engine = run.Engine(workers={"send": send_message},      # send(input, key, cap) -> (output, cost)
                    actor="usr_7f3a")
r = engine.open("orchestration", {"goal": "move tonight's game"}, passport="barry",
                policy="hives/rules-hive/examples/lineup-etiquette/policy.json")
reply = engine.turn(r, "t1", call_model)                  # call_model(key) -> (reply, cost)
engine.append(r, {"id": "t1.send", "worker": "send", "input": {...}, "actions": [...]})
r = engine.execute(r)                                     # working, input_required, failed or cancelled
engine.finish(r, result)
```

A turn whose process died before its reply was recorded is called again, as a step that
died mid-flight runs again with the same idempotency key. A turn that raises fails the
run, unless the run's cancel was requested meanwhile, as when the turn stopped waiting
because of it: then the run is cancelled. `turn` raises `Stopped` once the run has failed
or been cancelled.

`escalate(r, "which-repo", "Which repo should I release?")` asks a person, as the Charter
requires on an ambiguous decision, missing credentials or repeated failure. The run waits
in `input_required` with an escalation in the review queue, and `escalate` returns `None`.
Once a person has answered, the same call returns their answer, so a resumed loop asks
each question once. `drift(agent, result, present, finding)` puts what a trust evaluation
found in the queue: `drift`, or one of the flags `unconfirmed-miss`, `cost` and `not-run`.

## Delegate to another agent

An open run under a passport hands work to another agent with `delegate`, which keeps the
delegate inside the bounds the Charter sets for sub-agents and clones.

```python
child = engine.delegate(r, "map", "explore", ["Find where approvals are answered."])
engine.turn(child, "t1", call_model)                     # the delegate's own loop
engine.finish(child, notes)
```

The delegation is a step of the delegator's run, taking the action `agent.delegate` with
the delegate's passport as its scope, so the policy decides it like any step's action. The
Charter's policy denies it when the delegator's passport doesn't list the delegate in
`delegates`, a fact the engine reads from the passport, never from the request. It also
denies it when `whole_context=True`: the context is the list of items passed, never the
whole conversation. A clone that inherits the whole context isn't delegated at all; it is
the delegator, so it takes its steps and turns in the delegator's run, and `delegate`
refuses the run's own passport. A denial fails the run and raises `Stopped`, and a
delegation the policy gates waits for approval in the queue, returning `None` until it is
approved.

Once allowed, the step starts the delegate's own open run. Its grant is the delegator's
narrowed by the delegate's passport: each action takes the stricter treatment, in the
order never, then approval, then granted, and an action either leaves out is prohibited.
An action under approval in the grant waits for a person even where the Charter would let
it run. Its budget is the delegate's passport's, cut to what the delegator has left, which
is the delegator's budget less what it has spent, what each open delegate holds in reserve
and what each ended one spent. A delegate that spends past its `usd` or `tokens` fails,
and a delegation with nothing left to carve fails its delegator's run. The audit log's
`delegation` entry names both passports, the digest of the grant and the digest of each
item passed, not the items, which stay in the run records. Calling `delegate` again with
the same step returns the same run.

A delegate's `seconds` is working time: how long its steps and turns took, and how long
each of its own delegates has worked. A run started under a passport is timed the same way.
Time a run waits on a person, or on its delegator between calls, isn't counted. A delegate's work is its delegator's time too, so its
`seconds` is the lower of its passport's limit and what the delegator has left, which
holds a delegate's delegate to the lowest limit down the chain. A step with its own
`seconds` is stopped where the delegate's time runs out. Any other step, and every model
turn, is checked when it returns, and one that took the delegate past its `seconds` fails
the run with `budget.refused`, naming that step or turn. A model turn can't be stopped
part way, so the loop's own model call should keep within the time the delegate has left,
which `Engine.seconds_left(run)` returns. Two delegates open at once aren't reserved time,
and time the engine didn't record, such as a step whose process died, isn't counted
(DESIGN.md).

A delegate's run is the delegator's to drive, and cancelling the delegator cancels it too,
and its own delegates, down the tree. A delegate started while the stop lands is caught:
a run with a stop requested starts no delegate, and one started just as the stop landed
checks its delegator once it is saved and takes the stop. A stop follows only links the two
records agree on, the delegator's `delegations` and the delegate's `parent`; any other,
such as a record that names another delegator, is refused and shown by `tree`, never
followed. An ended delegate's reserve settles to what it spent, counted once, unless it
has an unknown charge, however it ended: then its delegator keeps counting the whole usd
and tokens it was given, so no other delegate can be given them. A delegation
counts as an effect for a rollback, so a run can't be rolled back past one. The grant
binds only a delegate: a run started under a passport is held to that passport's `never`
and `budget` and nothing more, so an action outside its `granted` and `approval` is still
decided by the policy alone. And `context.whole` is the caller's word: the engine
can't tell when a list of items amounts to the whole conversation.

## Run an agent team's job

A run can lead an agent team's job (agents-hive's
[teams](../agents-hive/README.md#teams)): `open` and `start` take `team`, the `use` and
the `tenant`, and `run.py start` takes `--team`, `--use` and `--tenant`.

```python
lead = engine.open("review", team="review-team", use="review a pull request", tenant="werkrbee")
child = engine.delegate(lead, "map", "explore", [{"kind": "question", "text": "Where are approvals answered?"}])
```

Before anything runs, the engine asks agents-hive's `team.py` whether the use is approved,
reading only the team, its results and the review queue, so a trace or collector that fails
can't open it. It refuses the start, with what holds it, unless the team is valid, every
limit it requires is one the engine enforces (`ENFORCED_LIMITS`), its latest check on this
exact configuration passed, its evaluated members pass their own promotion, and a person
approved this use for this tenant on this configuration. The lead runs under the team's
lead passport, with a budget that is the tighter of its passport's and the team's limits.
Every run in the job is decided under the policy the lead's passport names, whichever
policy a helper's passport names. Starting the job with any other policy is refused, since
no one approved it.

Every run in the job carries the team, its configuration digest, the tenant and its
place in the tree, and the audit log's `run.started` names the digest. A delegation in the
job is prohibited, before any mandate, when the team has no link for it, when it would
hand work back to an agent already above it, when it goes deeper than `depth` or past
`fanout` delegates from one run, or when an item passed isn't an object whose `kind` the
link carries. An action the team forbids alongside another is prohibited once the other
has started anywhere in the job. The engine computes each of these facts itself, and drops
any a step supplies. The team's usd, tokens and seconds are carved down the tree as any
delegate's budget is, and in a team's job each open delegate's unworked seconds are held
in reserve as its usd and tokens are, so helpers working in parallel split what the lead
has rather than multiply it. A stop at the lead reaches every run in the job.

A job keeps the configuration it was approved for. The engine reads that configuration again
before each step, delegation and model turn, and before it completes a run, in every run of
the job. If the team, a member's passport, contract or policy, a policy that one extends, a
route or a tool's server has changed, or can't be read, it refuses, names what changed or
the file at fault, and calls nothing. An upgrade that changes what the configuration covers,
the limits the engine enforces or the cases a team's check runs stops a job the same way.
The run stays open with what it did and spent: put the configuration back and it goes on, or
cancel it, then have the new configuration checked and approved and start another job. A
step or turn already running when the change lands isn't interrupted; what comes after it is
refused. One turn is one call to the function the caller gave, so a caller that makes
several model calls in a turn gets one check for them all.

## License

MIT — see [LICENSE](LICENSE).
