# Who may see AI use and cost, and for how long: privacy contract

Status: draft (#351). The owner has settled the points marked *Decided*; the rest are open.
Nothing here is built, and publishing it grants nobody access and turns on no new collection. It
covers the records in the [accounting](accounting.md) and [forecast](forecast.md) contracts. Code
was read at `bc217f5` on 2026-12-25.

## In short

People who pay for AI work need to see what it used and cost. They don't need to read the work. So
these records say *how much, for what, by which team, at what price*. They never say what was
asked or answered, and never a person's name.

Six rules:

1. **No content by default.** No prompts, answers, source code, file names or tool results.
2. **Some things are never kept, with no exceptions:** passwords, keys and other secrets, and a
   model's private reasoning.
3. **You see your own area.** Each person or program gets a role *and* a scope. Anything outside
   is refused, not just hidden on the screen.
4. **An ID is not a key.** Knowing a job's ID gives no right to open it.
5. **Copies expire, the record doesn't.** Dashboards and telemetry are deleted on schedule. The
   ledger and the audit log are kept.
6. **Seeing isn't approving.** Access to costs gives no power to spend, approve or change.

## What exists today

| Protection | Today | Where |
|---|---|---|
| Telemetry keeps only approved fields; unknown ones are dropped | Built | `observability-hive/DESIGN.md`, "Privacy"; `conventions.json` |
| Emails, keys, private links and home folders are stripped before anything is written | Built | same, "Sanitizing happens first" |
| Content needs a named exception with fields and 1 to 400 days | Built; none is turned on | same, "Content attributes" |
| One customer's telemetry can't be read with another's | Built for telemetry, offline | same, `CrossTenant` |
| Telemetry files are removed after 30 days | Built | `export-policy.json`, `retentionDays` |
| The audit log is never deleted or edited | A Charter rule | Queen Charter, "Keep the record whole" |
| Roles and scopes for reading use and cost | **Missing** | |
| Limiting exceptions to prompts, answers and code | **Missing:** an exception can also name system instructions, tool inputs and results, searches and evaluation notes | `conventions.json`, `content` class |
| Blocking a model's private reasoning inside a captured answer | **Missing:** nothing we found separates the two | same |
| Customer separation in the ledger | **Missing:** no line names a customer. Hosted reviews name a calling app; hosted runs name neither | `check_knowledge.py:55`, `orchestrate.py:764` |
| Checks when someone reads or exports the ledger | **Missing:** whoever can open the file sees all of it | `roster.py`, `outcomes.py` |
| A record of who viewed or exported | **Missing** | |

So today's real control is who can open the file. That is fine for one team on one machine. It
isn't enough for a shared dashboard, which is why these rules come before #350 and #571.

## Roles

We start with four roles: requester, lead, finance and auditor. The two marked "later" are
suggestions, added when someone needs them. Each role is always tied to a scope. Scopes run from
wide to narrow: customer (*tenant*), business unit, team, project or application, and a single
job. A role in one team says nothing about another. Someone with no role sees nothing.

| Role | Totals | Job by job | Forecasts | Invoices and shares | Who asked | Export |
|---|---|---|---|---|---|---|
| **Requester** | Own jobs | Own jobs | Own jobs | No | Self | Own jobs |
| **Team or application lead** | Their area | Their area | Their area | Their share | No | Their area's totals |
| **Finance** | Their business units | No | Totals | Yes | No | Totals and invoices |
| **Platform operator** (later) | Health and volume | Without cost | No | No | No | No |
| **Auditor** | Assigned scope | Yes | Yes | Yes | Coded ID only | Yes, recorded |
| **An agent** (later) | No | Jobs it ran | Jobs it ran | No | No | No |

- **Nobody gets content through a role.** That takes the exception below.
- **"Who asked" is a coded ID**, such as `usr_…`, and only where a record already has one.
  Matching a code to a person happens outside these records, by whoever owns that list.
- **Being an administrator of a system isn't one of these roles.** An administrator who needs cost
  data is given a role like anyone else.
- **The platform operator role needs another change first.** Today's telemetry rule says only
  someone who can read the original records may read what is derived from them
  (`observability-hive/DESIGN.md`, "Retention and access"). This role would see health without the
  costs, so it waits until that rule is changed by review.
- **Lines with no customer.** In a shared view, only an auditor whose scope is the whole House sees
  them. Every line in today's ledger is like that. So a shared view says that some lines aren't
  shown, and calls its figure a known subtotal.
- **Small groups.** A figure for a team of one is that person's use. So totals, shares, invoice
  splits, forecasts and exports that cover fewer than five people are folded into the next level
  up. If nobody knows how many people a figure covers, it is treated as fewer than five. The
  operator's job-by-job view needs the same limit before that role is used. Nor can the figure be
  worked out by subtraction. If a unit of 20 used $100 and its four-person team used $15, showing
  "the other 16 used $85" gives the team away, so neither part is shown. The same goes
  for cost recorded on a wider level with no team named, because nobody knows how many people it
  covers: a team inside that level is hidden too, so the cost can't be singled out. When counting
  to five, people in no team are left out, because any cost of theirs is on the wider level itself.
  The exceptions are deliberate: people see their own jobs, a lead sees their own area, and an
  auditor sees their assigned scope, on the record.
- **What counting people can't do.** These are known limits, and there may be others:
  - It counts the people in teams, not who spent. If everyone else behind a figure spent nothing,
    it equals the small group's cost, though the figure doesn't say so.
  - Someone in two teams or projects is counted in each, so a hidden group can be smaller than it
    looks. Avoiding that needs a count of different people, not a sum. Whoever builds this should
    use one where people can be in several areas.

## How a request to see something is decided

1. Work out who is asking from a verified sign-in, never from something in the request.
2. Find their role and scope. If there is none, refuse.
3. Check that everything asked for is inside the scope. If any of it isn't, refuse the whole
   request. A partial answer that looks complete is worse than none.
4. Remove the fields that role can't see and say that fields were removed.
5. Log the decision for exports, refusals and job-by-job reads: the coded ID, role, scope, policy
   version and time. The log doesn't repeat what was shown. These belong in the audit log, which
   has no entry for them yet (`check_audit.py:143`), so its format must first be extended, by
   review. Reads of invoices and shares are logged too. Ordinary reads of totals and forecasts
   aren't.

The same check runs for a screen, a report, a program and an export. If the check can't run, the
answer is no.

**Refusals are plain and give nothing away:** "You don't have access to this, or it doesn't
exist." The message is the same in both cases, so it can't be used to find out which jobs exist.
Errors give a type and a reference number, never a path, a query or another team's name.

## Exports

An export leaves our control, so it is tighter than a screen: a named purpose, a scope, a date
range of at most a year, a row limit, no content ever, and the same hidden fields as the screen.
It carries the policy version, when it was made, what was left out and which figures are partial
or estimated. We can set an expiry on copies we store. We can't recall one that was downloaded,
and the person exporting is told so.

Text fields in spreadsheets are written so that they can't run as formulas.

## If someone needs content

Investigating a failure may mean seeing an actual prompt, answer or piece of code. That takes a
separate written exception, for one product, that says: why, which fields, who may see them, what
is removed first, how long it is kept, who approved it, and when it ends. It is off until approved
and turns itself off when it ends. Content is stored apart from the accounts, with its own access.
It never appears in a dashboard, an export or a total.

An exception can cover prompts, answers and code, and nothing else. It can't cover secrets or
private reasoning. The code is looser than this today, as the first table says, so no exception
should be approved until it is tightened. The *number* of reasoning tokens isn't content, so it
needs no exception. Approving a tool or a software package isn't approval to read data.

## How long things are kept

| What | Kept for | Then |
|---|---|---|
| Telemetry and dashboards (copies) | 30 days, as today | Deleted. Can be rebuilt from the record, for fields the record holds |
| Stored exports | 7 days | Deleted. The log of the export stays |
| Content under an exception | As short as it says; 30 days at most | Deleted, and the deletion is recorded |
| The ledger, companion file and forecasts | No automatic end | A person may decide to archive |
| The audit log | No automatic end | A person may decide to archive |
| The list matching codes to people | Set by its owner, outside the House | Deleted when no longer needed |

- **Expiry never reaches the record.** The job that deletes copies has no permission to delete
  from the ledger or the audit log, and works from a list of what it may delete.
- **Archiving moves, it doesn't erase.** A ledger can't be archived while its month still counts
  toward a ceiling, because the ceiling is added up from that file. Archiving needs a named
  person, a reason and a check that the archived copy matches. The place it left says where it
  went.
- **Being asked to delete someone's data.** The records hold codes, not names, so removing the
  match in the separate list is how a person is unlinked while the record stays whole. Whether
  that meets a particular law is a question for counsel, not something this draft claims.
- **Corrections are added, not swapped in.** A late or corrected receipt names what it corrects,
  says why and where it came from, and both stay visible. Copies are rebuilt from the result.
- **Changes to these rules are recorded** with a version and date. A copy made under older, looser
  rules is rebuilt or removed when they tighten.

## What comes in from outside

Several products send more than we want. These are examples from their makers' documents, not a
full list:

- **Claude Code** includes the user's email whenever it has one, **Gemini CLI** includes it when
  signed in, **Grok Build** when the member has one, and **Kiro** when it can find it.
- **Gemini CLI** includes prompts *by default* once its telemetry is on, and **n8n**'s agent
  traces include prompts and tool results. Each has a setting that must be turned off first.
- **Claude Code**, **Codex**, **GitHub Copilot** and **Grok Build** can add prompts or answers,
  but only when someone turns that on.
- **Copilot Studio** [can
  log](https://learn.microsoft.com/en-us/microsoft-copilot-studio/advanced-bot-framework-composer-capture-telemetry)
  the user's ID, name and message text when that setting is on.
- **Amazon Quick**'s chat logs have fields for the user's message and the reply, and its
  [analytics](https://docs.aws.amazon.com/quick/latest/userguide/monitoring-usage-with-analytics-dashboard.html)
  lets administrators read conversations.
- **UiPath**'s traces show complete inputs and outputs. [A third party's
  guide](https://last9.io/docs/integrations/goose/) says **Goose**'s traces carry the user's
  message and tool results.

So imported records go through the same approved-field list as our own, *before* they are stored.
Emails are removed, not coded, unless the owner decides otherwise. An unknown field is dropped and
its name, not its value, is reported. Today's list has no field for reasoning tokens or effort, so
both would be dropped until it is extended. The [reporting map](reporting-map.md) has the other
sources.

## What must be proven offline before this is used

With made-up customers, teams and people:

1. A lead of team A asks for team B's jobs, totals and export. All refused, with the same words as
   for a job that doesn't exist.
2. A request covering A and B from someone with only A is refused whole.
3. Someone has a real job ID and no role. Refused.
4. Finance sees totals and no jobs. A four-person team appears only inside the level above, and
   can't be worked out by subtraction, from its neighbours or from the areas inside them. Nor can
   cost recorded on a wider level with no team named. This holds within the limits listed under
   Roles, and the made-up people are each in one team.
5. A record with an email, a key, a prompt and an unknown field comes in. None is stored, and the
   report names the fields only.
6. Copies expire. Every line of the ledger and audit log is still there, byte for byte.
7. A receipt arrives late with a correction. Both are kept and the total changes once.
8. The permission check fails to load. Everything is refused.
9. An export over the row limit is refused and not quietly cut short.
10. Content is requested under an exception that ended yesterday. Refused.

Offline tests now cover all ten, in
[`observability-hive/tests/test_ai_spend_privacy.py`](../../hives/observability-hive/tests/test_ai_spend_privacy.py).
Only the parts that exist are tested as real code: stripping fields from incoming telemetry (5) and
deleting old telemetry files (6). For the rest, the tests check a written-out copy of these rules,
because there is no access control to test. In 5, the import drops the fields but its report doesn't
name them yet.

Passing these shows the rules work on made-up data. It doesn't show that a live sign-in system, a
hosted database or a vendor's dashboard enforces them. Those are separate tests, each needing the
owner's approval, and stay marked *pending*.

## Who owns what

| Part | Owner |
|---|---|
| These rules, their versions and the exceptions | rules-hive |
| The ledger, companion file, forecasts and audit log | knowledge-hive |
| Stripping fields, telemetry copies and scoped views | observability-hive |
| Sign-in, and the lists of people, customers, projects, teams and business units | The product using the House |

## Keeping the sources current

Vendors change prices, fields and defaults often. Once a month a person gets a list of what has
changed since each source was last read. An automatic job may prepare that list and open a pull
request. It can't merge one. Each source has an owner and a date, and one older than its limit is
shown as out of date and not relied on.

## Decisions for the owner

1. **Are these the right roles?**
   *Decided 2026-12-25: start with requester, lead, finance and auditor,* and add the others when
   someone needs them.
2. **Should finance see individual jobs?** *Decided 2026-12-25: no.* They can ask an area's lead.
3. **Is five the right smallest group?** *Decided 2026-12-25: yes, to start.* It is a common
   choice, not a proven one.
4. **Are 7 days for exports and 30 for content right?**
   *Decided 2026-12-25: yes, to start.* Both are starting points. The code allows
   up to 400 days for content today, so the limit would need tightening.
5. **Who approves a content exception?** *Recommended:* the product's owner and someone from
   outside the team that wants it.
6. **Does counsel need to review retention** before real people's records are kept?
7. **What if one person holds two roles that together give a small group away?** Someone who is
   finance for a unit and leads its large team can subtract one from the other. *Recommended:*
   check for this when a role is given, and don't give both. The tests don't cover it.

## What this doesn't do

It adds no sign-in system, database or access. Enforcement is later work: #570 for what is
collected, #350 for reports and #571 for the dashboard.
