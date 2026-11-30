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

## What comes next

These issues come after the contract, the spans, export and the lifecycle projection, in
the order set in
[`docs/sprints/p2.4.md`](../../docs/sprints/p2.4.md):

- projections for health, performance and quality, security warnings, drift and
  outcomes (#378 to #381);
- backend capability maps (#382), in `backends/<backend>/`;
- the operator's skill (#383) and adoption proof (#384).

With observability off, which is the default, every agent works as before and needs no
new dependency.

## Repository layout

```text
observability-hive/
├── DESIGN.md      # the signal contract, the trust boundary, privacy and threats
├── schema/        # signal.schema.json, conventions.json and export-policy.json
├── scripts/       # check_signals.py: the checker; signals.py: the emit seam; export.py: the pipeline and reader; lifecycle.py: ownership and lifecycle (all stdlib)
├── examples/      # synthetic signals, valid, old and invalid
├── tests/
└── assets/
```

`adapters/` in the other hives is the harness axis: where an artifact runs. This hive has
nothing that differs by harness, so it has no `adapters/`. Its backend mappings will go in
`backends/<backend>/`, so that they aren't confused with harnesses.

## License

MIT — see [LICENSE](LICENSE).
