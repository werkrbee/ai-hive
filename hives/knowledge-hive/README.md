<p align="center">
  <img src="assets/knowledge-hive-logo.svg" alt="knowledge-hive — operational state in plain files, one hive, every harness" width="620">
</p>

# knowledge-hive

> **Operational state, written down once.** What a product knows about itself between
> sessions — its current state, what it has done, and what it has spent — in plain files
> every harness can read.

*Part of the **[ai-hive](https://github.com/werkrbee/ai-hive)** family — werkrbee's House of Hives (skills · rules · tools · agents · and more).*

The **state** layer of the House of Hives. Apps built on the House each hand-rolled a
status file, a resume file and some memory, and those files overlapped, drifted and
needed secrets redacted by hand. knowledge-hive standardizes that pattern into three
parts: **persistent state** (a current snapshot plus durable memory entries),
**results** (what was done and checked) and a **usage ledger** (what the work cost). An
**audit log** (what every agent decided and did) sits beside them, hash-chained so it
can't be quietly edited.

[`DESIGN.md`](DESIGN.md) defines where each part lives in a product and the format of
each. [`templates/knowledge/`](templates/knowledge) is a starting point to copy,
[`examples/lineup/knowledge/`](examples/lineup/knowledge) is a worked example, and
`scripts/check_knowledge.py` checks a product's directory against the format.

## The parts

| Part | Where, in a product | What it holds |
|------|---------------------|---------------|
| Persistent state | `knowledge/STATE.md` | Summary, components, references, the one list of open work, how to resume |
| Persistent state | `knowledge/memory/<slug>.md` | One durable fact each: a decision, constraint, preference or reference |
| Results | `knowledge/results.jsonl` | Append-only records of what was done and checked, with evidence |
| Usage ledger | `knowledge/ledger.jsonl` | Append-only cost and token entries, tied to the runs, tasks and evaluations they paid for |
| Audit log | `knowledge/audit.jsonl` | Append-only, hash-chained entries for every decision an agent's run makes |

Nothing in `knowledge/` holds a secret: references say where a value lives, never the
value.

## Start a product's knowledge

```bash
git clone https://github.com/werkrbee/ai-hive.git
cp -R ai-hive/hives/knowledge-hive/templates/knowledge /path/to/your/product/

# Fill in STATE.md and replace memory/example-decision.md, then check it
python3 ai-hive/hives/knowledge-hive/scripts/check_knowledge.py /path/to/your/product/knowledge
```

Installing knowledge-hive means that copy, and nothing else: `scripts/install.py --dir
/path/to/your/product` copies the template to `knowledge/` only when the product has none,
and never merges into or overwrites an existing one, since its state and logs are the
product's own. `--dry-run` lists what it would write. A plugins-hive pack that names
`knowledge` calls it, and `werkrbee-core` does.

Then add a line to the product's `AGENTS.md`: read `knowledge/STATE.md` at the start of a
session, update it before ending one, and append to `results.jsonl` and `ledger.jsonl` as
work is done and checked.

The checker needs Python 3 and nothing else. It checks `STATE.md` (frontmatter, the five
sections in order, the two tables and the numbered lists), every memory entry,
`results.jsonl`, `ledger.jsonl` and `audit.jsonl`'s chain. It also scans every file for
API keys, tokens, private keys, email addresses and phone numbers, which must never be
written there. That scan is a heuristic: it catches the common shapes, not every secret.
The rules it holds you to beyond the format are listed in
[`DESIGN.md`](DESIGN.md#what-the-checker-holds-you-to). With no arguments it checks the
template and the examples, and CI runs it that way.

## The audit log

The workflows-hive engine writes an audit log for every run: each step decision, approval,
denial, escalation, cancel, expiry, budget refusal, rollback and model turn, and the
passport the run is under, with each answer from the review queue and how it came. Each
entry holds the hash of the one before it, so an entry that was edited, removed, inserted
or moved breaks the chain. Each run record keeps the seq and hash of its run's last entry,
and an approval anchor beside the log keeps those of the last package, team or quality
request, answer or revocation, which catches a log whose end was cut off. The log holds no call arguments, model output
or message text, which stay in the run record, and names a person only by an opaque ID.
The format is in [`DESIGN.md`](DESIGN.md#audit-log-auditjsonl).

```bash
python3 scripts/check_audit.py ~/.local/state/workflows-hive/audit.jsonl \
  --runs ~/.local/state/workflows-hive/runs
```

`check_audit.py` reports the first place the chain breaks, a log that ends before its
last package, team or quality entry and, given the run records, one that ends before a run's last entry. The Queen Bee's Charter forbids any agent to
delete, edit, truncate or rewrite an audit log, and its approval policy prohibits
`audit.edit` and `audit.delete`.

What a local log can't stop: an agent that can write the directory holding it can
rewrite the whole log, recompute every hash and change the run records to match. The
approval policy can't tell that write from any other, since its scopes match exact values
and a shell can write files without asking for `fs.write`. So the local log is evidence
of tampering by anyone who didn't rewrite it whole, not a lock. A hosted deployment, where
the agent has no file system or shell and each entry also goes to storage nobody can
rewrite, is the strong case.

## Cost per accepted outcome

Spend alone doesn't say whether an agent is worth it. `scripts/outcomes.py` joins the
ledger with the outcomes recorded in results files and the review queue, and reports, per
agent and capability over a period, what was spent, how much of the work was accepted and
what one accepted outcome cost. It reads its files and writes nothing.

```bash
python3 scripts/outcomes.py --ledger knowledge/ledger.jsonl --results knowledge/results.jsonl \
  --queue ~/.local/state/workflows-hive/queue --month 2026-11
```

Over a synthetic month of reviews, runs, a delegate and a weekly evaluation, it prints:

```text
agent     capability         work  units         accepted        spend    per accepted  awaiting
barry     orchestration      run   3 runs        1 of 2 runs     $0.7900  $0.7900       1, $0.5200
explore   code-discovery     run   1 run         1 of 1 run      $0.0700  $0.0700       -
patricia  governance-review  eval  1 evaluation  17 of 17 cases  $0.4386  $0.0258       -
patricia  governance-review  task  4 tasks       2 of 3 tasks    $0.0373  $0.0186       1, $0.0142
shared  barry: 1 piece of work other agents also spent on, counted for each
shared  explore: 1 piece of work other agents also spent on, counted for each
unattributed  patricia/governance-review: $0.0900 in 1 entry naming no work
total  eval: 1 evaluation, 17 of 17 cases accepted, $0.4386 on those with an outcome, $0.0258 per accepted case
total  run: 3 runs, 1 of 2 runs accepted, $0.8600 on those with an outcome, $0.8600 per accepted run; 1 awaiting an outcome, $0.5200
total  task: 4 tasks, 2 of 3 tasks accepted, $0.0373 on those with an outcome, $0.0186 per accepted task; 1 awaiting an outcome, $0.0142
total  unattributed: $0.0900
note  spend is the ledger's; an outcome is read only from the results and queue given
```

What counts as accepted depends on the work. An evaluation's outcomes are its cases, and
each case its last run met is accepted. A run is accepted when a result that passed names
it and no approval of it was denied or expired; while an approval of it is open, or has an
answer that can't be read, it awaits an outcome. So does every run that would be accepted
while a queue file can't be read, since that file may hold a denial; the report says how many
there are, and workflows-hive's `review_queue.py list --all` names them. A queue folder
that is missing or can't be listed stops the report, as a ledger that can't be read does. A
task with no run, such as a hosted review, is accepted when the caller records a result that
passed naming it, meaning the verdict stood; a failed one means a person overturned it. Work
no record has judged yet is awaiting an outcome, and its spend is shown apart. A ledger entry that names no work is
unattributed, and an entry with no price is counted as unpriced, never as free: with some
spend unpriced, the figure reads "at least". Work
several agents spent on, like `run_a1` above with its `explore` delegate, counts for each
agent, and the totals count it once. The rules and the fields that make the join are in
[`DESIGN.md`](DESIGN.md#accepted-outcomes-and-their-cost).

## Rolling knowledge back

Rollback never erases history, and each part goes back its own way. A result is never
edited: a correction is a new result whose `supersedes` names the one it corrects.
`STATE.md` and the memory files are rolled back with git, by a commit that restores them,
so the history keeps both. The ledger and the audit log are never rolled back: money spent
stays spent, and what happened stays recorded. A rollback of a run or an agent is itself
recorded in the audit log, with who did it and the digest of a record that keeps why.

## Worked example: lineup

[`examples/lineup/knowledge/`](examples/lineup/knowledge) is lineup's
[`STATUS.md`](https://github.com/werkrbee/lineup/blob/main/STATUS.md) and
[`PROJECT_STATE.md`](https://github.com/werkrbee/lineup/blob/main/PROJECT_STATE.md)
converted to this format, as of the 2026-08-19 snapshot. It is an example, not lineup's
live state. The two files' next steps become one Open work list. The live IDs become
references that say how to look each one up. The connector constraints, the
decisions behind the bullpen and the Inkbox switch, and a pointer to the ACS and WhatsApp
design become seven memory entries, and the tested email channel becomes a result. The member roster stays in Airtable. lineup
recorded no costs, so its ledger is empty; the first entries will come from metered work.

## Repository layout

```text
knowledge-hive/
├── adapters/                     # WHERE it's read — harness taxonomy & overrides
│   ├── claude-code/  grok-build/  codex/  gemini-cli/  goose/  opencode/
│   ├── devin-desktop/  kiro/  cline/
│   ├── databricks-genie-code/  snowflake-cortex-code/   # data workspaces
│   └── github-copilot/
├── templates/
│   └── knowledge/                # copy into a product: STATE.md, memory/, results, ledger, audit
├── examples/
│   └── lineup/knowledge/         # lineup's state files, converted
├── scripts/
│   ├── install.py                # start a product's knowledge/ from the template, never overwriting
│   ├── check_knowledge.py        # check a knowledge/ directory against the format
│   ├── check_audit.py            # check an audit log's chain and end; the engine's writer
│   └── outcomes.py               # cost per accepted outcome, from a ledger, results and the queue
├── tests/                        # the audit log's rules, the verifier, the outcome report and the draft AI spend contracts
├── DESIGN.md                     # the format of each part
├── LICENSE
└── README.md
```

A product's instruction file (`AGENTS.md` or its harness equivalent) points agents at
`knowledge/STATE.md`, so most harnesses need nothing more. The `adapters/` tree holds
per-harness wiring if one ever needs it, such as mirroring memory entries into a
harness's own memory, the same taxonomy every other hive uses.

## Relationship to the other hives

- **workflows-hive** writes a run record per run, and appends every decision to the
  audit log. Its per-step cost is designed to become ledger entries, and a finished run
  can be recorded as a result; the engine doesn't write either yet.
- **agents-hive** execution contracts set per-call budgets. The ledger is where spending
  against them is summed; the hosted Patricia server checks its monthly ceiling against
  its own ledger.
- **rules-hive** keeps the Charter. Its rules to checkpoint long work and to verify before
  calling something done need somewhere to write things down, and this hive is that place.
  Its rule to keep the record whole is what the audit log holds agents to.
- **agents-hive** passports name each agent. The audit log names the passport, version
  and digest each run was under.

## License

MIT — see [LICENSE](LICENSE).
