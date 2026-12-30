# Saying what a job will probably cost, before it runs: forecast contract

Status: draft (#347). The owner has settled the points marked *Decided*; the rest are open.
Nothing here is built. It uses the words and rules of the [accounting contract](accounting.md).
Code was read at `bc217f5` on 2026-12-25.

## In short

Before a job starts, its owner should see a low, a likely and a high figure, what those rest on,
and what couldn't be estimated. Afterwards they should see the forecast next to what happened, in
terms they can compare.

The House has no forecast today. It has a **reservation**, which holds money back to keep the
month within its ceiling. A single review holds the most that review could cost (`review.py:139`).
A job of several steps holds its *whole budget* from the start (`orchestrate.py:1195`), and each
step is then limited by what is left. Both protect the ceiling. Neither says what the job will
probably cost.

## Four numbers that are easy to confuse

| | Question it answers | Who sets it | Does it stop work? |
|---|---|---|---|
| **Forecast** | What will this probably cost? | An estimate | No |
| **Reservation** | How much must be held back in case? | Worked out from limits, or the whole budget | It can stop a job from starting |
| **Budget** | What may this cost? | The owner | Yes |
| **Actual** | What did it cost? | The accounts | No, it's history |

A forecast is never permission. A low forecast doesn't raise a budget, and approving a forecast
doesn't approve the spending or any action the job takes. A job that passes its high figure,
counting what it spent on parts nobody forecast, keeps running and its owner is told. Stopping
work because of cost is left to budgets and the monthly ceiling.

## What a forecast contains

1. **The job it is for**, by ID, its scope in a short sentence, the role or program that made the
   forecast, and when.
2. **Low, likely and high** use, in tokens or the product's own unit, and low, likely and high
   cost where prices are known. If only use can be estimated, only use is shown.
3. **A line for each part of the job** that can be supported: the main model work, helpers, tools,
   retries, checks and evaluations, review by an agent, review by a person, and shared costs such
   as computing or storage. A part that can't be estimated is listed as unknown.
4. **What it assumes**: the model and its price with the price's date, the effort setting, how
   much input will be cached, the length of answers, the number of turns and the limits on them.
5. **How it was made**, one of:
   - *from limits*: worked out from the job's settings;
   - *from similar jobs*: how many, from when, and how they were chosen;
   - *a person's judgment*: whose role.
6. **What could make it wrong**, in plain words.
7. **The reservation and budget**, shown beside it and named as such.

**Written parts stay general.** "Review 40 documents" is a scope. A document's title, a client's
name or a line from the work isn't. Forecasts follow the same access rules as the accounts
([privacy](privacy.md)).

**Low and high aren't guarantees.** They are described as a range of outcomes thought reasonable.
They may be given as a likelihood ("nine jobs in ten") only when enough similar past jobs support
it, and the number of jobs is shown.

**A total appears only when every part is known.** Otherwise it is "known parts", and the unknown
parts are named next to it.

**No forecast is a valid answer.** If there is nothing to base one on, it says "no estimate", with
the reason. It doesn't fall back to the reservation.

## When things change

A change of scope, model, price or plan makes a new revision. It says what changed and why, and
the first forecast is kept as it was. Afterwards, the actual is compared with both: the first
shows how good the planning was, the last how good the estimate was once the scope was settled. A
forecast isn't revised once the job has ended.

## Comparing it with what happened

- Compare like with like: only the parts that both the forecast and the accounts cover. The rest
  is listed as "not forecast" or "not recorded".
- Name what is missing on either side: use or a cost that was forecast but not recorded, or the
  other way round, and a part that ran whose cost nobody knows.
- Compare use before cost, so a price change isn't mistaken for a planning error.
- Say which kind of cost the actual is (rate-card, provider-stated or invoiced).
- Wait for late figures, or label the comparison provisional.
- A job that was cancelled or failed is compared, and marked, and kept out of the averages used
  for the next forecast.

## Worked example

Made up, prices included: $2 per million input tokens and $10 per million output. Offline tests
check these prices, the table and the figures below it against the made-up data they use.

*Review a set of documents and suggest changes.*

| Part | Low | Likely | High | Rests on |
|---|---|---|---|---|
| Main model work | $0.08 | $0.18 | $0.72 | 2, 3 or 6 turns; no caching assumed |
| Agent review | $0.02 | $0.05 | $0.15 | One review; two if it finds problems |
| Retries | $0.00 | $0.02 | $0.18 | None, one short turn or a quarter of the work |
| Document search tool | unknown | unknown | unknown | The supplier publishes no price |
| A person's review | 10 min | 20 min | 45 min | No hourly rate supplied |
| **Known parts, dollars** | **$0.10** | **$0.25** | **$1.05** | Search and the person's time not included |

Budget: $2.00, all of it reserved when the job starts. Neither is a forecast.

The model line, checked: low is 30,000 input and 2,000 output tokens, likely 60,000 and 6,000,
high 240,000 and 24,000.

**Then the owner doubles the documents.** Revision 2 says "twice the documents, same model and
prices", with known parts of $0.20, $0.50 and $2.10. Revision 1 is still there. The high figure is
now above the $2.00 budget, so the job might be stopped before it finishes. The forecast says so.
It doesn't raise the budget. Only the owner can.

**Afterwards.** The job cost $0.62 at the rate card and took 25 minutes of a person's time.
Against revision 2 it is inside the range and $0.12 over the likely figure. Against revision 1 it
is $0.37 over, and most of that is the added scope. Search is still "not recorded".

**A job with no estimate.** A new kind of work on a product that sells credits and publishes no
rates: "No estimate. No similar job has been run and the supplier doesn't publish what an action
uses." The owner can still set a budget.

## Decisions for the owner

1. **When is a forecast required?** *Recommended:* for jobs over an amount the owner sets, and
   optional below it. A forecast for a one-cent call costs more attention than the call.
2. **How many past jobs before giving a likelihood?** *Recommended:* at least 20 similar jobs.
   That number is a starting point, not a proven one.
3. **Should a job pause if it passes its high figure?**
   *Decided 2026-12-25: tell the owner, don't stop.* Stopping is what budgets are for.
4. **Where do forecasts live?** *Recommended:* in the job's record beside the accounts, kept as
   long as the accounts are.

## What this doesn't do

It doesn't change how reservations, budgets or ceilings work, and it adds no calculator. Draft
#353 has a forecast worksheet. Its cost lines fit the parts above, and it could be the first
form an owner fills in, once it is reviewed.
