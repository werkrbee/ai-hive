# What AI work used and what it cost: accounting contract

Status: draft (#347). One part is built: hosted agents' ledger lines keep the model that
answered, cached and reasoning tokens, the request ID and the provider's usage numbers. The owner
has settled the points marked *Decided*. Apart from those, these are proposed requirements that
stakeholders haven't confirmed.

This says what an honest account of AI work must record, what the House records today, and how to
get from one to the other without breaking the ledger. Code was read at `bc217f5` on 2026-12-25.
The companion contracts are the [forecast](forecast.md), [who may see it](privacy.md) and [what
each harness can report](reporting-map.md).

## In short

An owner should be able to ask of any piece of work: what did it use, what did that cost, who is
paying, and how sure are we? Today the House can answer the first two roughly, for its own hosted
agents, in US dollars worked out from a price in a settings file. It can't say which price was
used or what an invoice later said.

Five rules carry the whole contract:

1. **Use, price and who pays are three separate facts.** Each can be known without the others.
2. **Unknown is not zero.** A missing figure is shown as missing, never as `0`.
3. **A total with a gap is a "known subtotal".** Only a complete one may be called a total.
4. **Nothing is counted twice.** Every overlap (cached inside input, reasoning inside output, a
   helper's cost inside its parent's, a bill for calls already priced) has one rule.
5. **History isn't rewritten.** A late price or a correction is added beside the original.

## Words

| Word | What it means here |
|---|---|
| Job | The whole piece of work an owner asked for, helpers and retries included |
| Request | One question put to a model. A retry is another *attempt* at the same request |
| Artifact | Something the job produced and people keep: a report, a pull request, a file |
| Publisher, host, biller | Who made the model, who runs it, and who sends the bill. Often three companies |
| Token | The unit most models count text in. Some products sell credits, actions or hours instead |
| Cached input | Text the provider had already read and charges less to reuse |
| Reasoning | Text a model writes to itself before answering. Usually billed, never shown |
| Effort | The setting that tells a model how hard to think |
| Reservation | Money held back in case a job needs its most. Not a forecast and not a cost |
| Budget | The most the owner allows |
| Allowance | Use a plan includes. Using it adds nothing to the bill until it runs out |
| Rate-card cost | Use multiplied by a price. Our arithmetic, not a bill |
| Invoiced cost | What the biller's invoice says |
| Share | A part of a cost nobody can meter per job, divided by a stated rule |

## What the House records today

The ledger is one line per piece of metered work (`hives/knowledge-hive/DESIGN.md`, "Usage
ledger"). It is sound at what it does: it is only added to, it reserves the worst case before a
review or a job's whole budget before it starts, and it refuses work at the monthly ceiling. The
gaps:

| Question | Today | Where |
|---|---|---|
| Which model answered? | Kept as `servedModel` when the reply says. Older lines have only the one we *asked for* | `providers.py`, `_said()` |
| Who made it, hosts it, bills for it? | Publisher only (`provider`) | `orchestrate.py`, `who()` |
| How much input was cached? | Kept for the Messages API and for OpenAI. Other publishers' raw numbers are kept, not sorted | same |
| How much was reasoning? | The same | same |
| What effort was used? | No effort setting is sent or recorded | `providers.py` |
| At what price? | The dollars are kept, not the price, its date or source | `config.py:128` |
| Are the figures measured? | One label (`basis`) covers both, so a real token count is marked as an estimate because its dollars are one | `orchestrate.py:770-773` |
| Did a call end without a count? | Charged at its whole reservation, with no tokens. Safe, but a worst case then sits among the costs | `orchestrate.py:698-713` |
| What did a tool or another agent cost? | The step says `0`, meaning "not counted here" | `orchestrate.py:868`, `:872` |
| How many times was it refused and retried? | A rate-limit refusal leaves no ledger line. The House treats it as unbilled | `orchestrate.py:729` |
| Which report did it pay for? | A hosted run's result can be traced to its cost through the run's ID. There is no link by artifact, by version, or for a report several jobs share | `orchestrate.py:765`, `:976`, `:987` |
| Which customer, project, application, team or business unit? | None of these. The agent (`passport`) is named, and hosted reviews also name the calling app (`client`). Hosted runs don't | `check_knowledge.py:55`, `orchestrate.py:764`, `review.py:177` |

**Is today's dollar figure wrong?** For providers that cache automatically and include cached text
in the input count, it can be too high: all input is charged at the full price. For providers that
report cached text *beside* the input count, that text is now added to the input and charged at the
same full price: too much for a cache read, too little for a cache write. The House doesn't ask
those for caching, so there should be none today. Price each kind before turning caching on.

## What an account records

Every fact is optional unless it says required, because no producer can supply them all. A fact
that applies but couldn't be had is listed as missing, with one of three reasons: `not-exposed`
(the producer doesn't offer it), `not-collected` (it does, and we didn't keep it) or `pending` (it
should arrive later).

**1. What the work was.** Links from job to request to attempt to artifact, using the IDs that
exist (`runId`, `step`, `taskId` and the provider's `requestId`) and adding a job, a request, an
attempt number, and artifacts with their versions. An artifact is linked by an ID, never by its
title, file name or address, which can give away the work. A helper's job names its parent. Every
record says which version of this contract it follows. When it started, when it ended and how:
completed, failed, cancelled or refused.

**2. Who and what it was for.** Customer (*tenant*), project, application, workload, team and
business unit: all codes rather than people's names. All are optional on one owner's own machine.
In a view several customers or teams share, a line with no customer is not shown to anyone but an
auditor, because nobody can say whose it is. Purpose is kept two ways that are never merged:
*declared* (the requester said so) and *classified* (a tool guessed, with the tool, its version
and how sure it was).

**3. Which model.** Publisher, host and biller, separately. Requested and served model, with route
and version. If the provider didn't say which model answered, the account says that is missing. It
doesn't fill the gap with a deployment's name or a menu label. Those show what was asked for, not
what replied. Requested and effective effort, on the same terms.

**4. What was used.** The provider's usage numbers exactly as given (numbers only, never the
reply), and the same numbers in the House's common form, below. Units that aren't tokens keep
their own name and are never turned into tokens.

**5. What it cost.** Below.

**6. How we know.** The source of each figure (the provider's reply, a harness's own report, an
admin report, an invoice, our arithmetic, or a person), when it was read, and how recent the
source said it was. Token evidence and dollar evidence are marked separately.

## Counting tokens once

The common form has two totals, each with parts inside it:

- **Input** = new text + read from cache + written to cache.
- **Output** = the visible answer + reasoning.
- **Total** = input + output. Cached and reasoning tokens are never added again on top.

Providers report this differently, so each needs its own rule:

| Provider's API | Is cached text inside its input count? | Is reasoning inside its output count? |
|---|---|---|
| OpenAI Responses | Yes, reads and writes | Yes |
| OpenAI Chat Completions | Yes: its document calls cached tokens part of the prompt count | Yes |
| Anthropic Messages | **No.** Add cache reads and cache writes to get the input | Yes |
| Google Gemini | Yes | **No.** Add "thoughts" to the answer. Tool-use text is also separate |
| Another publisher through Chat Completions | Unknown until its document is read. Keep its two totals, marked unconfirmed, and sort no parts into them. *Decided 2026-12-30* | Same |
| Any other API | Unknown until its document is read. Keep the raw numbers, make no total | Same |

A reply through Anthropic Messages is sorted by that API's own rule, whoever made the model, as the
server does today.

If the provider's own total disagrees with ours, keep both and flag it. If a part is missing, the
total can still be right (a provider's input total stands without its cached part), but the
missing part is named and the price is marked as uncertain.

## Three kinds of money

| Kind | What it is | What must be kept with it |
|---|---|---|
| **Rate-card cost** | Use × price | Currency, price for each kind of token, the price list's version and source, when the price took effect, any discount supplied |
| **Provider-stated cost** | A figure in the reply or an admin report | Which report, its date, and whether it is after discounts, before credits or before tax |
| **Invoiced cost** | What the bill says | Invoice reference, period, currency |

They describe the same spending, so they are compared, never added. The most reliable one
available is shown as the cost, and the difference from the others is shown beside it.

**Plans and allowances.** A flat subscription isn't a price per request. Work inside an allowance
has an added cost of zero *and* a share of the flat fee, and both are worth knowing. A share
states the period, what it is divided by, the rule and who set it, and shows whatever is left
over. The leftover is never spread quietly. What the same work would have cost at list price may
be shown for comparison, labeled as that.

**Everything else a job costs.** Tools, computing, storage, monitoring, licenses and people's
review time belong in the account when someone supplies them, each in its own unit. An hour of
review stays an hour unless a rate is supplied. No price is written into the code or this
document; prices are dated inputs.

**"Full known cost"** is the sum of what is known, with the missing parts listed. It isn't an
invoice, and it isn't cost of goods sold.

## Never twice

- **Helpers.** Each agent records its own calls. The job adds them up once. A parent's step says
  "recorded elsewhere" and points there. It doesn't say `0`, and it doesn't copy the figure.
- **Retries.** Each attempt has its own line. A refused attempt costs nothing if the provider says
  so. One that was sent and lost is "unknown, at most the reservation".
- **Cancelled and failed work.** What it used still counts. Failure doesn't refund it.
- **Shared artifacts.** The making of a report is charged once, to the job that made it. Later
  users can be given a share by a stated rule. The shares and the leftover add up to the original.
- **Invoices.** Matched to the lines they cover. The difference is recorded as a difference.

## Fitting it to the ledger we have

The ledger's checker refuses any field it doesn't know (`check_knowledge.py:562`), and the monthly
ceiling, the roster and the outcomes report all add up `usd` line by line. A correction written as
another dollar line would be counted twice by all three. So:

1. **Existing fields keep their exact meaning.** `provider` stays the publisher, `model` stays
   what was called, `usd` and `tokens` stay as they are, and `basis` stays one word for the line.
2. **New detail about a call is added to its line** as optional fields: an ID for the line, the
   contract version, the token parts, the served model, host, biller, effort, price reference and
   links. Existing readers that only add up `usd` aren't affected.
3. **Statements about spending go in a companion file** next to the ledger: late prices,
   corrections, invoices, flat fees and shares. Each names the lines or period it is about. It is
   not a second ledger: calls are recorded only in the ledger. No ceiling adds it up, so the next
   rule is needed too.
4. **Work under a dollar ceiling must have a dollar figure, a price or a worst case, reserved
   before it runs.** Its ledger line must carry a dollar figure when it ends. Today the ceiling
   counts a line with no dollars as zero (`ledger.py`, `read_totals`), so an unpriced call would
   slip past. Hosted agents must have a price set, but a price of 0 is accepted (`config.py:357`).
   It should be allowed only when the work really is free. If a late price or a correction shows a
   ceiling was passed, the owner is told. It is never left only in the companion file.
5. **Old lines stay valid and are never edited.** A reader treats a missing new field as
   `not-collected`. We know an old hosted line's tokens were counted by the provider only because
   of which program wrote it. A reader may say so, but must not change the line.
6. **The checker learns the new fields and the companion file before anything writes them.** It
   refuses unknown files as well as unknown fields. One fixed set of old lines must produce the
   same totals before and after.

How a line looks today, and what the same call would still add:

| | Today | Added |
|---|---|---|
| Identity | `runId`, `step`, `taskId`, `requestId` | line ID, job, request, attempt, artifacts |
| Model | `provider`, `api`, `model`, `servedModel` | host, biller, effort asked for and used |
| Tokens | `tokens`, `tokenDetail` {input, output, cacheRead, cacheWrite, reasoning}, `usage`, `missing` | the same for other publishers, once their rules are read; a mark for unconfirmed totals |
| Money | `usd`, `basis` | price reference; separate evidence for tokens and dollars |
| Attribution | `client`, `passport`, `capability` | customer, project, application, workload, team, business unit, purpose |

For a provider that reports cached text beside its input, `tokenDetail.input` must be the whole
input, or the old total is short. The existing rule that input and output add up to `tokens` still
holds.

**With draft #353.** That draft has its own planning record, cost categories and eight use cases.
It isn't merged, so it isn't the rule here. This contract can use its category names (model use,
cache, retrieval, tools, computing, storage and monitoring, people, other) if the owner accepts
them, and its planning record should point to these accounts and not repeat them.

## Worked examples

All made up, prices included. Each has a made-up case in
[`knowledge-hive/tests/fixtures/ai-spend/`](../../hives/knowledge-hive/tests/fixtures/ai-spend/), and
a test fails if a figure printed here isn't in its case or worked out from it. The server's tests
check the token counts of the first two. The tests show that these rules agree
with each other and with today's ledger. They don't show that anything keeps these accounts yet.

**Cached input and reasoning.** A provider reports 12,000 input tokens, 8,000 of them cached, and
900 output tokens, 600 of them reasoning. The total is **12,900**, not 21,500. At $2 per million
new, $0.20 cached and $10 output, the cost is **$0.0186**. Today's arithmetic would say $0.0330.

**The other way of reporting.** A provider reports 1,000 input, 10,000 read from cache, 2,000
written to cache and 500 output, 200 of it reasoning. Input is **13,000** and the total
**13,500**. With cache writes at $2.50 per million, the cost is **$0.0140**.

**A retry.** The first attempt is refused for a rate limit and the provider doesn't charge. The
second is sent and the connection drops, with $0.05 reserved. The third succeeds at $0.0186. Known
subtotal **$0.0186**, and **at most $0.0686**.

**A late price, for work outside any dollar ceiling.** A call uses 4,000 tokens on a model with no
price on file. The tokens are complete and the cost is `pending`. Next week a price arrives and a
companion record adds the cost with that price's date. The original line is unchanged.

**A subscription.** A $200 monthly plan covers 1,000 units of recorded use: 300 by team A, 450 by
team B and 250 nobody claimed. Divided by recorded use, that is **$60, $90 and $50 left over**.
The added cost of each request was $0.

**An invoice.** The ledger's rate-card cost for a month is $41.20 and the invoice says $38.90. The
cost is **$38.90 invoiced**, and the $2.30 difference is shown. It is never $80.10.

**A helper.** A lead agent spends $0.40 and the agent it calls spends $0.25. The job is **$0.65**.
The lead's step for that call says "recorded elsewhere".

**A shared report.** A $12.00 report is used by three teams. The rule gives team A $7.00 and team
B $3.00, and team C has no agreed share. **$2.00 is left over** and shown.

**Cancelled part-way.** A job is stopped after two calls costing $0.03 and $0.02. Its cost is
**$0.05**, its outcome is `cancelled`, and it has no artifact.

**Team known, business unit not.** $5.00 of work names its team only. It counts for the team, and
for the business unit it appears as **$5.00 unattributed**.

## Decisions for the owner

1. **A companion file beside the ledger**, or new kinds of line inside it?
   *Decided 2026-12-25: companion file.* New kinds of line would break or mislead today's readers.
2. **One currency or many?** *Recommended:* keep `usd` as it is, and let companion records carry
   another currency with the exchange rate and date supplied. No automatic conversion.
3. **Which cost is shown first** when several exist? *Recommended:* invoiced, then
   provider-stated, then rate-card, always labeled.
4. **Who keeps the lists** of customers, projects, applications, teams and business units? Nothing
   owns them today. *Recommended:* the product using the House, not the House.
5. **Use #353's category names?** *Recommended: yes*, after that draft is reviewed.

## What this doesn't do

It adds no calculator, price list, provider connection or permission to spend. Reservations and
ceilings stay with workflows-hive and the hosted servers. Collecting the new detail is #570, the
reports are #350 and the dashboard is #571.

## Sources

Read 2026-12-25: OpenAI [prompt
caching](https://developers.openai.com/api/docs/guides/prompt-caching),
[reasoning](https://developers.openai.com/api/docs/guides/reasoning) and [organization
usage](https://developers.openai.com/api/reference/resources/admin/subresources/organization/subresources/usage);
Anthropic [Messages](https://platform.claude.com/docs/en/api/messages) and [prompt
caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching); Google
[generateContent](https://aistudio.google.com/api-reference/generate-content).
