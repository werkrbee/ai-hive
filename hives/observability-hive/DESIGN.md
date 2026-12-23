# observability-hive design note

Status: accepted with the hive (#375). It defines the signal contract every producer and
reader in this hive uses: what a signal is, how it joins the records its owners keep,
which standards it follows, and what it may never carry. The boundary it works inside,
and why this is a hive of its own, is in [`docs/observability.md`](../../docs/observability.md)
(accepted, #374). Standards were checked on 2026-11-27 against the model files of each
pinned release.

## A signal

A signal is one JSON object, one per line in a file of signals, in one of four kinds:

- an **event**, something that happened at one time: a run started, a step was decided, a
  request was refused;
- a **metric**, a number over a window: a duration, tokens, cost, coverage;
- a **span**, one unit of work with a start and an end, in a trace;
- an **evaluation**, a reference to a judged result that knowledge-hive keeps.

An evaluation signal points at a `results.jsonl` entry; it never holds the result, so
there is still one record of it. The four kinds are evidence types, not concerns: a span
can be evidence of health, performance and cost at once.

The shape is in [`schema/signal.schema.json`](schema/signal.schema.json), and the names a
signal may use are in [`schema/conventions.json`](schema/conventions.json).

```json
{"contract": "1.0", "kind": "span", "name": "io.werkrbee.step", "tenant": "tenant-a",
 "source": {"producer": "workflows-hive/engine", "version": "7c8e2cf"},
 "conventions": {"genai": "v0.1.0", "core": "v1.45.0"},
 "observedAt": "2026-11-27T14:00:10Z", "basis": "measured",
 "correlation": {"agent": "barry", "agentVersion": 6, "runId": "run_01J…", "step": "s1"},
 "trace": {"traceId": "4bf9…4736", "spanId": "b7ad…3331", "parentSpanId": "00f0…02b7", "sampled": true},
 "startAt": "2026-11-27T14:00:10Z", "endAt": "2026-11-27T14:00:38Z", "status": "ok",
 "attributes": {"gen_ai.tool.name": "patricia.review", "io.werkrbee.step.status": "completed"}}
```

Every signal has `contract`, `kind`, `name`, `tenant`, `source`, `conventions`,
`observedAt` and `basis`. A span adds `trace`, `startAt`, `endAt` and `status`; a metric
adds `value`, `unit` and `window`; an evaluation adds `outcome` and the `correlation`
that names its result. [`examples/slice.jsonl`](examples/slice.jsonl) is the first
vertical slice written as signals: hosted Barry's run, its turn and its step, the A2A
call to Patricia, her task and her model call, in one trace, with the metrics, events and
evaluation beside them.

## Correlation

`correlation` holds the opaque IDs that join a signal to its owners' records. Every one
is optional. An absent ID leaves a signal unattributed, and a reader keeps an
unattributed signal and counts it; it never guesses a join from times or names. Each ID
is the owner's, spelled as the owner spells it:

| Field | Joins | Owner |
|---|---|---|
| `agent`, `agentVersion` | A passport's `passport` and `version`, the inventory's key (#143) | agents-hive |
| `passportSha256` | The audit log's `agent.sha256` | agents-hive, knowledge-hive |
| `runId`, `step`, `turn` | The run record, and the ledger's `runId` and `step` (#142) | workflows-hive, knowledge-hive |
| `taskId`, `client` | The ledger's `taskId` and `client` | knowledge-hive |
| `call` | The audit log's `call` | knowledge-hive |
| `approval` | The run record's `pending.id` and the review queue's item | workflows-hive |
| `evaluation`, `outcome` | A `results.jsonl` `id` | knowledge-hive |
| `change`, `deployment` | An eval result's `commit` and `deployment` | knowledge-hive |

What isn't there is deliberate. A ledger entry has no ID of its own, so a signal joins it
through `runId` and `step`, or `taskId` and `client`, the keys the ledger already has,
and not through an ID this hive would have to invent. A person appears nowhere: the audit
log's `by` stays in the audit log. `client` is the calling app's ID, never a person's.

**The joins with the work that owns them.** #142 joins the ledger with outcomes; a signal
carries the same `runId`, `step`, `taskId` and `outcome` keys so that #381 can link a
cost-per-outcome row to its traces without computing it again. #143 lists agents; a
signal's `agent` and `agentVersion` are its key, and #377 adds lifecycle evidence beside
it. #144 emits spans; they are spans of this contract, with these names and this
correlation. The FinOps work (#346, #347, draft #353) owns the cost taxonomy: a cost
signal is in US dollars and tokens, the ledger's units, with the ledger's basis, and the
attribution dimensions FinOps names (product, team, tenant, agent, model, workflow,
environment) map to `tenant`, `correlation` and labels when its taxonomy lands. Nothing
here changes the ledger, the run record or the audit log.

## Time, units and what is known

`observedAt` is event time, by the producer's clock. `ingestedAt` is when a sink or a
reader received it, by its own. A signal observed more than five minutes after it was
ingested has a producer whose clock is ahead; the checker keeps it with a warning, and a
reader orders by `observedAt` within one producer only. Times are UTC, with `Z`.

A metric's `unit` is the [UCUM](https://ucum.org/) unit the conventions give for its name:
`s` for durations, `{token}`, `USD`, and `1` for a share. Its `window` is the interval it
covers.

`basis` says how a figure was arrived at: `measured` when the producer or provider
counted it (the ledger's `metered`), `estimated` when it was computed (the ledger's
`estimated`), and `unknown` when nobody knows. An unknown metric has a `value` of `null`,
never `0`, and a `null` value is always unknown. No evidence about an agent is unknown,
never healthy. The pinned GenAI token metrics differ: they record `0` when a response has
no usage. A House signal keeps `null`, and the local file keeps it as written. An
exporter that writes those metrics to a backend (#382) must carry the unknown alongside,
such as with `error.type`, rather than let it read as zero tokens.

Three house metrics say how good the evidence is:

- `io.werkrbee.freshness`: the age of the newest signal for an agent.
- `io.werkrbee.coverage`: the share of the expected producers or records that reported in
  a window.
- `io.werkrbee.cost`: spend in a window, from the ledger.

A reader's `freshness` reads an agent with no signal as `unknown`, and one whose newest
signal is older than its threshold as `stale`.

**Sampling.** `sampling.rate` is the share of such signals kept; it is `null` when
unknown and absent when nothing was sampled out. Counts read from sampled spans are
estimates. Metrics, events and evaluations aren't sampled, and no audit entry, budget or
approval reads a signal, so sampling can't weaken them.

**Cardinality.** An ID has no bound on the values it takes, so it never labels a metric.
A metric's attributes are labels only (conventions.json's `label` class), and its
`correlation` names its agent and version and nothing else. Run, task, step, call and
trace IDs go on spans and events.

## Standards and versions

The pins are in `conventions.json`:

- **Trace context:** W3C Trace Context Level 1, a W3C Recommendation of 2021-11-23.
- **GenAI conventions:** OpenTelemetry's GenAI semantic conventions at v0.1.0, published
  2026-11-21. This is their first release in their own repository; its manifest marks the
  whole registry as development.
- **Core conventions:** OpenTelemetry's core semantic conventions at v1.45.0, which v0.1.0
  depends on.

Each attribute in `conventions.json` records where it comes from and how stable it is. On
these pins every GenAI, MCP and A2A attribute the House uses is `development`, and only
`error.type`, from the core conventions, is `stable`. Development means a release can
rename or remove an attribute, or change what a name counts, and v0.1.0 did all three. It
replaced `gen_ai.workflow.name` with `gen_ai.agent.name` and
`gen_ai.usage.cache_creation.input_tokens` with `gen_ai.usage.cache_write.input_tokens`,
renamed the provider `mistral_ai` to `mistral`, split `gen_ai.client.token.usage` into
input and output token metrics, and stopped reporting inference, agent, tool, embeddings
and retrieval operations on `gen_ai.client.operation.duration`, giving most of them a
metric of their own.

What the conventions don't name goes under the House's namespace, `io.werkrbee.`: the
run, step, turn and task spans, the house events, the cost, coverage and freshness
metrics, and attributes such as `io.werkrbee.capability`. It is the same reverse-DNS name
the A2A server already uses in MCP `_meta`, as `io.werkrbee/idempotency-key`. A house name
is replaced by a convention's when a pinned release defines one, through a migration.

**Moving the pins** is a reviewed change to `conventions.json`. It moves the pins, adds a
migration covering every breaking change the new release makes to a name the House uses,
and adds an older record to `examples/`. A record names the conventions it was written
under, and a reader reads an older record through its migration (`migrate` in the
checker). The migration renames attributes, attribute values and metrics, keeps what the
record was written under in `migratedFrom`, and never edits the record it read.

The migration from core v1.41.0 covers exactly the changes listed above. An old duration
on `gen_ai.client.operation.duration` moves to the metric v0.1.0 gives its operation:
inference to `gen_ai.client.inference.duration`, agent calls to
`gen_ai.client.invoke_agent.duration`, tool calls to `gen_ai.execute_tool.duration`. One
whose operation has no replacement the House uses (embeddings, retrieval), or that names
no operation, can't be read under the pins and is refused. So is a record whose
conventions nothing pins or migrates. Neither is read by guesswork. Any other name a
v1.41.0 record used that the House doesn't list is refused like any unknown name.

**The contract's own version** is `MAJOR.MINOR`. A minor release only adds optional
fields; a reader reads any minor of its major, and keeps a field from a newer minor with
a warning, unread. A major release is a new contract with a migration.

## The trust boundary

A trace ID is a correlation handle. It never identifies a caller, grants anything or
decides anything. Authentication and authorization stay where they are, in the A2A
server's tokens and the approval policy.

- **Incoming `traceparent`** is parsed strictly (`parse_traceparent`). A malformed
  header, an all-zero ID, version `ff`, or extra fields on version `00` is dropped, and
  the receiver starts a new trace; nothing is repaired. A later version is read by its
  first four fields, as the spec says. A receiver may also start a new trace on any call
  from outside its trust boundary and link the incoming one, so a caller can't attach its
  work to another tenant's trace.
- **`tracestate`** is neither read nor forwarded: a receiver continues only the IDs in
  `traceparent`, and the House writes nothing into `tracestate`, so nothing personal can
  travel in it, as the spec requires.
- **Baggage** is dropped by default (`baggage`). A product can allow keys by name, and a
  kept value is checked like an attribute.
- **Tenants.** Every signal has an opaque `tenant`, and every read takes one. A read
  given signals of another tenant refuses them (`CrossTenant`) instead of filtering
  quietly. The same run ID or trace ID in two tenants is two runs. This holds offline as
  well: a projection is built for one tenant at a time.

## Privacy

The default is content-free metadata: IDs, times, durations, counts, units, outcomes and
states. A signal carries none of the following:

- what was said: prompts, completions, system instructions, chain-of-thought, tool
  arguments or results, retrieval or memory queries, or an evaluation's explanation;
- message text;
- secrets or credentials;
- raw identities;
- sensitive paths or URLs.

No quality or security signal in this hive needs any of them.

- **An allowlist, not a blocklist.** An attribute is kept only if `conventions.json`
  names it. A name it doesn't know is dropped, so a new field in a producer stays out
  until someone reviews it in.
- **Content attributes** are listed, in the `content` class, so that they can be refused
  by name. A signal carries one only under a **capture exception**: a `capture` object
  naming the product policy that allows it, the exact fields, and a retention of 1 to 400
  days. The exception belongs to a product's own policy and its storage's access rules;
  this hive ships none and turns none on. A captured value is structured, as the pinned
  conventions require of message attributes on spans and events, so it can't be checked
  as a string; that is why capturing is a policy decision, not a default. Every other
  attribute is a scalar. Content never goes on a metric.
- **Sanitizing happens first** (`sanitize`), before a signal is queued, written or
  exported. It drops by name and returns the dropped names, never their values. Any
  string value that reads as one of these is dropped, and is refused by the checker:
  - an email address;
  - a bearer token, a JSON Web Token or an API key;
  - a URL with credentials or a query;
  - a home directory path;
  - anything longer than 256 characters.
- **Exceptions.** An error is recorded as `error.type`, its class name (`error_type`),
  never its message, which can hold a path, a token or what the user said.
- **Retention and access.** Signals are derived evidence, not records of authority. A
  product keeps them only as long as it needs them for observing, and they can be rebuilt
  from their owners' records. Anyone who can read the owners' records may read the
  signals derived from them, and no one else. A captured field is kept no longer than its
  exception's retention.

## Threats

| Threat | What stops it |
|---|---|
| A caller forges `traceparent` to join another tenant's trace | Strict parsing, a new trace at the boundary, and no join across tenants |
| Trace IDs read as identity or permission | They grant nothing; auth stays with tokens and the policy |
| Baggage carries a user ID or a secret in | Dropped by default; allowed keys are checked |
| A producer adds a prompt or a payload to an attribute | The allowlist drops unknown names; content needs a capture exception |
| An exception message leaks a path or a token | Only the class is kept |
| A run ID used as a metric label explodes cardinality | Metrics take labels only, and no correlation but the agent |
| Two tenants collide on a run ID | Every read is scoped to one tenant and refuses others |
| A skewed clock reorders events | Warned; ordering is within one producer |
| A telemetry outage hides a failing agent | No evidence reads unknown, never healthy |
| A dashboard is mistaken for proof | Signals are derived; gates read their owners' records, never signals |
| A convention rename or change of meaning silently breaks a view | Pinned versions; a migration for every breaking change to a name the House uses; a changed meaning with no replacement, and unpinned records, refused |

## What the checker holds you to

`scripts/check_signals.py` checks a signal against the schema and against these rules:

- its name is one `conventions.json` gives for its kind, and a metric's unit is the one
  given for it;
- every attribute is in `conventions.json`, with its type;
- a metric's attributes are labels, and its correlation names only its agent and its
  version;
- only a span carries sampling, and no number is NaN or infinite;
- content needs a capture exception that names it;
- no string reads as sensitive;
- a span ends no earlier than it starts and isn't its own parent;
- a metric's value is `null` exactly when its basis is `unknown`;
- the conventions are pinned or migrate, and a name that changed meaning with no
  replacement is refused.

A newer minor's fields and a skewed clock are warnings. With no arguments it checks
`examples/`: every signal in a `.jsonl` file must pass, and every case in
`examples/invalid.json` must fail with the error it names. The tests in
[`tests/`](tests) cover missing IDs, old records, clock skew, tenant collision, malicious
attributes and baggage, and sensitive exception messages.

## Emitting spans

`scripts/signals.py` is the emit seam (#144). The engine and the A2A server ask it for a
`Tracer` once, and get none unless an OTLP endpoint is configured. A `Tracer` sanitizes a
span's attributes, builds it as a signal of this contract, checks it, and hands it to a
sink. A span that fails its check is dropped and counted, and a sink that fails is ignored.
So telemetry never changes what a run, a task or a model call does, and it never raises
into one.

**IDs.** A run's trace ID is a hash of the tenant and the run's ID, and each span's ID a
hash of the tenant and what it is a span of: the run, a step's idempotency key, a turn's
key. So the same run gets the same trace in any process that resumes it. A step that calls
another agent sends `traceparent` naming its own span, and the callee, which parses it
strictly, puts its task beneath it. A call with no valid `traceparent` starts a trace of
its own. The hash includes the tenant, so the same run ID in two tenants is two traces.

**On the wire.** The OTLP sink posts the OTLP JSON encoding to an https endpoint, or http
on localhost, with headers from the environment for a credential kept outside the repo.
Correlation IDs become `io.werkrbee.<field>` span attributes and the tenant a resource
attribute. Only spans go over OTLP; metrics, events and evaluations stay in the local
file until #382 maps them.

## Exporting signals

`scripts/export.py` is the pipeline between a `Tracer` and its sinks (#376). It applies
the export policy to every signal before any sink sees it, so a limit holds for the file
and the backend alike, and the order matters: a duplicate is dropped first, then a span
is sampled, then attributes are capped, then the signal's size and the day's budget are
checked.

**The policy** is a JSON file with a name and a version, `schema/export-policy.json` by
default, and a product's own by `OBSERVABILITY_POLICY`. Every limit must be present and in
range, or the whole policy is refused and export stays off with a warning; it is never
patched to something that loads. Changing it is a reviewed change, like moving the pins,
and a health report names the policy and version it ran under.

**Sampling** is of spans only, and by trace: a trace is kept when its ID falls below the
rate, so every producer keeps or drops the same trace and a kept one is whole. A span with
an error is always kept, with no `sampling`, since nothing like it was dropped; a kept span
otherwise says its rate. Metrics, events and evaluations are never sampled. No audit entry,
budget, approval or cost figure reads a signal, so sampling can't weaken any of them; cost
comes from the ledger, and a count read from sampled spans is an estimate.

**Caps.** A signal larger than `signalBytes` is refused. Attributes past the count limit
are dropped in name order. A label, the class that may name a metric's series, keeps at
most `valuesPerAttribute` distinct values per kind; a new value past that drops the
attribute from that signal. IDs aren't capped, because they never label a metric.

**Duplicates and late signals.** A signal's identity is its tenant, trace and span IDs for
a span, and its content, without when it was ingested, for anything else. The pipeline
drops one it has passed in its recent window, and the reader merges what reaches the file
twice, keeping the first, so a run resumed after a crash that emits a span again reads
back once. A signal that ended more than `lateSeconds` before it arrived is kept, counted
late and given its `ingestedAt`, so a reader can tell.

**Volume and cost.** Each pipeline stops passing signals for the rest of a UTC day once
its byte budget is spent, and the file stops at its own daily budget across every producer
that shares it. Files past their retention are removed; nothing else in the folder is
touched. The health report gives the volume and, only when the policy prices a gigabyte,
an estimated cost; otherwise the cost of telemetry is unknown, and so is the cost of
evaluation, which the ledger holds.

**The OTLP sink** queues at most `queueItems` spans and `queueBytes` bytes, retries a
timeout, a refused connection or a 408, 429 or 5xx reply up to `retries` times with
backoff, and never retries another reply or a redirect. Its health gives what it sent,
dropped, failed and retried, what is still queued, and the lag from queueing to sending.
At exit each pipeline flushes for up to `flushSeconds`; a flush that runs out of time says
so, and what is left is lost; the health report it writes shows how much was still queued.
A health report is written only at a flush, so a process killed by a signal Python doesn't
handle, such as an unhandled SIGTERM, leaves its last one, or none; its signals already in
the file stay.

**Imported evidence.** A signal from a harness this House doesn't instrument comes in
through `ingest` with the name of the adapter that translated it. It is sanitized and
checked like any other, and its producer reads as imported in the health report. A
capture exception it carries is its own claim, not this product's policy, so it is
dropped, and the content attributes it would have let in go with it. A
producer the report was told to expect and never heard from reads as unknown. Neither is
read as fully instrumented.

**The local file** is one folder per tenant, a file per UTC day, one signal per line with
sorted keys, written by single appends so producers can share it, readable by its owner
only. The append happens on the producer's thread, the one piece of export that does. A
folder's name is the tenant lowercased, with anything but letters, digits, `_`, `.` and
`-` replaced, and a hash of the tenant as given, so tenants that differ only in case never
share a folder on a filesystem that ignores case, and no tenant names a path outside the
directory. The reader is scoped to one tenant and refuses a file, or a health report,
holding another's. Health reports go beside the signals and name no endpoint, header or
path.

## Ownership and lifecycle

`scripts/lifecycle.py` is the first projection (#377). It is computed each time it is read
and never written, which settles the question `docs/observability.md` left open. A
projection built when it is read can't go stale or disagree with the records it came from.
Writing one down is worth it only on an estate too large to read each time, and the House
isn't one.

**What it reads.** The agents are agents-hive's listing (`roster.py`, #143): their owner,
version, pins, promotion and open review items, with each passport, its execution
contract and its trust evaluations. The evidence is what one tenant's scope file
declares: that tenant's review queue, results files, audit logs and local signal folder,
and the adapters whose imported signals it approves. Nothing else is read. An audit log's
entries are read up to the first break in its chain, and the rest are counted. Signals
come through `export.read`, so another tenant's signal refuses the read.

**States.** Each state is shown beside the record that shows it, with that record's time:

| State | Shown by | Never from |
|---|---|---|
| proposed | The passport in the listing, with when git first committed it | |
| onboarded | The baseline result its passport records | |
| approved | A passed trust evaluation on its current pins, when promotion passes | A trace |
| deployed | An `io.werkrbee.change.deployed` signal, or an audit log rollback to a version | The passport alone |
| review-due | An open review queue item | |
| blocked | Promotion's refusal, computed when read | |
| retired | An `io.werkrbee.agent.retired` signal | Missing telemetry |

`io.werkrbee.agent.retired` is a new event name in `conventions.json`; it names the agent and
its version and carries nothing else. A state with no record reads unknown, and freshness
reads unknown or stale, never healthy. When records disagree, such as a retirement with
activity after it or a version newer than the listing's, both are shown as a conflict and
neither is picked.

**Declared, observed and effective.** What the passport declares (permissions, delegates,
policy, model) is kept apart from what the audit log and signals show it did (actions by
decision, delegations, clients, deployments). Effective access reads not verified, since
nothing here verifies it. An observation is evidence, never a grant, a proof of compromise
or a proof that something is unused.

**Changes that need review.** The purpose, delegates, model, policy and permissions are
compared with the passport at the commit its last passed evaluation names. The comparison
is made only when that passport pins what the evaluation recorded. An evaluation can run on
a working tree that differs from its commit, and then the change reads unknown, not
unchanged. Other flags are an ownerless agent, a missing eval, an allowed action the
passport doesn't declare, a delegation it doesn't name, a deployed version that differs
from the listing's, stale evidence and a stale import. A flag points at the agent's open
review items, so a person can see one is already open before raising another. Raising or
assigning one stays with the workflows-hive review queue and its authorization. The
projection mutates no permission, owner, deployment or review.

**Scope and identifiers.** Access is the files': it reads only what whoever runs it can
read. On top of that it is scoped. The tenant asked for must be the one the scope file
declares, an agent it names must have a passport, and a product's own passports wait on
#65. Identifiers are the owners' opaque ones: passport names, result and review item IDs,
audit log sequence numbers and hashes, deployment and client IDs. The audit log's `by`
stays in the audit log. An agent named in the evidence with no passport is shown as
unlisted, never added to the listing, and the coverage says that nothing here discovers
agents beyond the listing and the evidence read.

## Health, performance and quality

`scripts/health.py` is the second projection (#378). It is computed when read, and scoped
like the first. It reads the tenant's signals and results files, and its own input is a
reviewed SLO file.

**Units and rates.** A unit of work is an `io.werkrbee.run` or `io.werkrbee.task` span that
ended in the window. Completion and error rates are shares of those units, and each one
gives its numerator and denominator. Availability is the share of hours with a completed
unit, of the hours with any unit. Throughput is units per hour of the window. A step's
retries are its spans in one run beyond the first.

**Where time went.** A unit's descendants in its trace, and the human waits in its run (a
paused `step.decided` to the `approval.answered` with the same approval ID), split its
time. Each moment goes to the first of: waiting on a person, a delegate's span, a model
call, a tool or step span, the queue before its first child span, and the agent's runtime.
So the parts add up to the unit's duration, and nothing is counted twice. Delegated overlap
is the delegate's time during which the agent's own model or tool calls also ran. Latency
is p50 and p95 by nearest rank, the value at rank ⌈p/100 × n⌉ of the sorted durations,
with and without the time spent waiting on a person.

**Whose failure.** A failed unit is a source's failure when a model or tool span beneath it
failed, a delegate's when a delegate's span did, and otherwise the agent's. This is a
heuristic read from the trace, not a root cause. Availability buckets are hours counted
back from the end of the window, so a window of part hours never drops its last minutes.
An hour with no units has no evidence, because telemetry was missing or nothing ran, and is
counted apart from an outage. An agent with no evidence is unknown, and its rates have no
denominator rather than reading zero.

**Quality** comes from trust evaluations in `results.jsonl`, with their suite, pins, sample
size and baseline. It doesn't wait on drift correlation (#380). Latency and completion
never stand in for it, and a trend reports a rise or a fall in the scores without a cause.

**Objectives.** An SLO names its agent, owner, indicator (completion, or latency under a
threshold without human wait), objective, window, minimum evidence, burn-rate alert rule,
runbook and maintenance windows. A file missing any of them is refused whole. An objective
with too few units, or stale evidence, reads unknown. The burn rate is the bad share in the
alert window over the error budget, and it needs its own minimum evidence in that window,
the alert's or else the objective's; with less it reads unknown and proposes nothing, so
one failure in a short window can't propose an alert. At or above the rule, outside
maintenance, an alert is proposed. Its key is the objective and the rate-limit slot it
falls in, so every read in that slot proposes the same one. A proposal is printed, never
sent.

**Callers.** A scope file may give `clients`. The read then keeps only the traces of those
callers' tasks, and the waits on a person in their runs, which carry no trace. So no
caller sees another's evidence, and the signal counts are of theirs only. `lifecycle.py`
refuses such a scope, since the audit log it reads names no caller.

## Security warnings

`scripts/security.py` turns evidence the House already keeps into warning records (#379).
It is a projection like the two before it and reads through `lifecycle.gather`, so it
reads the same scope, sources and tenant check, and refuses a scope that gives `clients`
for the same reason.

**Classes and their evidence.**

| Class | Read from | Basis |
|---|---|---|
| prompt-manipulation | A detector's `io.werkrbee.security.flagged` finding | The detector's |
| excessive-access | A passport granting what its ruleset doesn't open; `step.decided` denied; `io.werkrbee.request.refused` | Rule |
| data-exposure | A detector's finding | The detector's |
| high-impact-action | `step.decided` allowed for an action the passport keeps behind approval, forbids or doesn't declare | Rule |
| unmanaged-agent | No owner; evidence naming an agent with no passport or not declared for the tenant; a `delegation` the passport doesn't list (the Charter's `delegate.unlisted`); an unapproved adapter's signals | Rule |

A denial and a refusal are rules that held: they are warnings of an attempt, not of access
gained. The passport check reads the passport's ruleset: an action granted without a
person must be one of the ruleset's open mandates, and one the ruleset or the passport's
own never list forbids is excessive. A ruleset entry that isn't well formed is skipped,
never read as opening or forbidding anything. Unused permissions aren't inferred, since an
observation is never proof something is unused. An agent with no passport is one warning,
with each thing it did as evidence, since there is no passport to hold its actions
against.

**Detectors.** The House ships no detector of injection or exposure; a product registers
its own in its policy file, with the classes it reports, whether it applies a rule or a
heuristic, what it covers and its limits. A finding is a new event,
`io.werkrbee.security.flagged`, with three new attributes in `conventions.json`:
`io.werkrbee.warning.class` and `io.werkrbee.detector`, labels, and
`io.werkrbee.confidence`, a measure between 0 and 1. A finding from a detector the policy
doesn't register for its class is unverified, with low confidence, and its detector's
coverage reads unknown. Each detector's findings are their own warnings, so an
unregistered source neither hides a registered one's finding nor counts as backing it. A
finding with no known class is counted and not shown. A class no detector covers reads not
covered rather than clear.

**Records.** A warning gives its class, the observed fact, its basis and the rule, the
references of every record behind it, its confidence and why, what covers the class and
its limits, the first and last time, its scope (the tenant and the runs, tasks and clients
it names), the owner, a severity and its rationale, what isn't known, and a proposed route.
Warnings with the same class, agent and subject (for a finding, its detector and run) are
one, with a count, and its ID is a digest of those, so it is the same on every read. The
window bounds evidence of events: findings, audit entries, refusals and an unlisted
agent's last sighting. A passport's grants, a missing owner and an unapproved adapter are
current state, read whatever the window.

**Routes.** A route goes to the owner as technical owner, then to the roles the policy
gives the class: security operations, identity and access, incident response (with data
protection and compliance), or governance. A class the policy gives no route goes to a
built-in role: security operations for manipulation and high-impact actions, identity and
access for excessive access, incident response for exposure, and governance for
unmanaged agents. Severity and destinations are the product's.
With no policy a warning is unrated and goes to the owner only; a role with no destination
gets none, and an agent with no owner gets nobody in its place. A destination must be an
opaque reference, never an email address or a phone number. Nothing is sent and no
emergency response is implied.

**Untrusted evidence.** A tool's output, a model's message and log text are data. A
warning's fact is built from fixed wording and the contract's checked labels, and a label
that isn't a plain identifier is shown as unreadable, so evidence can't rewrite a
warning, its severity or its route. Nothing here alters, redacts or reorders the audit
log, and the person in its `by` is never shown.

**What it never does.** It revokes, blocks, deploys, retires, deletes, notifies and
rewrites nothing. A warning widens no passport or approval. Remediation goes through the
gated control plane, which a person drives. `io.werkrbee.request.refused` is in the
contract, but no producer emits it yet, so refusals at the hosted server are read only
once one does.

## Evaluation drift

`scripts/drift.py` sets agents-hive's trust evaluations beside the runtime and change
evidence around them (#380). It is a projection like the three before it and reads
through `lifecycle.gather`, so it reads the same scope, sources and tenant check, and
refuses a scope that gives `clients`, since results files and the review queue name no
caller. It reads only the results files the scope gives; an agent with none reads no
evaluation, never a pass.

**Statuses and dimensions.** An evaluation's status comes from its own findings in
`results.jsonl`: drift, not-run, flagged (unconfirmed-miss or cost, which don't hold
promotion) or pass, and error when its runs, ID or time can't be read. A not-run says
whether the provider errored on cases or the run stopped before the end. Quality is the
last run's cases met of those it answered, with a 95% Wilson interval; task completion is
the cases answered of the suite; safety is the critical cases missed in any run, read from
the suite as it was at the evaluated commit, and unknown when that can't be read. Cost is
the runner's recorded figure, not reconciled with the ledger. Latency and run completion
stay in `health.py`.

**Rubrics.** No evaluator version is recorded, so the rubric is the evaluator
(`trust_eval.py`), the suite path, the suite digest in the passport at the evaluated
commit, and the case count. Evaluations are one series only when all of these match. An
evaluation that names no commit, or whose passport can't be read at it, can't be verified
and is a series of its own. A trend compares a series' last two scores, and says within
uncertainty when their intervals overlap.

**Comparison.** The baseline the passport names is compared with the latest readable
evaluation. If the latest wasn't run, the comparison says so and names the last scored
evaluation on the same rubric; if the baseline wasn't run, there is nothing to compare. If the rubrics differ, it isn't compared. When the score
changed or the latest drifted, it lists:
- the passport parts that differ between the two commits (model, prompt, policy, suite,
  tools, permissions, purpose; connections aren't recorded in a passport);
- `io.werkrbee.change.deployed` signals and audit log rollbacks between the two times;
- the agent's runs and tasks in the period before each, by deployment and client, with
  failures and trace IDs;
- spans that carry either evaluation's ID.

These are linked by agent and time; none is asserted to be the cause.

**Decisions.** Drift items in the review queue are read as they are on disk, never
settled. Open drift holds promotion; an approved drift is an override, a denied one
confirmed it, and an expired one was replaced when it was asked about again. None changes
how the evaluation reads. Promotion is shown by its state and refusal count, because trust_eval's refusal text quotes a denial's reason. An
answer's `by` and reason are never shown, and a decision other than approved or denied
reads unreadable. Whether an approval counts is promotion's to say, from the audit log the
scope gives.

**Untrusted evidence.** Results files, queue items, signals and audit entries are data.
Every ID, suite, finding, result, deployment, rollback record and client shown passes the
same plain-identifier check as `security.py`'s labels, and a version must be a whole
number, so control characters, free text and addresses read unreadable and can't write a
line of the output. An evaluation with an ID that fails the check, or with runs, findings
or case lists of the wrong type, is an error, not a crash. Audit entries that don't
verify are counted, and the checker's problem text, which can quote a field name from the
entry, isn't shown.

**What it never does.** It runs, scores and reruns no evaluation, writes no result,
changes no suite, pin or baseline, answers no review item and waives no hold. A decided
item is named as a candidate for #146, which owns turning decisions into proposed eval
cases; this proposes none.

## Out of scope here

A projection for outcomes (#381) and backend mappings (#382) come later. Each builds on this contract and moves no source of truth.
Nothing here is hosted, live or billable.
