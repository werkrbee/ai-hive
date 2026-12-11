# discover-outcomes: owner card

<!-- Rendered by hives/skills-hive/scripts/skill_card.py from cards/discover-outcomes.json and the skill's SKILL.md. Don't edit; change those and re-render. -->

**The job.** Find the need behind a proposed feature before anyone builds it, and hand planning an outcome it can check the work against.

**What it needs.** The request as asked; any task context already available, such as the issue, earlier answers or supplied evidence; answers to the one to three questions that change scope, when the context doesn't hold them.

**What you get.** An outcome brief in the shape of references/outcome-brief.md: who needs help and with what, the desired outcome and how it will be observed, the options compared, a recommendation and acceptance criteria, with unknowns marked rather than guessed.

**When to use it.** Use for ambiguous product requests, solution-first ideas, customer discovery, or translating business goals into agent work before implementation.

**When to skip it.** Skip routine fixes, explicit edits, and work whose need and acceptance criteria are already clear.

**How to start it.** The owner can start it, and the agent can select it. Starting or selecting a skill grants it no authority to act: sending, spending, deploying and merging still need the approvals they need.

- codex: the owner starts it with `$discover-outcomes` (type `$` and the skill's name, or choose it from `/skills`; in ChatGPT, `@`), and the agent may select it from its description; no setting needed.
- grok-build: the owner starts it with `/discover-outcomes` (type `/` in Agent chat and choose the skill, which attaches it to one message), and the agent may select it from its description; no setting needed.
- every other harness: not profiled, so unknown.

**Phases.**

| Phase | Needs | Loads | Hands off |
|---|---|---|---|
| discover | the request; task context | nothing more | the user, situation, job, current workaround and friction, with assumptions labelled |
| brief | what discovery found; the options compared | `references/outcome-brief.md` | the outcome brief, to Barry or the requesting agent, as intake for planning |

**What it loads.** Counted in characters and words; tokens depend on the model and aren't estimated.

| When | What | Characters | Words |
|---|---|---|---|
| discovery | name and description | 361 | 47 |
| use | SKILL.md | 3514 | 503 |
| phase brief | references/outcome-brief.md | 1411 | 213 |

**Worked example.**

Request: "Build a dashboard showing every agent's activity."

Discover who uses the information and what decision it supports. If the user
reports that stalled runs go unnoticed, frame the outcome as earlier detection
and recovery. Compare a stalled-run alert with a dashboard before recommending
one. Make detection of a known stalled run an acceptance criterion; leave the
response-time target unknown until supplied or explicitly proposed. If the user
explicitly requires the dashboard, retain that requirement and use the outcome
to prioritize its content.

**Limitations.**

- It discovers and recommends; it doesn't approve sending, spending, deploying or merging.
- It never invents customer quotes, metrics, owners or returns, so a brief built from little evidence says unknown a lot.
- A brief proves the plan is aimed at a need, not that shipping it helped: outcome validation comes after delivery.
- How a real model chooses it isn't verified on any harness; the selection evidence here is simulated.

**Owner.** @werkrbee

**Evidence.**

| Date | Level | Harness | What | Result |
|---|---|---|---|---|
| 2026-12-05 | format | any | skill_card.py check | pass |
| 2026-12-05 | simulated | codex | cases/discover-outcomes/selection.json | ambiguous 1, matched 8 |
| 2026-12-05 | simulated | grok-build | cases/discover-outcomes/selection.json | ambiguous 1, matched 8 |
| 2026-12-05 | simulated | any | cases/discover-outcomes/handoffs.json | matched 6 |

Native behavior isn't verified on any harness. Simulated results come from a scripted selector and handoff check, which prove nothing about how a real model chooses.
