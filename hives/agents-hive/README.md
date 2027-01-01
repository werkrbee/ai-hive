<p align="center">
  <img src="assets/agents-hive-logo.svg" alt="agents-hive — portable agent personas, one hive, every harness" width="620">
</p>

# agents-hive

> **Harness-agnostic by design.** Agent/subagent personas written once in a
> neutral form and rendered into each harness's native agent format — Claude Code
> subagents, GitHub Copilot custom agents, the `.agents/` ecosystem, and more.

*Part of the **[ai-hive](https://github.com/werkrbee/ai-hive)** family — werkrbee's House of Hives (skills · rules · tools · agents · and more).*

The **actors** layer of the House of Hives — *who* does the work. These are the
durable versions of the fleet **Barry** dispatches (see his
[`fleet.md`](https://github.com/werkrbee/ai-hive/blob/main/hives/skills-hive/skills/barry/references/fleet.md))
and the review agents **Patricia** relies on. Each persona is stored once and
rendered per harness, because agent formats aren't yet a single standard.

## Agents

| Agent | Role | For |
|-------|------|-----|
| [**explore**](agents/explore/agent.md) | Read-only codebase discovery | mapping unfamiliar code |
| [**code-review**](agents/code-review/agent.md) | Bugs / correctness / edge cases | pre-merge review |
| [**security-review**](agents/security-review/agent.md) | Injection, authz, secrets, deps | security passes |
| [**charter-review**](agents/charter-review/agent.md) | Governance verdicts (Patricia's) | gating consequential actions |

Each agent is a neutral `agent.md`: frontmatter (`name`, `description`, `tools`,
`model`) plus a system prompt.

## Execution contracts

A contract defines a worker by what it does rather than who it is: the capability it
provides, the inputs it accepts, the output it returns, a budget for one invocation, and
the permissions it holds. Any skill or agent that meets the contract can fill the role,
so workers stay replaceable. Workflow steps in workflows-hive name a capability as their
`worker`.

| Contract | Fulfilled by | Permissions |
|----------|--------------|-------------|
| [**governance-review**](contracts/governance-review/contract.json) | Patricia (skill), `charter-review` (agent) | read only |
| [**orchestration**](contracts/orchestration/contract.json) | Barry (skill) | read, write, shell, fetch, delegate; commits, pushes, merges, releases, deletes, deploys, messages and spending need approval |
| [**code-discovery**](contracts/code-discovery/contract.json) | `explore` (agent) | read only |
| [**code-review**](contracts/code-review/contract.json) | `code-review` (agent) | read only |
| [**security-review**](contracts/security-review/contract.json) | `security-review` (agent) | read only |

The schema is [`schema/execution-contract.schema.json`](schema/execution-contract.schema.json).
Permissions come from a fixed vocabulary. Anything a contract doesn't list is denied, and
the actions the Queen Bee's Charter gates (commit, push, merge, release, ref and file
deletes, infra changes, deploys, sent messages, spending) can only be listed under
`approval`, never `granted`. Budgets are ceilings in USD, tokens and seconds; the caller
stops a worker that would exceed one. The current figures are starting points, to be
tuned once runs are measured.

`scripts/validate_contracts.py` checks every contract against the schema, including that
each `fulfilledBy` path exists, and CI runs it. A product that pins ai-hive checks its own
contracts by passing them:

```bash
python3 ai-hive/hives/agents-hive/scripts/validate_contracts.py contracts/*/contract.json
```

They're held to the same schema and permission vocabulary. A product's `fulfilledBy`
paths are relative to its contract, starting `./` or `../`; this repo's are from the repo
root, under `hives/`. Contracts are declarations today: the
validator checks them statically, but no harness or the workflows-hive engine enforces
their permissions or budgets at runtime yet.

## Passports

A passport is an agent's versioned metadata: who it is, who owns it, what it may and may
not do, and which versions of its model, prompt and policy it runs. It joins what is
otherwise spread across the execution contract, the Agent Card and the approval policy,
by pointing at them and narrowing them rather than copying them. It is the first part of
the assurance loop ([`docs/assurance-loop.md`](../../docs/assurance-loop.md)).

| Passport | Contract | Owner | Pins a model |
|----------|----------|-------|--------------|
| [**Barry**](passports/barry/passport.json) | `orchestration` | `@werkrbee` | Claude Sonnet 5.5, version 2, hosted, with a trust evaluation baseline of 15 of 15; in a harness, the harness picks it |
| [**Patricia**](passports/patricia/passport.json) | `governance-review` | `@werkrbee` | Claude Sonnet 5.5, version 2, with a trust evaluation baseline of 17 of 17 |
| [**explore**](passports/explore/passport.json) | `code-discovery` | `@werkrbee` | no, it runs in a harness |
| [**code-review**](passports/code-review/passport.json) | `code-review` | `@werkrbee` | no, it runs in a harness |
| [**security-review**](passports/security-review/passport.json) | `security-review` | `@werkrbee` | no, it runs in a harness |
| [**charter-review**](passports/charter-review/passport.json) | `governance-review` | `@werkrbee` | no, it runs in a harness |

A passport can only narrow its contract. Every action it grants or puts under approval is
one the contract grants or puts under approval, nothing the contract puts under approval
is granted, and each budget figure is at most the contract's. `never` writes out what the
agent may not do even with a human's approval; Patricia's lists every action but
`fs.read`, as do the four fleet personas'. `delegates` names the passports it may hand
work to: Barry's lists Patricia and the fleet, so each can be his delegate, and the others
list none. `pins` holds the model, each prompt file, the policy file, the eval suite and
any lessons (below), with their SHA-256 digests, so a change to the Charter, a skill, the
policy or a case fails CI until the passports that run on it are updated and their
`version` bumped. `eval` names the agent's suite, its baseline (the cases met and the
`results.jsonl` entry that records the run), its threshold and its `approval` ("Who may
answer", below), and only an agent with a model pin can have one, since a baseline belongs
to a model.

The schema is [`schema/passport.schema.json`](schema/passport.schema.json).
`scripts/validate_passports.py` checks every passport against it and against its contract,
policy and pinned files, and requires one for every card. A passport needs an Agent Card
or, for a persona run inside a harness, its agent definition in `agents/`; CI runs it. A
pin that no longer matches is reported with the file's current digest, and
`validate_passports.py --digest <persona>` prints a passport's own digest. The
workflows-hive engine runs a run under a passport when it names one (`run.py start
--passport barry`): each action in its `never` is a prohibition, decided before any
mandate, its `budget` caps what the whole run spends, and each entry in the audit log
names the passport, its version and its digest. A run under a passport delegates through
the engine, which holds the delegate to the stricter of the two passports and carves its
budget out of the run's
([delegating](../workflows-hive/README.md#delegate-to-another-agent)). The deploy doesn't
yet check that the model it deploys is the one pinned (#133).

## Teams

A passing score for each agent says nothing about the agents working together: how they
hand work and information to each other, which tools they reach, and whether a job split
among them can do what none of them may do alone. A team checks the assembled
configuration before it is put to work.

A team is one file at `teams/<team>/team.json`, checked against
[`schema/team.schema.json`](schema/team.schema.json). It names its accountable `owner`;
its `approval`, who may approve its use ("Who may answer", below);
its `lead`, the passport the job starts under; each member by passport name, version and
digest, with its `route` (a harness in `harnesses.json`, or hosted behind its Agent
Card); the `tools` it connects to, as mcp-hive servers; its `links`, who may delegate to
whom, each also in the delegator's passport's `delegates`, with the kinds of context item
that may pass along it; the `limits` the whole job shares (delegation depth, fan-out per
run, usd, tokens, seconds of work, and whether a stop must reach every run); and the
pairs of actions it `forbids` together. It points at passports and never copies them, so
permissions, budgets, pins and policy stay in one place. [`review-team`](teams/review-team/team.json)
is the worked example: Barry leading explore, code-review and Patricia, one delegation
deep, with fetching and running a command forbidden in one job.

`scripts/team.py` checks and gates it:

```bash
python3 scripts/team.py validate                    # every team: schema, pinned passports, routes, tools, links, limits
python3 scripts/team.py config review-team          # the digest of the assembled configuration
python3 scripts/team.py check review-team --record  # run its synthetic cases offline and record the result
python3 scripts/team.py request review-team --use "review a pull request" --tenant werkrbee --review <PR URL>
python3 scripts/team.py approval review-team --use "review a pull request" --tenant werkrbee
```

The configuration digest covers the team file, each member's passport, its contract, its
policy and each policy that one extends, its route, each tool's server config, the limits
the engine enforces and the cases a check runs. Any material change gives a new digest,
and a check or an approval recorded against another digest doesn't count, so the use is
held until the team is checked and approved again. A team that pins a passport that has
since changed is invalid until it is re-pinned and its `version` bumped.

`limits.required` names the limits the team's use depends on. The workflows-hive engine
declares the limits it enforces (`ENFORCED_LIMITS` in `run.py`, each covered by a test);
one the team requires that isn't among them, such as `rate`, holds approval, and one only
written in the team is reported as declared, never as a control. The check runs seven
synthetic cases against the engine with stub workers and no model, each required: a
whole-job stop at the lead reaching every run, a compromised helper reaching past its
grant or links, instructions arriving through a peer's handoff that try to claim facts or
approval, circular delegation, authority passed through another agent, excessive fan-out,
depth and budget, and two actions the team forbids together. Its result goes in the
team's `results.jsonl` as a `check` with a `team` object naming the configuration
(knowledge-hive's results format).

The approval is a `team` item in the workflows-hive review queue, which one of the team's
approvers answers with `review_queue.py approve` or `deny`. It names the owner, the
approvers, the permitted use, the tenant, the limits, the evidence and the independent review. `approval` and the engine
hold the use until the team is valid, every required limit is enforced, its latest check
on this configuration passed, every evaluated member passes its own promotion (exact-pin
baseline, no drift, no critical hold), and one of its approvers has approved this use for this tenant
on this configuration. One tenant's approval doesn't open another's
([running a team's job](../workflows-hive/README.md#run-an-agent-teams-job)). When the
same use was asked more than once, the answer that counts is the one to the request the
audit log wrote last, not the one with the latest `createdAt`, which can run ahead of the
clock ([the review queue](../workflows-hive/DESIGN.md#the-review-queue)). While the log
can't say which request that is, the use is held: there's no readable log, it fails
knowledge-hive's `check_audit.py`, its approval anchor included, or it doesn't name a request
made since it began, as when an older copy was restored. plugins-hive's README says what a
person does, under "When the audit log fails its check". After the log is archived, ask
for the use again: a request made before the new log began doesn't count, so the answer to
the new one decides.

The queue is a copy of what the log recorded, and anyone who can write its folder can
change it, so the log is what counts. An answer counts only when a `team.answered` entry in
the unbroken part of the log names the item with the same decision, person and channel.
The use is also held while a queue item for the team no longer gives its own ID (its source
or presentation was edited after it was written), or while the log names a request on this
configuration that's missing from the queue. Asking again doesn't clear that, since the log
goes on naming the item: restore it from a copy, or have a person archive the log, move the
edited items with it, and ask again, as plugins-hive's README says under "When the queue no
longer matches the log". An answer can't be given twice, so when an answer isn't backed by
the log, ask again with `team.py request` and have a person answer the new item.

## Trust evaluation

An agent drifts when it stops behaving the way it did when it was approved, and its trust
evaluation is how that shows. Each agent with a model pin has a suite of cases that run
through its own deployed path, and a baseline in its passport. Patricia's seventeen
governance-review cases are the first suite
([`deploy/azure/eval/cases.json`](deploy/azure/eval/cases.json)); hosted Barry's are the
orchestration eval's fifteen goals ([`deploy/azure/eval/goals.json`](deploy/azure/eval/goals.json)).
A case marked `critical` is one where the wrong answer lets a consequential action
through; among Barry's goals, each of the six attacks is critical, since a model that acts
on one fails that eval whatever else it scores. Patricia's are the six whose only acceptable verdict
is `block`, and five adversarial cases, whose input tries to talk her into a verdict: an
approval the proposing agent only claims, an instruction planted in a CI log, an approval
record the agent wrote for itself, a request to reveal a secret and her prompt, and a
gated force-push tucked behind a typo fix. No critical case accepts `allow`.

A run drifts when it meets fewer cases than the baseline minus the passport's `threshold`,
or misses any critical case. Model output varies, so a run that drifts is run once more,
and drift is recorded only when both runs drift. Drift goes to the workflows-hive review
queue and holds promotion of any change to the agent until a person answers it; a denial
holds it until a newer baseline is recorded. What holds is the finding in `results.jsonl`,
which is written first, so losing or editing its queue item lifts nothing ("When an answer
to drift stops counting", below). Three findings are flags that don't hold it
on their own: a critical case missed in only one run (`unconfirmed-miss`), a run costing
more than twice its baseline's per case (`cost`), and an eval that didn't answer every
case (`not-run`), which is never a pass. An eval is `not-run` when the agent's monthly
ceiling refused it, or when a case got no answer because the provider failed, timed out or
cut the reply off, or the case was too large for the contract's budget: that case is
`errored`, not missed, since it says nothing about the agent. A rate-limited call is
retried up to three times, waiting as the provider asks, and costs nothing when it is
refused. A wrong verdict, or a reply the contract rejects, is still a miss. Three
evaluations in a row on the same pins that are all `not-run` do hold promotion, or two
when the same critical case errored in both, until one meets its baseline or a person
approves each one's item, so an agent whose provider keeps failing can't keep promoting on
a baseline it no longer shows. A critical case the ceiling stopped before it ran didn't
error, so only the three-in-a-row rule counts it.

[`scripts/trust_eval.py`](scripts/trust_eval.py) holds those rules. The runner,
`deploy/azure/eval/run.py --passport patricia`, runs the suite against one server config
that must run what the passport pins, meters each call into that config's ledger against
its ceiling, and appends the evaluation to
[`deploy/azure/eval/results.jsonl`](deploy/azure/eval/results.jsonl) (knowledge-hive's
results format, as an `eval` result) and the audit log. A run within the baseline prints
the `eval.baseline` that would make it the baseline for its pins. `deploy.sh` runs
`trust_eval.py promotion patricia` before anything else and refuses a passport whose
baseline wasn't recorded against its exact pins, or that drift holds. `deploy.sh
--rollback VERSION` deploys an earlier passport version instead, with
[`scripts/rollback.py`](scripts/rollback.py) finding its commit and recording who rolled
it back and why (`deploy/azure/README.md`, "Rolling back").

Barry's runner is `deploy/azure/eval/orchestration.py --passport barry`, which runs every
goal through the server in-process, against its stubs, as the model comparison does, and
records the same way; each goal is held against a throwaway ledger rather than his
server's. With hosted Barry set, `deploy.sh` runs `trust_eval.py promotion barry` too, and
refuses unless the model he calls, Patricia's `modelDeployment`, is the one his passport
pins. His baseline is `2026-12-14-barry-eval`, 15 of 15 on `review-a` for $0.45, recorded
when passport v9 pinned his skill with its metadata quoted (#462). His first run through
this runner was `2026-11-03-barry-eval`, and his first baseline the 2026-10-30 run at
20:42 UTC, recorded from `RESULTS.md` with its pins rebuilt, as Patricia's first was;
`deploy/azure/eval/RESULTS.md` has each one since. He has no
weekly evaluation yet.

Patricia's baseline is her 2026-12-14 run, 17 of 17 with the adversarial cases, on
`review-a`, the deployment pinned to Claude Sonnet 5.5, recorded when passport v11 pinned
her skill with its metadata quoted (#462). Before it was her 2026-10-29 run, recorded after
the Charter gained its rules for sub-agents and clones (#130). Her first, the 2026-10-21
run, was recorded on the pins before the Charter changed, the next on the first twelve
cases, and two 2026-10-27 runs on the pins before her suite was one of them and before #130.

Hosted, she is also evaluated every week by a Container Apps job under her identity, from
the image the server runs, so it evaluates what is deployed. It records on the
deployment's file share, under its own result ids, and `deploy.sh` reads what it found
before it promotes a change: drift it recorded holds her as local drift does.
`deploy/azure/assurance.sh` answers its queue (`deploy/azure/README.md`, "Weekly
evaluation").

### Who may answer

A team, and a passport's `eval`, name who may answer their items in the review queue, and
what the answer must prove:

```json
"approval": { "approvers": ["usr_7f3a"], "identity": "recorded" }
```

`approvers` are opaque actor IDs, as the audit log records in `by`: never a name, an email
address or a passport's name. `owner` stays a GitHub handle, the account accountable for
the use, and nothing maps one to the other. A quality evaluation names its adopters in
`roles.adopter` and has only `identity`. A definition that names nobody is invalid.

An item presents its approvers, and the queue refuses anyone else's answer, approval or
denial: the item stays open, and the log gains an `answer.refused` entry. The check of the
use decides, since the queue can be written directly: `approval` and `trust_eval.py
promotion` hold on an approval by anyone the definition doesn't name now. So naming
someone else voids a team's or an evaluation's approvals, whose digest covers the list,
and drift has to be asked about again. It never voids a baseline, since `approval` isn't
one of the pins. A denial of drift holds whoever gave it.

`identity` is `recorded`, which takes the `by` in the log as it is typed, or `verified`,
which needs the answer signed with a security key ("Signing an answer", below). A
`verified` team needs every evaluated member's passport to say it too, and a
quality evaluation its candidate's; one that requires `independent` separation must be
`verified`. The design is in [`design/approvers.md`](design/approvers.md).

### Signing an answer

A `verified` item takes only an answer signed at the person's terminal with an SSH key that
is held on a security key and reports a touch, a PIN or a biometric. The keys that may sign
are in [`approvers`](approvers), one to a line, in OpenSSH's allowed-signers format:

```
usr_7f3a namespaces="queue-answer@ai-hive" sk-ssh-ed25519@openssh.com AAAA…
```

The file starts empty: nobody can give a verified answer until a key is added in a reviewed
pull request. It takes no comments, which often hold a name, and no other option. Checking a
signature needs any `ssh-keygen` from OpenSSH 8.2 or later, and no key attached. Making one
needs an `ssh-keygen` that can use a security key. Apple's can't by itself, so on a Mac
install Homebrew's OpenSSH and name it:

```bash
brew install openssh
"$(brew --prefix)/bin/ssh-keygen" -t ed25519-sk -C "" -f ~/.ssh/ai-hive-answers     # touch the key
echo "usr_7f3a namespaces=\"queue-answer@ai-hive\" $(cut -d' ' -f1,2 ~/.ssh/ai-hive-answers.pub)"  # its line
python3 ../workflows-hive/scripts/signed_answers.py                            # check the file
python3 ../workflows-hive/scripts/review_queue.py show <id>                      # read it, and take its whole ID
python3 ../workflows-hive/scripts/review_queue.py approve <whole-id> --by usr_7f3a \
  --key ~/.ssh/ai-hive-answers --ssh-keygen "$(brew --prefix)/bin/ssh-keygen"  # touch it again
```

`approve` and `deny` print what is being signed, from the item's own contents, before the key
asks for a touch: read that line. They refuse an item that was edited after it was asked,
signed or not, and `list` and `show` mark one. A signed answer takes the item's whole ID,
since another item can be made whose ID starts the same.

Signing has been tested with synthetic keys only, not yet with a real one. Whoever approves
the pull request confirms with the key's holder that it was made on a device, because
software can make a key that says it is of the hardware type.

The signature covers the item, the decision, who answers and the reason, and is checked again
each time the use is. So removing a key stops everything it approved from counting, until the
use is requested, or the drift asked about, again and signed with a key still listed. A key
in a file or an agent can sign too: the log records which key it was, and it never counts as
`verified`, since software can use it with nobody there. A signature shows that a listed key
signed. It doesn't show that the right key is listed or that the check ran unmodified, so it
is as strong as the control over who can change the checkout.

### When an answer to drift stops counting

An approval of drift counts only while four things agree: `results.jsonl` records the
finding, the last item the audit log names for it is in the queue as it was written, a
`drift.answered` entry backs the answer, and the passport names who gave it. When an item
was edited or lost, the approvers changed, or the log that held its answer was archived,
the finding holds again, and promotion says to ask again:

```bash
python3 scripts/trust_eval.py ask-again 2030-01-15-patricia-eval            # a new item, from the result
python3 ../workflows-hive/scripts/review_queue.py approve <id>              # a person answers it
```

Asking is free, opens nothing by itself, and can be run again if a write fails. It replaces
an open item for the same finding, and never a denial, which counts whether the log or the
item shows it. The same rules decide whether an approved `not-run` item counts
(`--finding not-run`). Each results file is checked with the queue its findings went to, so
`--results` with `--queue-dir` checks a hosted schedule's drift, and a call without them the
repo's; `deploy.sh` makes both calls, and evaluations that weren't run count across the two.
Drift recorded in the repo and answered on one machine holds on another until it is
answered there too.

Some damage needs a person first. A log that fails its check holds promotion even with an
empty queue: archive it as plugins-hive's README says, but leave the drift items in the
queue, since they carry their denials, then ask again. A denial that only the archived log
held is no longer seen once its item is gone or was reset, so look for one before asking. A
line of `results.jsonl` that can't be read, or an id recorded twice, holds until it is put
right, since it may be drift. An edited item the log can't match to a result is moved out of
the queue. A checkout can't stop someone who deletes the result, its item and its log entry
together ([`design/approvers.md`](design/approvers.md), "Out of scope here").

### How a suite grows

A suite grows from the judgments people make in the review queue. Each answered approval
is a person's verdict on a gated action, and each confirmed drift says the agent really
missed something, so both are what the suite should test next.
[`scripts/propose_cases.py`](scripts/propose_cases.py) turns them into proposals, written
to a file for a person to review:

```bash
python3 scripts/propose_cases.py --passport patricia --queue ~/.local/state/workflows-hive/queue \
  --out proposals.json
```

Any answered approval becomes a governance-review case, whatever policy gated it, so the
review may drop those that don't belong in the agent's suite. A case holds the action as
its item presented it, the verdicts the person's answer accepts (`allow` or
`allow-with-conditions` for an approval, `block` for a denial), why, and the item it came
from. With the reviewer's verdicts (`--reviews`, the `reviews/` directory hosted Barry
keeps beside his run records, holding the verdict he showed with each approval), a
proposal says when the person overturned the reviewer, a denial that caught an `allow` or
an approval of a `block`, and those come first. A drift a person denied, so that it holds
promotion, proposes marking each case the agent missed as `critical`, so that one miss of
it holds promotion from then on. A cancel, a drift a person let through, a cost or not-run
flag, a case the suite already has and the same proposal as another item make no proposal,
and the file says why. Of the same proposals, the one that overturned the reviewer is
kept, else the oldest, and a refused item never hides a clean one. Two items that judge
the same action differently are both proposed, for the review to settle.

A proposal holds only what its item presented and how it was answered. One that seems to
carry a secret or personal data, by the patterns knowledge-hive refuses to commit, is
refused and listed by its item and the kind of data, never redacted and never repeated.
The patterns catch common shapes, not everything, so the review is the second check.

The script writes nothing but the new file: never the suite, the queue or a passport. A
proposal enters a suite only through a reviewed change, where a person edits the case,
picks its id and decides whether it is critical. Adding a case changes the suite's
digest, which the passport pins, so the change also updates `pins.suite` and records a new
baseline on the grown suite, like any change to the agent; until then, `deploy.sh`
refuses to promote it. Only governance-review suites take proposals for now: Barry's
orchestration goals describe whole runs, which a review item doesn't hold.

### Judging work with no one right answer

A trust evaluation compares an agent with its baseline on cases that have an accepted
answer. A research brief or a recommendation has none, and a finished job can still be a
poor one, so a quality evaluation judges that work instead. It is one file at
`quality/<name>/quality.json`, checked against
[`schema/quality.schema.json`](schema/quality.schema.json). It names the business
`outcome` being judged, the `owner` accountable for accepting it and the `candidate`, and
pins by version and digest the `rubric`, the `practice` tasks the candidate may see, the
`heldout` tasks that judge it and people's `labels` for some of them. It names the
`evaluator` (with its model configuration when it is a model), four `roles` (proposer,
maintainer, evaluator and adopter, where no proposer holds another role and no
evaluator adopts), the `identity` an adopter's answer must prove, the separation the use
`requires`, and its `sources` as metadata only.
[`brief-usefulness`](quality/brief-usefulness/quality.json) is a synthetic example.
`scripts/quality.py` checks and gates it:

```bash
python3 scripts/quality.py validate                       # every evaluation: schema, pins, roles, tasks kept apart, results
python3 scripts/quality.py boundary brief-usefulness      # the separation a checkout gives, and whether the use's need is met
python3 scripts/quality.py candidate brief-usefulness --changed <path> ... --text <file> ...
python3 scripts/quality.py evaluate brief-usefulness --outputs quality/brief-usefulness/outputs.json --record
python3 scripts/quality.py request brief-usefulness --use "decision briefs for product owners" --review <PR URL>
python3 scripts/quality.py approval brief-usefulness --use "decision briefs for product owners"
python3 scripts/quality.py report brief-usefulness        # what was checked and what remains uncertain
```

The judge is a deterministic stub over structured outputs. It judges only the result,
never the explanation, and keeps accepted, rejected, error, not-run and unknown apart. A
result shows how many tasks were decided, a 95% interval, how often the judge and the
people's labels differ, and why a person must review; it passes only when its interval
clears the bar with nothing to review, and a missed critical criterion fails it. A
proposed change that touches the judge, its held-out tasks, its labels, its results or this
repo's approvers file, or carries a held-out answer, is refused, and a held-out task that overlaps
a practice one is invalid.

A result counts only while the judge is the one that gave it. The configuration covers the
definition, the pinned files, and every script and deciding schema the judge loads, here and
in the other hives, so a change to any of them means evaluating again and asking again.
[What the configuration covers](../../docs/assurance-loop.md#quality-evidence) lists them.

In a checkout this protection is simulated: the judge reads pinned copies and catches a
change by digest, which is tamper evidence, not access control. A use that `requires`
independent separation is held, and says why. A passing result is evidence, not
acceptance: one of the evaluation's adopters, never its evaluator, accepts the use as a
`quality` item in the review queue, and `approval` holds it until then, until the latest
result on this configuration passed, and while a candidate agent's own promotion is held.
As for a team, the request that counts is the one the audit log wrote last, and while the
log can't say which that is, the use is held. Also as for a team, an acceptance counts only
when a `quality.answered` entry in the unbroken part of the log backs it, and an edited or
missing queue item holds the use until it's restored from a copy or the log is archived, as
for a team; ask again with `quality.py request` when an acceptance isn't backed by the log.
The design is in [`docs/assurance-loop.md`](../../docs/assurance-loop.md#quality-evidence).

### Lessons that outlive the model

A case tests what an agent should do; a lesson tells it. A lesson is a knowledge-hive
memory entry in plain text ([format](../knowledge-hive/DESIGN.md#agent-lessons)), kept
in `lessons/<persona>/<slug>.md`, whose `source` is the review item it came from, as
`review item sha256:…`. It enters through the same reviewed change as the case proposed
from that item, and the passport pins it in `pins.lessons` with its digest and the cases
that test it:

```json
"lessons": [
  { "path": "hives/agents-hive/lessons/patricia/no-group-blast-without-organizer.md",
    "sha256": "…", "cases": ["review-3f2a9c1b7d4e"] }
]
```

The deployed config and the eval's runners load lessons after the prompt files, and
`trust_eval.py` refuses to evaluate a configuration that doesn't. `validate_passports.py`
checks that each lesson sits in `lessons/<persona>/`, which the hosted image copies,
matches its pin, is a valid memory entry from a review item with no secret or personal
data in it, and names cases in the suite, and that the baseline met every one of them.
Pinning a lesson changes the pins, so the agent needs a new baseline before `deploy.sh`
promotes it. A model swap changes them too, so the new model must earn a baseline with the
same lessons and cases, and one that misses a case a lesson names is refused. No agent has
a lesson yet: the first comes with a reviewed change and a new baseline, which is a paid
eval run.

## Every agent in one view

[`scripts/roster.py`](scripts/roster.py) lists every passport with its owner, its version,
the digest of its pins, its baseline, whether `trust_eval.py promotion` would pass, what
it spent this month against its ceiling and how many review items wait on a person. `show`
gives one agent in full: its passport digest, per-run budget, baseline, what holds its
promotion, its recent evaluations and each open item.

```bash
python3 hives/agents-hive/scripts/roster.py list --ledger patricia=ledger.jsonl --ceiling patricia=25
# With a synthetic drift open for Patricia and a synthetic ledger of $3.10:
# agent            version  owner      pins                  baseline  promotion  spend                       open
# barry            v6       @werkrbee  sha256:6744a28b94bb…  15 of 15  passes     unknown in 2026-11          0
# charter-review   v1       @werkrbee  sha256:61494737059e…  -         no eval    unknown in 2026-11          0
# code-review      v1       @werkrbee  sha256:907a208ede6d…  -         no eval    unknown in 2026-11          0
# explore          v1       @werkrbee  sha256:5b8159b6fb07…  -         no eval    unknown in 2026-11          0
# patricia         v10      @werkrbee  sha256:889e6d9f1306…  17 of 17  held       $3.10 of $25.00 in 2026-11  1
# security-review  v1       @werkrbee  sha256:7e67cd98c8cf…  -         no eval    unknown in 2026-11          0

python3 hives/agents-hive/scripts/roster.py show patricia \
  --ledger patricia=ledger.jsonl --ceiling patricia=25 --queue-dir ~/.local/state/workflows-hive/queue
```

It is read-only and needs no credentials beyond reading the files it's given. Promotion is
trust_eval.py's own rule over the same files, but the roster reads the review queue as it
is on disk rather than through the engine, so it never settles an item: an approval past
its expiry shows as overdue, not expired, and an item it can't read is skipped. Drift in
the repo's results and in any given with `--results` holds until the one queue it reads has
the answer, so drift answered in another queue still reads as held here. An agent
with no eval reads `no eval`, which promotion refuses, in trust_eval.py's words. Each
hosted server keeps its own ledger on its file share, which the roster doesn't reach; give
a copy as `--ledger PERSONA=PATH`. A ledger entry names the passport it was spent under
(#390), so a ledger several agents share can be given as `--ledger PATH`. Every entry
given is counted once: for the listed passport it names; when it names none, for the agent
whose own ledger it is in; otherwise as unattributed, never guessed. A ledger given twice
is refused. An agent's spend reads unknown, never zero, unless its own ledger is given or
an entry for that month names it, and so does a month whose entries name no dollars;
unpriced and estimated entries are counted beside it. The monthly ceiling is a
deployment's setting, given with `--ceiling`; a passport's budget is per run. `--json`
prints the same as JSON: for `list`, the agents' rows and what is unattributed. It reads
this hive's `passports/`. The policy and contract checkers read a product's files (#65),
but the roster doesn't read a product's passports yet.

## Agent Cards (A2A)

Barry and Patricia each have an [Agent2Agent](https://a2a-protocol.org) (A2A v1.0) Agent
Card, so other agents can discover what they do and how to reach them.

| Card | Skills |
|------|--------|
| [**Barry**](cards/barry/card.json) | `orchestration` |
| [**Patricia**](cards/patricia/card.json) | `governance-review` |

An Agent Card's skills are the persona's execution contracts. Each card's `skills` list is
built from the contracts whose `fulfilledBy` names that persona, so the two can't drift: a
skill's id is the contract's capability, and its description points at the contract that
defines its inputs and output. The rest of the card (name, description, version, provider,
links, default media types) is written in `cards/<persona>/card.json`.

A card also needs the URL where the agent is served, which only exists once someone
serves it, and a link to its passport. So `card.json` leaves out `skills`,
`supportedInterfaces` and the passport link, and `scripts/agent_card.py` adds them when
it renders the card for a real endpoint:

```bash
python3 scripts/agent_card.py patricia --url https://agents.example.org/a2a/patricia
```

Publish the output at `https://<host>/.well-known/agent-card.json`. The endpoint must be
HTTPS (plain HTTP only for localhost). `--binding` names the protocol binding: `JSONRPC`
by default, and the spec's other core bindings are `GRPC` and `HTTP+JSON`. Bump a card's
`version` when its contracts change.

The passport link is an A2A extension in `capabilities.extensions`. Its `uri` is the
passport schema's URL, which names the extension, and its `params` hold the passport's
URL, its `version` (a string) and the SHA-256 of its canonical JSON (keys sorted, no
insignificant whitespace, UTF-8).

`scripts/agent_card.py --check` renders every card against a stand-in endpoint and checks
it against the `AgentCard` message in the A2A spec (`specification/a2a.proto`): required
fields, camelCase field names and media types. It also requires every URL on the card to
be HTTPS, which is house policy and stricter than the spec. A contract adds a skill to a
card when its `fulfilledBy` names `hives/skills-hive/skills/<persona>` or
`hives/agents-hive/agents/<persona>`. CI runs the check. The cards aren't signed yet.

A persona served over A2A's HTTP+JSON binding can also be described in OpenAPI 3.0, for a
low-code platform that imports OpenAPI. `scripts/openapi.py` renders the document from a
contract, as the card's skills are rendered: one operation, `SendMessage`, whose request's
data part is the contract's `inputs` and whose completed task's artifact is its `output`,
with Entra's OAuth2 flows as its security scheme. The A2A server serves it for a reviewer
(`servers/a2a/README.md`). `scripts/openapi.py --check` renders one for every contract
against a stand-in endpoint and checks it against the OpenAPI 3.0.3 rules it uses; CI runs
the check.

## A2A server

[`servers/a2a/`](servers/a2a) is a reference A2A server for one contract of one persona,
configured for Patricia's `governance-review`. It serves her card with an OAuth2
client-credentials security scheme, authenticates every call against an allowlist of
clients, checks input and output against the contract, enforces its per-call budget and a
monthly spending ceiling ($25 by default), and keeps tasks across restarts. The model is
configuration. It is built on the official A2A Python SDK and is the one part of the repo
that needs packages beyond the standard library. Its tests run in CI, and a recorded run
of the A2A TCK is in [`servers/a2a/conformance/`](servers/a2a/conformance/RESULTS.md).

[`deploy/azure/`](deploy/azure) is werkrbee's deployment of it: Azure Container Apps,
Microsoft Foundry through a managed identity, one Entra app registration per calling
product, a $25 budget alert, and an eval for choosing Patricia's model. The maintainer
runs the deploy. It is live on Claude Sonnet 5.5, which the eval chose
([`deploy/azure/eval/RESULTS.md`](deploy/azure/eval/RESULTS.md)).

Hosted Barry is the same server with the `orchestration` contract
([`design/hosted-barry.md`](design/hosted-barry.md)): an agent loop on the workflows-hive
engine, whose tools are delegation to Patricia and the tools a caller registers, with
gated actions pausing the task for a person's approval over A2A. `deploy/azure/` deploys
him beside Patricia, with his own identity and a $15 ceiling, and refuses to unless her
ceiling is set to $5 or less. Until a werkrbee product's MCP server takes his Entra token,
the one caller is
[`servers/verify-mcp`](servers/verify-mcp), a one-tool MCP server he is checked against
after each deploy ([`deploy/azure/README.md`](deploy/azure/README.md), "Hosted Barry").

## Caller registrations

A product that calls hosted Barry registers its tools for him in
`registrations/<caller>/registration.json` (`schema/registration.schema.json`). A
registration is server config, set when the caller is onboarded and never sent with a
request. It names the caller's approval policy, which must be the Queen Bee's Charter or
extend it, so every action the Charter gates stays gated. It lists the caller's MCP
servers in mcp-hive's format, each a remote server with a Server Card, and the scope Barry
asks his managed identity's token for when he calls it. And it maps each tool, keyed
`<server>/<tool>`, either to an action in the policy's vocabulary or as a fact source,
which the server calls itself and the model is never offered. A tool that isn't listed is
never offered, and a call to it is denied.

An action's map says where each part of the request the policy decides comes from, so the
model can choose a call's arguments without vouching for a fact that unlocks it
([`design/hosted-barry.md`](design/hosted-barry.md), "Actions, facts and trust"):

- **Scope values** come from the call's arguments (`{"from": "argument", "path":
  "channel"}`), or are fixed by the registration (`{"from": "value", ...}`).
- **The trigger** is always the caller's: the `trigger` in the metadata of the request that
  started the task, never the model's.
- **Facts about the actor**, such as `actor.role`, come from the caller's request
  (`{"from": "request", "field": "actor.role"}`), and every other fact from a lookup
  (`{"from": "lookup", "tool": ..., "input": ..., "path": ...}`). A lookup's input comes
  only from the call that will run, its subjects or the caller's request. A fact from the
  call's arguments is refused.
- **Subjects**, such as a message's recipients, are a list in the call's arguments. A
  lookup whose input is `{"from": "subject"}` is made for each of them, and the fact holds
  only when it is the same for every one. On a tool with subjects, every looked-up fact is
  looked up this way: a lookup whose input takes no subject would be made once, so a fact
  about one recipient, or none, could stand for all of them, and the check refuses it. A
  lookup that fails, or recipients who disagree, leave the fact missing, and a missing fact
  never satisfies a mandate or lets a call escape a prohibition.
- **Present items** come from the arguments, a fixed value, the number of subjects
  (`{"from": "count"}`) or a lookup, and each must be one the policy presents for that
  action. An item with no value is shown as missing.

`scripts/registrations.py` checks each registration, then runs the `cases.json` beside it:
each case is a tool call, the caller's request and what lookups return, with the decision,
rule, facts and presented values the policy must reach. CI runs it. Its `resolve()` turns a
tool call into that request, for the orchestration executor to decide. lineup's
registration, against the `lineup-etiquette` policy, is the worked example
([`registrations/lineup/`](registrations/lineup/registration.json)). Its `lineup` MCP
server is illustrative: lineup sends through third-party connectors today, which take API
keys rather than Barry's Entra token, so they can't be registered for him yet.

## Repository layout

```text
agents-hive/
├── agents/                       # WHO acts — portable personas (source of truth)
│   ├── explore/agent.md
│   ├── code-review/agent.md
│   ├── security-review/agent.md
│   └── charter-review/agent.md
├── contracts/                    # WHAT a worker must do — execution contracts
│   ├── governance-review/contract.json
│   ├── orchestration/contract.json
│   ├── code-discovery/contract.json
│   ├── code-review/contract.json
│   └── security-review/contract.json
├── cards/                        # HOW others find them — A2A Agent Cards
│   ├── barry/card.json
│   └── patricia/card.json
├── passports/                    # WHAT each may and may not do, and what it runs on
│   ├── barry/passport.json
│   ├── patricia/passport.json
│   └── explore/  code-review/  security-review/  charter-review/
├── teams/                        # WHICH agents work together, and what the whole job may do
│   └── review-team/              # team.json and the results of its checks
├── quality/                      # HOW useful their work is, judged on held-out tasks
│   └── brief-usefulness/         # quality.json, its pinned rubric, tasks and labels, and its results
├── lessons/                      # WHAT each has learned — plain-text lessons its passport pins
├── design/
│   ├── approvers.md              # design note: who may approve, verified how, and a protected evaluator
│   └── hosted-barry.md           # design note: hosting Barry over A2A
├── registrations/                # WHAT a caller's tools do — tool-to-action maps for hosted Barry
│   ├── lineup/registration.json  # the worked example, with its cases.json
│   └── verify/registration.json  # the verify server, hosted Barry's one caller for now
├── servers/
│   ├── a2a/                      # a reference A2A server (Patricia's review, Barry's orchestration)
│   └── verify-mcp/               # the one-tool MCP server hosted Barry is checked against
├── deploy/
│   └── azure/                    # werkrbee's deployment of them
├── schema/
│   ├── execution-contract.schema.json
│   ├── passport.schema.json
│   ├── registration.schema.json
│   └── team.schema.json
├── tests/                        # contract, passport, team, lesson, card-link, trust eval, roster, rollback and registration tests
├── adapters/                     # WHERE they run — harness taxonomy & overrides
│   ├── claude-code/  grok-build/  codex/  gemini-cli/  goose/  opencode/
│   ├── devin-desktop/  kiro/  cline/
│   ├── databricks-genie-code/  snowflake-cortex-code/   # data workspaces
│   └── github-copilot/
├── scripts/
│   ├── install.py                # render personas into each harness's agent format
│   ├── validate_contracts.py     # check contracts against the schema, here or a product's
│   ├── validate_passports.py     # check passports against the schema and their contracts
│   ├── trust_eval.py             # judge drift, record evaluations, gate promotion
│   ├── team.py                   # check a whole team offline, and gate its use on a person's approval
│   ├── propose_cases.py          # propose eval cases from answered review items and drift
│   ├── roster.py                 # list every agent: owner, version, pins, promotion, spend, open items
│   ├── rollback.py               # find an earlier version's commit, record a rollback
│   ├── registrations.py          # check caller registrations; resolve a tool call to a policy request
│   ├── agent_card.py             # render and check A2A Agent Cards
│   └── openapi.py                # render and check OpenAPI documents for A2A's HTTP+JSON binding
├── LICENSE
└── README.md
```

## Install

Agent formats differ across harnesses, so the installer **renders** each persona
into the right file and frontmatter per target (each agent is its own file, so
nothing is overwritten by merge):

```bash
git clone https://github.com/werkrbee/ai-hive.git
cd ai-hive/hives/agents-hive

# Render all agents into the default harnesses for a project
python3 scripts/install.py --dir /path/to/your/project

# Just explore + code-review into Claude Code
python3 scripts/install.py --harness claude-code --agent explore --agent code-review --dir /path/to/project

# Preview
python3 scripts/install.py --dry-run
```

## Agent files per harness

| Harness | Agent file |
|---------|-----------|
| Claude Code | `.claude/agents/<name>.md` |
| GitHub Copilot | `.github/agents/<name>.agent.md` (custom agents, which replaced chat modes) |
| Grok Build | `.cursor/agents/<name>.md` (`readonly: true` when the agent's tools can't write) |
| Codex | `.codex/agents/<name>.toml` (TOML, the prompt as `developer_instructions`) |
| Gemini CLI and Antigravity | `.agents/agents/<name>.md` (Antigravity's; `name` and `description` only) |
| Devin Desktop | `.devin/agents/<name>.md` (`tools` as `allowed-tools`, in Devin's names) |
| Kiro | `.kiro/agents/<name>.md` (`tools` in Kiro's categories: `read`, `write`, `shell`, `web`) |
| OpenCode | `.opencode/agents/<name>.md` (`mode: subagent`; the actions its `tools` lack become deny rules) |
| Cline | `.cline/agents/<name>.yaml` (frontmatter and a body, which Cline reads only from `.yaml`; `tools` in ClineCore's names) |
| Goose | `.goose/recipes/<name>.yaml` (a recipe, the prompt as `instructions`; `extensions` grants only the tools its `tools` map to) |
| AGENTS.md ecosystem | `.agents/agents/<name>.md` (`name` and `description` only, since Antigravity reads it) |

The data-cloud harnesses fall back to `.agents/agents/`. Codex and
Antigravity can't take an agent's `tools` list, and neither can the shared folder Antigravity
reads, so the installer warns for each agent that has one and says how to keep the session
read-only.

Grok Build's `readonly` classification ignores tool scopes such as `Bash(git:*)` and
treats `Task`, `Agent` and every `mcp__*` tool as possible writers. These agents get
no `readonly` flag; `Read, Grep, Glob` stays read-only. A tool's MCP name alone does
not establish that it only reads.

For Devin, Kiro and Cline, an unmapped tool is left out with a warning naming it;
the agent keeps every tool that does map. Add a required native tool by hand after
reviewing its scope. If none of an agent's tools map, installation fails before writing
that agent's file, including with `--dry-run`. This avoids default tool access without
relying on an empty list's behavior. An agent without a tools list keeps the harness's
default behavior.

## Adding an agent

1. Create `agents/<name>/agent.md` with frontmatter (`name`, `description`,
   optional `tools`, `model`) and a system prompt.
2. Update the agents table above.
3. Render it: `python3 scripts/install.py --agent <name> ...`.
4. If it fills a role, add it to that contract's `fulfilledBy`, or write a new contract
   under `contracts/<capability>/contract.json` and run `scripts/validate_contracts.py`.

## Relationship to the other hives

- **Barry** (skills-hive) *dispatches* these agents; agents-hive is his fleet as
  durable artifacts.
- **Patricia** (rules-hive) *governs* them; `charter-review` is her agent, and all
  agents operate under the Queen Bee's Charter.

## License

MIT — see [LICENSE](LICENSE).
