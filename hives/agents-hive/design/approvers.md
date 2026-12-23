# Named and verified approvers, and a protected evaluator: design note

Status: accepted (#448, #563). It settles who may answer a team, quality or drift item, how
that person is verified, and what an evaluator must do to be independent of the candidate it
judges, before any code is written. #563 needs the names and #448 needs the proof. They share
one schema change, so they are decided once. It extends the assurance loop
([`docs/assurance-loop.md`](../../../docs/assurance-loop.md)) and adds no policy engine,
queue or ledger. It ends with the pull requests that build it.

## The problem

Three decisions put an agent to work: a team's use is approved, a quality evaluation's use
is accepted, and drift is answered. Each is only as good as the answer to "who said so?".
This is what the code did at `785d40d`:

| Item | Who may answer | What backs the answer |
|------|----------------|-----------------------|
| `quality` | An adopter in `roles.adopter` who isn't an evaluator, checked when the use is (`quality.py:576`) | A `quality.answered` audit entry with the same decision, `by` and `via` (`quality.py:572`) |
| `team` | Anyone. `approval()` reads the decision and never compares `by` with anything (`team.py:365-374`) | A `team.answered` entry, matched the same way (`team.py:370`) |
| `drift` | Anyone (`trust_eval.py:305`) | Nothing. Promotion reads the queue file alone and never opens the audit log (`trust_eval.py:262`) |

`by` is whatever the person typed after `--by`, or `WORKFLOWS_HIVE_ACTOR`. The engine checks
its shape, not whose it is (`run.py:740`).

The code differs from the issues in three places, and the design follows the code:

- #563 and #449 say drift items behave as team items do. They are weaker: an edit to a drift
  item's file changes the answer that promotion reads, and deleting an open one lifts its
  hold. Naming who may answer means little while the name can be edited, so drift answers
  must be backed by the log first.
- #448 names `quality` and `team` answers only. A team's approval also depends on its
  members' drift (`team.py:348`), so a verified team answer could rest on an unverified
  drift answer. Drift is included here.
- The quality schema accepts actors the engine refuses. Its pattern (`quality.schema.json:127`)
  allows `@werkrbee` and email addresses; an actor ID may be neither (`check_audit.py:41`). An
  adopter written that way could never answer, and the use would stay held.

## Who may answer

**The field.** A team gains a required `approval` object, and so does a passport's `eval`,
since only an agent with a trust evaluation can drift:

```json
"approval": { "approvers": ["usr_7f3a"], "identity": "recorded" }
```

`approvers` lists at least one actor ID, with no repeats. `identity` says what an answer must
prove: `recorded` takes the `by` in the log, as today, and `verified` needs the proof
described below. A quality evaluation already names its adopters, so it keeps `roles.adopter`
and gains only a required top-level `identity`.

**What the schema checks.** All three schemas use the audit log's actor pattern. The pattern
alone still lets an email address through, so the validators also call the log's own
`opaque()`, which the engine uses, and nobody can be named who couldn't answer. They refuse
an approver with the name of a passport, because an agent never answers its own queue, and
an evaluation that `requires` `independent` separation with `identity` `recorded`. A judge
nobody can reach is worth little if anyone can type the acceptance.

**When nobody is named.** The definition is invalid. `validate-artifacts.sh` fails in CI, and
the engine refuses the team's job, since it loads only a valid team. The alternative, an
optional field whose absence holds the use, reaches the same refusal later, at run time, in
front of someone who can't fix it.

**Where drift's approvers live.** Four places were considered:

| Place | Why, or why not |
|-------|-----------------|
| The passport's `eval` (chosen) | Drift belongs to one agent, and the passport already names its suite, baseline and threshold. It is outside `pins`, so baselines stay valid |
| The approval policy | The policy's digest is one of the pins. Editing the Charter's policy voids every baseline recorded against it, and new ones are paid evaluations. The policy also decides an agent's actions, not who promotes the agent |
| The team | An agent deployed on its own has drift and no team, and two teams could disagree about the same drift |
| The passport's `owner` | It is a GitHub account or team, not an actor ID (next section) |

A trial of the change in a scratch copy, with both passports and `review-team` re-pinned,
kept both baselines valid and passed the agents-hive and workflows-hive suites.

**Owner and approver stay separate.** `owner` is a GitHub handle: the account accountable for
the use. An approver is an opaque actor ID: who may answer. Nothing maps one to the other,
and the design adds no map. The gate doesn't need one, the log promises that `by` identifies
no one by name, and a published table of handles and IDs would break that promise for every
past entry. An owner who approves lists their own ID.

## When a wrong answer is refused

An answer from someone who isn't named is refused twice.

**When it is given.** The request puts the approvers and the `identity` in what the item
presents. The item's ID is a digest that covers its presentation, so the engine can trust
the list on an intact item without knowing what a team or an evaluation is. An answer from
anyone else, approval or denial, changes nothing: the item stays open for the right person,
and the log gains an `answer.refused` entry with the item, `decision`, `by`, `via` and `why`
(`not-named` or `not-verified`). The use is held while the item is open, so refusing a denial
opens nothing.

**When the use is checked.** `approval()` and the promotion check compare the logged `by`
with the current definition and hold the use, saying why, when it isn't named. This is the
check that decides. The first can be skipped by writing the queue and the log directly, and
an item asked before this change presents no approvers.

Checking only at use is the quality precedent, and it is safe, but it is unkind: the wrong
person's answer closes the item, an item can't be answered twice, and the right person must
be asked again. Checking only when answered would trust the queue. Quality items get both
checks too.

**Asking about drift again.** A team or quality use can always be requested again. Drift
can't: today an item is written once, by the evaluation that found it. Without a way to ask
again, an item could name one approver while the passport has come to name another, and
nobody could clear it. The hosted weekly job makes that likely, since it evaluates the
deployed passport, which can be older than the one being promoted.

So `trust_eval.py` gains `ask-again ITEM`. It writes a new item for the same result and
finding, with the same presentation and the approvers and `identity` the passport names now,
and logs it as the first was. Of the items for one result and finding, promotion reads the
one the log wrote last, as a team's does. Three rules keep this from opening anything:

- The new item is open, so it holds promotion where the old one did. Anyone may ask again.
- A denial isn't replaced, whoever gave it and whether or not the log still backs it. It
  holds until a newer baseline, as today.
- An item whose contents no longer give its ID holds, so an old item can't be edited to
  belong to another result, and so does one the log names and the queue has lost. Asking
  again clears neither. As for a team, the item is restored from a copy.

Asking again is free, and it is the way out whenever an answer stops counting: the approvers
or `identity` changed, a key was removed, or the log that held the answer was archived.
`assurance.sh` gains the same command for the hosted queue. It only adds to the log, so the
log still starts with what its immutable copy holds.

## How identity is verified

**The method.** The approver signs the answer with an SSH key, and the gate verifies the
signature with `ssh-keygen -Y verify`. The signed text is canonical JSON holding the item's
ID, the decision, `by` and the digest of the reason, in the namespace `queue-answer@ai-hive`.
The item's ID already covers the use, the tenant, the configuration, the presentation and the
request's time, so a signature can't be moved to another request, and the namespace stops one
made for a git commit from being used here.

| Method | Offline | Shows a person acted | Decision |
|--------|---------|----------------------|----------|
| SSH signature, hardware key | Yes | Yes, by touch or PIN | Chosen for `verified` |
| SSH signature, key in a file or agent | Yes | No: any process running as that person can sign | Recorded, never `verified` |
| A sign-in token (OIDC) | No | Yes, at sign-in | Left for a hosted queue. It needs an identity provider and a library to check its signature |
| A review on GitHub | No | Yes, at sign-in | Ties the gate to one host, and approves a commit rather than a use |
| A passphrase or one-time code | Yes | Partly | The checker holds the secret, so whoever can read it can forge |

**Touch has to be checked.** `ssh-keygen -Y verify` reports a good signature from a hardware
key whether or not it was touched: OpenSSH 9.8 only prints the signature's flags when
debugging (`sig_verify` in `ssh-keygen.c`), and a key can be made that needs no touch. The
flags are part of what is signed, so once the signature verifies, the gate reads them
itself. The method is then one of:

| `method` | Meaning | Meets `verified` |
|----------|---------|------------------|
| `ssh-key` | A key in a file or an agent signed | No |
| `ssh-sk-touch` | A key of the hardware type signed, and reports a touch | Yes |
| `ssh-sk-pin` | The same, and reports a PIN or a biometric | Yes |

**The keys.** Approvers' public keys are in `hives/agents-hive/approvers`, in OpenSSH's own
allowed-signers format: an actor ID, the namespaces it may sign in, and the key. That needs
no new schema, and a product points the engine at its own file. A validator refuses wildcard
IDs, IDs the log would refuse, keys with no namespace, and comments, which often hold a name
or an email. The file isn't part of a configuration's digest. The signature is verified again
at every check, so removing a key holds everything it approved until the use is requested, or
the drift asked about, again and answered with a key that is still listed.

**Registering a key.** The type and the flags don't prove hardware: a program can make a key
of the hardware type and set the flags itself. They are only as good as the check made when
the key was added. A key is added in a reviewed pull request, and whoever approves it confirms
with its holder that it was made on a security key. `ssh-keygen` can save the device's
attestation when the key is made, which supports that. Its manual calls the attestation
potentially sensitive, so it stays out of the repository, and the gate doesn't read it.

**What the records keep.** The queue item's answer gains `verified`, with the `method`, the
key's fingerprint and the signature. The `team.answered`, `quality.answered` or
`drift.answered` entry gains the same with the signature's digest, so the log names the
method without holding the signature. An entry with no `verified` was recorded only, which is
what every existing entry is. Both must agree, as `by` and `via` must today.

**Who refuses an unverified answer.** Every use whose `identity` is `verified`, and so every
evaluation that requires independent separation. For a team, that covers its members' drift
as well: with `verified` on the team, each evaluated member's passport must say it too, or
the team is invalid. A quality evaluation whose candidate is an evaluated passport follows
the same rule, since its acceptance rests on that agent's drift (`quality.py:551`).

**Channels.** Only `review_queue.py` signs at first, at the person's terminal. An answer
through the MCP server or A2A carries no signature, so it is refused for a `verified` use and
the item stays open. A product's attestation over A2A says which product called, not which
person ([hosted Barry](hosted-barry.md), "Who may answer"), so it doesn't count either.

**What a checkout can't prove.** The signature shows that a registered key signed this
answer. It doesn't show that the right key is registered, that the key is in hardware, or
that the check ran unmodified.
Anything that can write the checkout can add its own key, edit `team.py` or start the work
without asking. What changes is that forging an answer now takes a visible edit to a reviewed
file instead of a typed name. The result can be relied on where the gate and the key file are
read from a place the agent can't write, such as a deployment built from a reviewed commit,
and it is then as strong as the control over who may change that commit. The engine and
`approval` print this limit beside a `verified` result in a checkout.

## A protected evaluator

`boundary()` today reads a constant that says what the checkout gives (`quality.py:74`,
`:330`). A new adapter that only declared `independent` there would be believed, so what it
gives has to be shown by the result.

**What the candidate can't do.** An adapter gives `independent` when it runs the judge under
an identity the candidate doesn't hold, and:

- The held-out answers and the labels aren't in the repository or anywhere the candidate can
  read. Today's are committed beside `quality.json`, which suits a worked example and rules
  out independence. The definition keeps each file's version and digest. Each file also holds
  a random value, so a short answer can't be found by guessing against the digest.
- The candidate can't write the judge, the rubric, the tasks or the labels. The adapter runs
  them from a reviewed commit and names it.
- The candidate hands over outputs and gets back inputs and the result's totals. It never
  gets a held-out answer, a label, or which task failed and why.

**The interface.** An adapter has three calls. `describe()` returns what it gives, how, and
what it can't. `inputs(quality, config)` returns the held-out inputs. `evaluate(quality,
config, candidate, outputs)` returns a result signed with the evaluator's key, in the
namespace `quality-result@ai-hive`. It is the same mechanism as an answer, with the
evaluator's public key in the same file. A machine can't touch a key, so the method is
`ssh-key`, and what that shows is that this evaluator produced the result, not that a person
did. The namespaces keep an evaluator's key from approving anything.

**Who checks the held-out files.** `quality.py validate` needs them beside `quality.json`
today, to find tasks that overlap the practice ones, labels that name no task, and changes
that carry an answer. An evaluation that requires `independent` marks them as held by its
adapter instead, with no path. `validate` then checks the rest and says what it couldn't. The
adapter makes the missing checks before it judges, and its signed result says they passed. A
candidate's change that carries an answer is refused without saying which, and counts toward
the limit on evaluations, so the refusal can't be used to guess.

**What `boundary` says.** It reports `independent` only for a recorded result on this
configuration with a verified signature from a registered evaluator that isn't the
candidate's. An unsigned result, an unknown adapter or a signature that doesn't verify is
reported as such and doesn't meet the requirement. The checkout adapter goes on saying
"tamper evidence, not access control".

**What an adapter can't guarantee.** It says these itself, and the report repeats them:

- Someone who administers its host, its key or the held-out files can still change the outcome.
- The candidate sees the inputs, and each result says something about the answers. The
  adapter limits evaluations per configuration and records how many were run, which slows
  that and doesn't stop it.
- It can't tell whether the model met the tasks in training, or whether the rubric measures
  the outcome.
- It can't make an unprotected gate read its result.

**Which adapter first.** The contract and a stub that only the tests can load come first, and
no real adapter ships with them. A separate account on one machine, a CI job whose secrets
the candidate's branch can't read, and a hosted service with its own identity could each meet
the contract. The first is hard to show from outside, and the other two need credentials and
settings that need the owner's approval, so the choice is left to an issue of its own, once a
use needs it. Until then a use that requires `independent` stays held, as today.

## Migration

One pull request changes the three schemas, both evaluated passports, `review-team` and the
quality example, so there is one round of re-approval:

1. `barry` and `patricia` gain `eval.approval` and a new version. Their pins don't change, so
   their baselines stand and no evaluation is run.
2. `review-team` re-pins both, gains `approval` and becomes v4. Its new digest voids its
   recorded check and any approval, by design.
3. `brief-usefulness` gains `identity`, and its synthetic result is re-recorded.
4. The maintainer records the new team check, asks for the use again and answers it.

`review-team` starts at `recorded`. Moving it to `verified` later changes its digest and costs
another round, so it is worth deciding before step 2.

**Existing records.** No audit entry or queue item is rewritten, and an old log stays valid.
Old team and quality approvals are for old digests and no longer count. Drift has no digest,
so its existing answers go on being read, now with their log entry and the approvers' list.
An approval that fails either holds promotion until the drift is asked about again and
answered, unless the item is older than the current baseline. Naming the actor ID already
used to answer drift avoids that. Archiving a log has the same effect and the same way out.

**Products.** A product with its own teams or passports finds them invalid when it upgrades,
until it names approvers. The change is marked breaking and `docs/product-adoption.md` gets
the steps. A verifier older than the log it reads refuses the new fields, so the reader ships
a pull request before anything writes them.

## The pull requests

Each is offline, uses synthetic fixtures, and needs green CI and a Patricia review.

| | Change | Tests | Meets |
|-|--------|-------|-------|
| 1 | knowledge-hive: the audit log accepts `answer.refused` and `verified` | Both accepted; a malformed one refused; an old log still valid | Groundwork |
| 2 | agents-hive: a drift answer counts only when the log backs it, and `ask-again` clears one that doesn't. `trust_eval.py`, `roster.py`, `team.py` and `quality.py` pass the log, `deploy.sh` names the hosted one, and what shows drift (`roster.py`, observability-hive) shows a replaced item as replaced | An edited answer holds; one with no entry holds until asked again and answered; asking alone clears nothing; a denial survives it; an edited or lost item holds; no drift needs no log | Groundwork for #563 |
| 3 | Named approvers: the schemas, both checks, `ask-again` presenting the current approvers, and the migration above. `identity: verified` is accepted and holds, since nothing can verify yet | A named approver opens; an unnamed actor is refused when answering and when used, and logged; no approvers is invalid; the same for drift. Drift raised for one approver is cleared by the next after `ask-again`. A `verified` team or evaluation over a `recorded` passport is invalid | All of #563 |
| 4 | workflows-hive: signing and verifying answers, the key file and its validator | A touched signature opens; an unsigned answer, a file key, an untouched key, another person's key, an edited decision and a removed key are each refused; after a removed key, asking again and signing with a listed one opens | #448, second item and the approver part of the third |
| 5 | agents-hive: the adapter contract, signed results and a truthful `boundary`, with the stub | Reading held-out data is refused; an unsigned or forged result doesn't meet `independent`; overlapping tasks and a leaked answer are refused by the adapter; the checkout still says what it says | #448, first item and the rest of the third |

#447 also changes what a quality configuration's digest covers. Landing it before 5 avoids
re-recording the example twice.

The hardware signatures in 4's tests are recorded fixtures, since CI has no key to touch. Two
things need checking on real machines there: that signing works with the `ssh-keygen` each
platform ships, since some builds leave out hardware keys, and that verifying works without
one attached. If either fails, 4 stops and this note is revised.

## Out of scope here

A real evaluator adapter, and any credential, repository setting or deployment it needs.
Verified answers through MCP or A2A. Protecting drift entries at the end of the log: team
and quality entries have an anchor beside the log that shows when the last ones were cut
off, and `drift` and `drift.answered` don't, so cutting off a final `drift` entry and
deleting its item still lifts the hold on one machine. Adding them to the anchor needs a
migration for existing logs, whose drift entries it would otherwise report as unanchored,
and for `assurance.sh`, which doesn't carry the anchor. That is its own issue. Packages,
whose approvals have the team's gap (`package.answered` isn't compared with an approver
either) and can take the same `approval` object under #425. More than one approver for one
use. Approvals and escalations inside a run, which the approval policy and the product
already gate.
