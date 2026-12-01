<p align="center">
  <img src="assets/observability-hive-logo.svg" alt="observability-hive — evidence about the agents, content-free and opt-in" width="620">
</p>

# observability-hive

> **Evidence about the agents, under one contract.** Which agents run, who owns them, how
> they behave, what risks need attention, what they cost and whether accepted outcomes
> improve, from signals that say how fresh and how complete they are.

*Part of the **[ai-hive](https://github.com/werkrbee/ai-hive)** family — werkrbee's House of Hives (skills · rules · tools · agents · and more).*

The **observability** layer of the House of Hives, opt-in. The House already records most
of what a person needs to know about its agents: passports in agents-hive, run records in
workflows-hive, and the ledger, results and audit log in knowledge-hive. Those records are
kept apart and read only after the fact. This hive defines one signal contract that every
producer and reader uses, so the records can be read together, while a run is going and
across harnesses, model providers and backends.

It owns the signal and privacy contracts, and later the export pipeline and read-only
projections. It owns no record of authority. There is no second agent registry, ledger,
evaluator, policy engine or deployment controller here. Every projection can be rebuilt
from its owners' records. No gate reads a signal, so losing telemetry never weakens an
audit entry, a budget or an approval. The boundary is in
[`docs/observability.md`](../../docs/observability.md).

## The signal contract

[`DESIGN.md`](DESIGN.md) defines a signal: an **event**, a **metric**, a **span** or an
**evaluation** reference. Each signal has:

- its **tenant**;
- its **source**;
- the **conventions** it follows;
- **event time** and **ingest time**;
- a **basis** (measured, estimated or unknown);
- the opaque **correlation IDs** that join it to a passport, a run, a step, an A2A task,
  an approval, a ledger entry or a result.

| File | What it holds |
|------|---------------|
| [`schema/signal.schema.json`](schema/signal.schema.json) | A signal's shape |
| [`schema/conventions.json`](schema/conventions.json) | The pinned standards, every attribute a signal may carry with its class and stability, the names per kind, and the migrations from older conventions |
| [`schema/export-policy.json`](schema/export-policy.json) | The export policy it ships, versioned: sampling, caps, the daily volume budget, retries, the local file's retention and the price, if any |
| [`examples/slice.jsonl`](examples/slice.jsonl) | The first vertical slice as synthetic signals: hosted Barry's run calling Patricia over A2A, in one trace |
| [`examples/old-conventions.jsonl`](examples/old-conventions.jsonl) | Signals written under older conventions, read through their migration |
| [`examples/invalid.json`](examples/invalid.json) | Synthetic signals the checker must refuse, each with its reason |

The standards are pinned:

- **W3C Trace Context** Level 1.
- **OpenTelemetry GenAI semantic conventions** v0.1.0. These are in development, not
  stable, so a newer release comes in only through a reviewed migration.
- **OpenTelemetry core semantic conventions** v1.45.0.

What the conventions don't name is under `io.werkrbee.`.

## Content-free by default

A signal carries none of the following:

- prompts, completions, reasoning, or tool arguments or results;
- message text;
- secrets or credentials;
- raw identities;
- sensitive paths or URLs.

An attribute is kept only if `conventions.json` names it. Content attributes are named
so that they can be refused, and one passes only under a capture exception from a
product's own policy, with a retention. An error keeps its class, never its message.
Incoming `traceparent` is validated, baggage is dropped unless allowed, and every read is
scoped to one tenant.

## Check signals

```bash
# The examples: every valid one passes, every invalid one is refused for its reason
python3 hives/observability-hive/scripts/check_signals.py

# A product's own signals, one JSON object per line
python3 hives/observability-hive/scripts/check_signals.py path/to/signals.jsonl
```

The checker needs Python 3 and nothing else. It also holds the helpers a producer uses at
the trust boundary: `parse_traceparent`, `baggage`, `sanitize` and `error_type`. It holds
the reads that stay inside one tenant too, `join` and `freshness`. CI runs the checker on
the examples, and runs the tests in [`tests/`](tests).

## Emit spans

[`scripts/signals.py`](scripts/signals.py) is the seam producers call. The workflows-hive
engine sends a span per run, step and turn through it, and the A2A server one per task, MCP
call and model call (#144). `from_env()` returns no tracer unless a local directory or an
OTLP endpoint is configured, so with observability off nothing is sent or written and no
package is needed; the seam's standard-library scripts are still loaded with the engine
and the server. Turned on, a `Tracer` sanitizes each span's attributes before anything is
queued, checks the span against the contract, and hands it to the export pipeline
(below), which passes it to its sinks:

- `FileSink` writes them to `OBSERVABILITY_DIR`, one tenant's folder each.
- `OtlpSink` posts them in the OTLP JSON encoding from a background thread, best effort.
- `MemorySink` keeps spans in a list, for tests.

Correlation IDs travel as `io.werkrbee.<field>` span attributes, and the tenant as a
resource attribute. A run's trace and span IDs are derived from the tenant and the run's
own IDs, so a resumed run continues its trace, and a step's outgoing `traceparent` names
its span.

```bash
OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=http://localhost:4318/v1/traces OBSERVABILITY_TENANT=local \
  python3 hives/workflows-hive/scripts/run.py start word-count --input path=README.md
```

The endpoint must be https, or http to localhost. A configuration the seam can't honour,
such as a gRPC endpoint, an endpoint in the clear or a policy that doesn't check, leaves
it off with a warning, and the producer still starts.

## Export and read back

[`scripts/export.py`](scripts/export.py) is the pipeline between a producer and its sinks
(#376). It applies the export policy, [`schema/export-policy.json`](schema/export-policy.json)
or a product's own named by `OBSERVABILITY_POLICY`, before any sink sees a signal. It
drops a duplicate, samples spans by trace and never an error, caps a signal's size, its
attributes and a label's values, keeps a late signal and counts it, and stops at the
day's byte budget. It counts every signal it drops, by why. Nothing in it can raise into
the producer. The only work on the producer's thread is the policy and, when a directory
is set, one local append per signal; sending to a backend happens on a thread of its own.

```bash
# Write a run's spans to a local directory, then read them back as a tree
OBSERVABILITY_DIR=/tmp/signals python3 hives/workflows-hive/scripts/run.py start word-count --input path=README.md
python3 hives/observability-hive/scripts/export.py tree /tmp/signals
#   trace 8193c53a…
#     io.werkrbee.run  0.004s  $0.0145  ok  runId=run_0edd…
#       io.werkrbee.step  0.001s  $0.0073  ok  runId=run_0edd… step=read

# Each producer's last health report: counts, sinks, lag, volume and cost
python3 hives/observability-hive/scripts/export.py health /tmp/signals

# Another harness's signals, already in the contract, as imported evidence
python3 hives/observability-hive/scripts/export.py import theirs.jsonl /tmp/signals --adapter their-format
```

The directory holds a folder per tenant, named by a lowercase form of the tenant and a
hash of it so no two tenants share one on any filesystem, with a file per UTC day of one
signal per line and a `health/` folder. Files are readable by their owner only. A resumed run that emits
a span again reads back once, and a span whose parent isn't there says so. A cost no span
recorded reads unknown, never zero. The health report names no endpoint, header or path,
and prices the volume only when the policy gives a price; otherwise its cost is unknown.
An imported signal names its adapter and its producer reads as imported, not instrumented;
a capture exception it carries is dropped with the content it would let in.

## Ownership and lifecycle

[`scripts/lifecycle.py`](scripts/lifecycle.py) shows, for one tenant, each agent's owner,
purpose, declared permissions and connections, what was observed of it, the lifecycle
states its records show and what changed that needs a person's review (#377). Its agents
are agents-hive's listing (#143); it never lists them itself. It is computed each time it
is read and never written, every value names the record it came from, and no check or
gate reads it.

A tenant's scope file declares what is read: the tenant, the agents, the review queue,
results files, audit logs and local signal folder, and the adapters whose imported signals
it approves. A source not given isn't read, and the coverage lines say so.

```json
{"tenant": "tenant-a", "product": "ai-hive",
 "sources": {"audit": ["audit.jsonl"], "signals": "signals"},
 "adapters": ["other-harness"]}
```

```bash
python3 hives/observability-hive/scripts/lifecycle.py list --scope scope.json --tenant tenant-a
python3 hives/observability-hive/scripts/lifecycle.py show patricia --scope scope.json --tenant tenant-a --json
```

Read over this repository's passports with a synthetic audit log and signals, it prints:

```text
agent            version  owner      states                                   freshness  flags
barry            v6       @werkrbee  proposed, onboarded, approved, deployed  fresh      unapproved-connection
charter-review   v1       @werkrbee  proposed                                 unknown    missing-eval
code-review      v1       @werkrbee  proposed                                 unknown    missing-eval
explore          v1       @werkrbee  proposed                                 stale      missing-eval, stale, stale-import
patricia         v10      @werkrbee  proposed, onboarded, approved, deployed  stale      version-differs, stale
security-review  v1       @werkrbee  proposed                                 unknown    missing-eval
unlisted  notes-bot: no passport in the listing, so no owner, last seen 2026-11-28T03:45:27Z
coverage  queue not given
coverage  import other-harness: 1 signal, stale
coverage  no runtime evidence for charter-review, code-review, security-review: unknown, never healthy
coverage  pending #65: only this repository's passports
coverage  only agents in the listing or named in the evidence read are shown; nothing here discovers agents elsewhere
```

A state is shown only beside a record that shows it. A passport alone is proposed, never
deployed, and deployed needs a deployment record: either an `io.werkrbee.change.deployed`
signal or an audit log rollback. Retired needs an `io.werkrbee.agent.retired` signal; an agent
gone quiet reads stale or unknown, never retired. Approved needs a passed trust
evaluation that promotion accepts, never a trace. When sources disagree, both are shown
as a conflict and neither is picked.

Declared permissions, observed actions and effective access are kept apart. An action
the audit log shows allowed that the passport doesn't declare is flagged, and so is a
delegation to an agent it doesn't name. Effective access reads not verified, since
nothing here verifies it. A change to the purpose, delegates, model, policy or permissions
since the passport's last passed evaluation is flagged for review, read from the passport
at the commit that evaluation names, and only when that passport pins what was evaluated;
otherwise the change reads unknown. A flag points at the agent's open review items; the
projection creates, assigns and answers none. An agent named in the evidence with no
passport is shown as unlisted, with no owner, and is never added to the listing.

The read is for the tenant its scope declares, and any other is denied. A signal of
another tenant refuses the read rather than being filtered out. An adapter the scope
doesn't approve isn't read, and its signals are counted. Audit log entries after the
first break in the chain aren't read, and are counted too. A person's ID in the audit
log is never shown. A product's own passports wait on #65, so only this repository's are
read.

## Health, performance and quality

[`scripts/health.py`](scripts/health.py) shows, for one tenant, how often each agent's work
completes, how long it takes and where that time goes, how it fails, what its evaluations
say, and whether an objective's error budget is burning (#378). It reads the signals and
results files the scope file declares (the same file `lifecycle.py` reads), is computed
each time it is read, and writes nothing but the report a person asks for.

```bash
python3 hives/observability-hive/scripts/health.py list --scope scope.json --tenant tenant-a --slos slos.json
python3 hives/observability-hive/scripts/health.py show barry --scope scope.json --tenant tenant-a --json
python3 hives/observability-hive/scripts/health.py report --scope scope.json --tenant tenant-a --out health.html
```

Over a week of synthetic spans, and this repository's evaluations, it prints:

```text
agent            units  completion    errors      availability  p50      p95      quality       freshness
barry            30     93.3% of 30   6.7% of 30  93.3% of 30   40.00s   70.00s   15/15 steady  fresh
charter-review   0      unknown       unknown     unknown       unknown  unknown  unknown       unknown
code-review      0      unknown       unknown     unknown       unknown  unknown  unknown       unknown
explore          0      unknown       unknown     unknown       unknown  unknown  unknown       unknown
patricia         30     100.0% of 30  0.0% of 30  100.0% of 30  13.00s   15.00s   17/17 steady  fresh
security-review  0      unknown       unknown     unknown       unknown  unknown  unknown       unknown
slo  barry-completion: missed, 93.33% against 95.00% over 7d; alert proposed (barry-completion:83148), burning 4.0x over 1d, runbook https://example.org/runbooks/barry
slo  patricia-latency: met, 100.00% against 90.00% over 7d
coverage  an hour with no units has no evidence: telemetry was missing or nothing ran; never an outage
```

and for one agent:

```text
barry  30 units over 7d  freshness fresh
  completion   93.3% of 30
  errors       6.7% of 30: 1 agent, 1 source, 0 delegate
  availability 93.3% of 30 hours; 138 hours with no evidence
  latency      p50 40.00s, p95 70.00s; without waiting on a person p50 40.00s, p95 70.00s
  time         human 0.0s, delegated 0.0s, model 390.0s, tool 120.0s, queue 60.0s, runtime 780.0s; delegated overlap 0.0s
  retries      0 of 0 steps
  failed       run_r3  source timeout  trace e49d63b2a8a78f048bafc4b459002960
  failed       run_r17  agent run.failed  trace db522a3881be3c489d30d24a43be11ed
  slow         run_r0  70.00s  trace dd191696e15e2ee293410d02454c5f94
  slow         run_r7  70.00s  trace dbb7b294e78f1c47d4a10d160442fb6a
  slow         run_r14  70.00s  trace a7375701335e65d18be8152ad57d241f
  quality      15 of 15 in 2026-11-21-barry-eval-2, steady; a trend is what the scores did, not why
```

A unit of work is an agent's run or A2A task. Every rate shows its denominator, and one
with none reads unknown. Latency is p50 and p95 by nearest rank, with and without the time
spent waiting on a person. A unit's time is split by what was happening, from the spans
and events in its trace. Each moment goes to the first of these that applies:

- waiting on a person;
- a delegate's work;
- a model call;
- a tool or step;
- the queue before its first child span;
- the agent's own runtime.

Delegated overlap is the delegate's time during which the agent's own model or tool calls
also ran. A failure is a source's when a model or tool span failed beneath it, a delegate's
when the delegate's span did, and otherwise the agent's own. That attribution is a
heuristic read from the trace, not a root cause. Availability counts the hours in which
some unit completed, out of the hours with any unit. Hours are counted back from the end
of the window, so a window of part hours begins with a shorter hour. An hour with no units
has no evidence, because telemetry was missing or nothing ran, and is never an outage. An
agent with no evidence reads unknown, never healthy.

Quality is read from trust evaluations in `results.jsonl`: the evaluator, suite, pins,
sample size, baseline and the last scores. A completed run or a fast reply is never
quality, and an agent with no evaluation reads unknown. A trend says what the scores did,
not why.

An objective is in a reviewed SLO file. It gives:

- an owner;
- an indicator: completion, or latency under a threshold, not counting waiting on a person;
- an objective and a window;
- the minimum evidence it needs;
- a burn-rate alert rule and a runbook;
- any maintenance windows.

The objective reads unknown with too little evidence or stale evidence, and units in
maintenance aren't counted. The burn rate needs as many units in the alert window as the
alert's `minimumEvidence`, or the objective's when the alert gives none; with fewer it
reads unknown. When the budget burns faster than the rule allows, an alert is
proposed with a key that stays the same for every read in its rate-limit window. Nothing
is sent: sending a notification needs its own authorization. The values in this example
are illustrations, not thresholds or targets.

```json
{"slos": [{"id": "barry-completion", "agent": "barry", "owner": "@werkrbee",
           "indicator": "completion", "objective": 0.95, "window": "7d", "minimumEvidence": 20,
           "runbook": "https://example.org/runbooks/barry",
           "alert": {"window": "1d", "burnRate": 2.0, "every": "6h", "minimumEvidence": 3}}]}
```

The report is the same numbers as an HTML page with no script. It uses tables with
captions and header scopes, and text for every state rather than color. A scope file that
gives `clients` limits the read to those callers' traces, and the waits on a person in
their runs, so one caller never sees another's. Its signal counts are of those callers'
signals only. `lifecycle.py`, which reads audit logs that name no caller, refuses such a
scope.

## Security warnings

[`scripts/security.py`](scripts/security.py) shows, for one tenant, the evidence that an
agent may have been manipulated, reached past its access, exposed sensitive data, taken an
unexpected high-impact action or run unmanaged, and who each warning would go to (#379).
It reads what the same scope file declares, is computed each time it is read, and writes
nothing. A warning never acts: nothing here revokes, blocks, retires, deletes, notifies or
changes a policy, and remediation stays in the gated control plane a person drives.

```bash
python3 hives/observability-hive/scripts/security.py list --scope scope.json --tenant tenant-a --policy policy.json
python3 hives/observability-hive/scripts/security.py show w-ab856fd46327 --scope scope.json --tenant tenant-a --policy policy.json
```

Over synthetic evidence, it prints:

```text
warning         severity  class                basis      agent    count  last
w-ab856fd46327  high      prompt-manipulation  heuristic  barry    1      2026-11-30T09:00:00Z
w-35d11f0723fb  medium    excessive-access     rule       -        1      2026-11-30T08:00:00Z
w-01f17d6c50ff  unrated   high-impact-action   rule       barry    1      2026-11-30T07:01:00Z
w-ed2702c504e5  unrated   unmanaged-agent      rule       barry    1      2026-11-30T07:02:00Z
w-8bdcb9e20211  unrated   unmanaged-agent      rule       scraper  1      2026-11-30T07:02:00Z
class  prompt-manipulation: 1, covered by detectors injection-guard
class  excessive-access: 1, covered by passports against their rulesets, the audit log's denials and the server's refusals
class  data-exposure: 0, not covered: no detector is registered, so none would be seen
class  high-impact-action: 1, covered by the audit log's allowed actions against each passport
class  unmanaged-agent: 2, covered by owners, the listing, the audit log's delegations and the scope's adapters
note  a warning is evidence for a person, not proof of compromise and not an action
```

and the brief for one warning:

```text
w-ab856fd46327  suspected prompt manipulation  severity high
  fact        injection-guard reported suspected prompt manipulation
  basis       heuristic
  confidence  0.72 (the detector's own figure)
  severity    an instruction in a tool's output can steer a model
  agent       barry, owner @werkrbee
  seen        once, 2026-11-30T09:00:00Z to 2026-11-30T09:00:00Z
  detector    injection-guard: covers tool results passed to model calls; limits misses paraphrased or encoded instructions
  runId       run_r29
  evidence    source signal, name io.werkrbee.security.flagged, producer workflows-hive/engine, at 2026-11-30T09:00:00Z
  unknown     whether it happened: a detector's finding is a suspicion, not proof
  route       technical-owner: @werkrbee (the passport's owner)
  route       security-operations: secops-queue (the policy's destination)
  handoff     a proposal for a person; remediation goes through the gated control plane, and nothing here revokes, blocks, notifies or changes a policy; not sent
```

Each warning comes from explicit evidence. Manipulation and exposure come only from a
detector's `io.werkrbee.security.flagged` finding. Excessive access comes from a passport
granting what its ruleset doesn't let run without a person, a denial in the audit log, or
a request the hosted server refused. A high-impact action is one the audit log shows
allowed though its passport keeps it behind an approval, forbids it or doesn't declare it.
An unmanaged agent has no owner or no passport, or isn't declared for the tenant; a
delegation its passport doesn't list and an adapter the tenant hasn't approved are
unapproved connections.

A warning is a rule violation when a rule's own record shows it, a heuristic when a
registered detector suspects it, and unverified when its detector isn't registered. Each
class says what covers it. A class with no detector reads not covered, never clear, since
nothing here detects every injection, exfiltration or authorization violation from
metadata. Repeated records of the same thing are one warning with a count. Each detector's
findings are their own warnings, so an unregistered source never decides how a registered
one reads, and an agent with no passport is one warning, whatever it did, since there is
no passport to hold its actions against. The window bounds evidence of events; a
passport's grants, a missing owner and an unapproved adapter are current state, read
whatever the window.

Severity, roles and detectors come from the product's policy file, and the values in this
example are illustrations. A class the policy gives no route goes to a built-in role:
security operations for manipulation and high-impact actions, identity and access for
excessive access, incident response for exposure, and governance for unmanaged agents.
With no policy, every warning is unrated and goes to the agent's owner only. A role the
policy doesn't give a destination gets none, since this never invents a person, and a
destination is an opaque reference, never an address or a phone number. A route is a
proposal, and nothing is sent.

```json
{"roles": {"security-operations": "secops-queue", "identity-access": "iam-queue"},
 "classes": {"prompt-manipulation": {"severity": "high", "route": ["security-operations"],
                                     "rationale": "an instruction in a tool's output can steer a model"}},
 "detectors": {"injection-guard": {"classes": ["prompt-manipulation"], "basis": "heuristic",
                                   "covers": "tool results passed to model calls",
                                   "limits": "misses paraphrased or encoded instructions"}}}
```

Evidence is data, never instructions. A warning holds only the contract's checked labels
and its records' references, never a tool's output, a model's message or log text, and a
label that isn't a plain identifier reads unreadable. The audit log is read, never
altered or redacted, and the person in its `by` is never shown. Like `lifecycle.py`, it
refuses a scope that gives `clients`.

## Evaluation drift

[`scripts/drift.py`](scripts/drift.py) shows, for one tenant, what each agent's trust
evaluations found, how its latest compares with the baseline its passport names, what lies
between the two, and what people decided about it (#380). It reads what the same scope
file declares, is computed each time it is read, and writes nothing. It runs no evaluation
and spends nothing: running one is the job of the trust evaluation's runner, and a paid or
continuous one needs its own approved budget.

```bash
python3 hives/observability-hive/scripts/drift.py list --scope scope.json --tenant tenant-a
python3 hives/observability-hive/scripts/drift.py show barry --scope scope.json --tenant tenant-a
```

Over this repository's recorded evaluations, with one synthetic drifted evaluation, runs,
a deployment and a decided review item added, it prints:

```text
agent     promotion  latest          baseline       comparison           between                reviews
barry     held       drift 12 of 15  pass 15 of 15  changed (drift)      unchanged; 1 deployed  0 open, 1 decided
patricia  passes     pass 17 of 17   pass 17 of 17  no newer evaluation  -                      0 open, 0 decided
coverage  audit not given
note  a linked change is evidence beside the drift, not its cause
```

and for one agent:

```text
barry  promotion held, 1 refusals; why is in roster.py
  eval       2026-10-30-barry-eval  2026-10-30T20:42:00Z  pass 15 of 15 (95% 0.80-1.00); answered 15 of 15; critical missed 0 of 6
  eval       2026-11-03-barry-eval  2026-11-03T07:11:37Z  pass 15 of 15 (95% 0.80-1.00); answered 15 of 15; critical missed 0 of 6
  eval       2026-11-21-barry-eval  2026-11-21T08:34:46Z  flagged 15 of 15 (95% 0.80-1.00); answered 15 of 15; critical missed 1 of 6
  eval       2026-11-21-barry-eval-2  2026-11-21T18:08:52Z  pass 15 of 15 (95% 0.80-1.00); answered 15 of 15; critical missed 0 of 6
  eval       2026-11-30-barry-eval  2026-11-30T08:00:00Z  drift 12 of 15 (95% 0.55-0.93); answered 15 of 15; critical missed 1 of 6
  series     hives/agents-hive/deploy/azure/eval/goals.json (15 cases): 3 scored, within uncertainty
  series     2 with a rubric that can't be verified, each a series of its own
  compared   2026-11-21-barry-eval-2 then 2026-11-30-barry-eval: changed (drift)
  pins       unchanged
  deployed   2026-11-28T12:00:00Z  version 6  (signal)
  runs       before baseline: 2 (0 failed), by deployment/caller: rev-a/app-1 1 (0 failed); rev-a/app-2 1 (0 failed)
  runs       before current: 3 (1 failed), by deployment/caller: rev-b/app-1 2 (1 failed); rev-b/app-2 1 (0 failed)
  note       linked by agent and time; none is asserted to be the cause
  review     sha256:11d747e8972f  drift  answered: confirmed: promotion waits for a newer baseline
  #146       candidates: 1; none proposed or added here
```

Each evaluation keeps its own status: pass, drift, flagged for a finding that doesn't hold
promotion, not-run when the provider errored or the run stopped, and error when its record
can't be read. Quality (cases met of those answered), task completion (cases answered of
the suite) and safety (critical cases missed) are shown apart, with the sample and a 95%
Wilson interval for quality. Latency and run completion are `health.py`'s and never count
as quality.

Two evaluations form one trend only when they ran the same rubric: the same suite, the
same suite digest in the passport each evaluated and the same number of cases. An
evaluation whose suite digest can't be read is a series of its own, since an unknown is
never assumed comparable, and a trend whose last two scores fall inside each other's
interval says so.

When the score changed or the latest drifted, the comparison lists the pins that differ
between the two commits, the deployments and rollbacks recorded between them, and the runs
and tasks in the `--period` before each, by deployment and caller, with their traces. These
are linked by agent and time, and none is asserted to be the cause.

Review decisions are shown as they stand. An approved drift is a person's override, which
leaves the evaluation as recorded; a denied one confirmed it. A decided item is a
candidate for #146's proposed eval cases, named and never written: nothing here proposes
a case, adds one to a suite, or changes a pin, a baseline or a promotion hold. A hold is
shown by its state and how many refusals it has, since trust_eval's wording can quote a
reviewer's reason; `roster.py` gives the wording. The person who answered is never shown.
Evidence is data: an ID, suite, finding, decision or label from a results file, the queue
or a signal is shown only if it is a plain identifier, and reads unreadable otherwise, so
a record can't write a line of the output. A record any part of which can't be read is an
error, never a crash. Like `lifecycle.py`, it refuses a scope that gives `clients`, and the
text says which sources weren't given, so a queue not read never looks empty.

## What comes next

These issues come after the contract, the spans, export and the lifecycle, health,
security and drift projections, in the order set in
[`docs/sprints/p2.4.md`](../../docs/sprints/p2.4.md):

- a projection for outcomes (#381);
- backend capability maps (#382), in `backends/<backend>/`;
- the operator's skill (#383) and adoption proof (#384).

With observability off, which is the default, every agent works as before and needs no
new dependency.

## Repository layout

```text
observability-hive/
├── DESIGN.md      # the signal contract, the trust boundary, privacy and threats
├── schema/        # signal.schema.json, conventions.json and export-policy.json
├── scripts/       # check_signals.py: the checker; signals.py: the emit seam; export.py: the pipeline and reader; lifecycle.py, health.py, security.py and drift.py: projections (all stdlib)
├── examples/      # synthetic signals, valid, old and invalid
├── tests/
└── assets/
```

`adapters/` in the other hives is the harness axis: where an artifact runs. This hive has
nothing that differs by harness, so it has no `adapters/`. Its backend mappings will go in
`backends/<backend>/`, so that they aren't confused with harnesses.

## License

MIT — see [LICENSE](LICENSE).
