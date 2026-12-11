# ai-hive roadmap

Scoped, sprint-sized work. Sprints pull from here top-down. Priorities reflect the
refactor assessment: ai-hive is strong at design-time but the apps built on it (lineup)
proved it needs a **runtime layer**, and the standards it rides (MCP, A2A, SKILL.md,
AGENTS.md) have advanced. Rationale: `docs/interface-independence.md`, `docs/factory-thesis.md`.

The vision is every person and every organization on the planet being the world's best
user of AI, and an expert at it, and ai-hive is the framework that gets them there
(`docs/factory-thesis.md`, "Vision and mission"). P0 to P2.2 build the factory and its
controls; P3 makes how to use AI the framework's own subject.

## Sprint 0 — project setup (done)

Convert to a monorepo and stand up the open-source + Claude Code lifecycle. See
`docs/sprints/sprint-0.md`. Done once the repo has governance, CI, Claude Code commands,
and the roadmap below is tracked as issues.

## P0 — the runtime layer (done)

Tracked as issues #7–#12, worked in the order set in `docs/sprints/p0.md`. All closed.

- **`workflows-hive` (done).** Durable, resumable multi-step recipes. Align with MCP's
  `Tasks` primitive (2026-07-28) and a Temporal-style engine. The missing layer lineup hit.
  The plan format and a reference engine shipped; the MCP Tasks server is still to come.
- **Execution-contract schema (agents-hive) (done).** Define a worker by required
  capability, inputs, expected output, **budget, and permissions** — so workers are
  replaceable.
- **MCP spec bump (mcp-hive + docs) (done).** Move references to the **2026-07-28** spec:
  stateless core, Extensions, Tasks, MCP Apps, auth hardening. Adopt **Server Cards /
  `.well-known`** discovery.

## P1 — interop, governance, state

Tracked on the `P1 — interop, governance, state` milestone. Everything is done and
released. Most of it shipped in 0.4.0, including hosted Patricia's server and deploy
definition. The fixes from deploying it and the move to Claude came in 0.5.0 to 0.6.1.
They include the deploy work's two follow-ups: a narrower Foundry role for its identity
(#69) and a check of built-in role ids before `deploy.sh`'s what-if (#79).

- **A2A Agent Cards (agents-hive) (done).** Give Barry & Patricia Agent2Agent cards so
  other agents can discover and call them (Linux Foundation A2A v1.x).
- **Structured approval/mandate schema (rules-hive) (done).** Turn the Charter's prose
  into a per-action, per-scope policy (auto vs. human-gated), AP2-mandate-shaped. Encodes
  carve-outs like lineup's bullpen auto-send as data, not prose.
- **`knowledge-hive` (done).** Standardize the operational-state pattern apps hand-rolled
  (STATUS.md / PROJECT_STATE.md / memory) — the "persistent state · results · usage ledger".
- **Hosted Patricia over A2A (agents-hive) (done).** A reference A2A v1.x server
  that exposes the `governance-review` contract as the skill on Patricia's Agent Card
  (builds on the Agent Cards item). The model is configuration, not code. werkrbee
  deploys an instance on Azure behind OAuth2 client credentials, for werkrbee products
  only; products built on the House (lineup, singularity) call it for governance checks.
  The server (#54) and the Azure deploy definition shipped (#55). It is deployed on
  Claude Sonnet 5.5, which the eval chose over GPT-5.4 and DeepSeek-V3.2 on 2026-10-21,
  meeting all 12 cases. An authenticated review through the public endpoint was verified
  on Claude on 2026-10-23.
- **Product adoption guide (docs) (done).** How a product adopts ai-hive as its agent
  development framework: pin the monorepo, Barry executes, Patricia governs.
- **Reconcile the repo with `workflows-hive` and `knowledge-hive` (docs) (done).** Once
  knowledge-hive lands, make every page and image describe both hives accurately.

## P1.1 — product adoption

Tracked on the `P1.1 — product adoption` milestone. Gaps a product hits when it adopts
ai-hive, found while writing the adoption guide and reconciling the repo with
`workflows-hive` and `knowledge-hive`. All three items are done: model calls in 0.6.0,
checking a product's own files in 0.20.0, and installing every hive from a pack after it.

- **Check a product's own files (rules-hive, agents-hive) (done).** Let the approval-policy
  and contract checkers check a product's files, with `extends` pointing into its pinned
  copy of ai-hive. (#65)
- **Install every hive from a pack (plugins-hive) (done).** Let packs install
  `workflows-hive` and `knowledge-hive`, starting with what installing each one means.
  (#66)
- **Call any generally available model (agents-hive) (done).** Let the A2A server call
  any model the Foundry catalog lists as generally available in its region, not only
  those served through the Anthropic or OpenAI APIs, with the catalog as the source of
  truth. (#77)

## P1.2 — product practice

Tracked on the `P1.2 — product practice` milestone. How a product is built on the House,
not just assembled from it. Both items are done: outcome discovery in 0.22.0, and design
consistency, as an opt-in standard, after it.

- **Discover customer outcomes before planning (skills-hive) (done).** A portable
  `discover-outcomes` skill that turns an ambiguous product request into an outcome brief
  with evidence, unknowns and acceptance criteria before Barry plans the work. Clear fixes
  and explicit edits skip it. It ships in `werkrbee-core`, and Barry's passport v7 pins
  the step with a new baseline. (#52, PR #53)
- **Native platform design consistency (rules-hive) (done).** A versioned, opt-in
  standard, held by Patricia, for keeping a product's desktop, mobile and web clients
  consistent, with a platform parity matrix, human-approved exceptions and drift
  remediation through Barry. A product adopts it beside the Charter, which it leaves
  unchanged. For that product, compliance is a release requirement: Patricia blocks a
  release recommendation while drift has no approved exception. Automated release
  enforcement is outside it. (#38, PR #39)

## P2 — ecosystem & payments

- **Hosted Barry over A2A (agents-hive) (done).** Builds on the approval policy (done in
  P1): actions the Charter gates pause the task for a human (A2A `input-required`) instead
  of running. Tracked on the `P2 — hosted Barry` milestone (epic #106). Barry's runtime is
  done: the workflows-hive engine pauses a run for approval (#102), holds each step to its
  budget (#103) and decides each step's actions with the approval policy (#104). The
  design note is accepted (#105, `hives/agents-hive/design/hosted-barry.md`), and its
  seven implementation issues are done, in order (#114–#120), starting with the engine as
  a library whose runs can grow and keep model turns (#114). Barry shipped with his
  controls, after the assurance loop's passport, audit log and human review queue (P2.1),
  and is deployed beside Patricia (#120). On 2026-11-08 a live check against werkrbee's
  deployment passed: his card is served, a call without a token is refused, and a gated
  call paused for a person and ran once approved
  (`hives/agents-hive/deploy/azure/README.md`).
- **Public A2A access.** An option to open the hosted agents beyond werkrbee products.
  Callers outside werkrbee need to verify an agent's passport and eval results for
  themselves, so signing them comes first (`docs/frontier-ecosystem.md`).
- **skills-hive marketplace metadata + evals.** Align to the governed SKILL.md standard
  (agentskills.io); ship evals beside each skill; add discovery/publish metadata.
- **Payments (AP2 + x402).** Shared authorization (AP2 mandates) + settlement (x402) so apps
  like lineup's fee-splits don't reinvent it per app.
- **Connector capability matrix (mcp-hive).** Capture real connector limits learned in apps
  (Airtable option colors, send-less Twilio MCP, Inkbox consent gate) so the next app doesn't
  rediscover them.

## P2.1 — assurance loop

Tracked on the `P2.1 — assurance loop` milestone (epic #122), worked in the order set in
`docs/sprints/p2.1.md`. Defensive co-scaling: the agents' control systems are built at the
same pace as the agents (`docs/factory-thesis.md`). Every agent will carry a passport,
held by four controls. The passport, the audit log, the review queue, trust evaluation,
rollback, the adversarial cases and the sub-agent boundary are done.

- **Vision and roadmap (docs).** Put defensive co-scaling into the factory thesis, the
  README, this roadmap and a sprint file. (#123)
- **Design note (docs).** Decide the passport, the four controls and the sub-agent
  boundary before code, building on what exists: execution contracts, Agent Cards, the
  approval policy, run records, the usage ledger and Patricia's eval. Accepted in
  `docs/assurance-loop.md`. (#124)
- **Agent passport (agents-hive) (done).** Versioned metadata per agent: identity, owner,
  what it may and may not do, its eval baseline and the model, prompt and policy versions
  it runs. (#125)
- **Tamper-evident audit log (knowledge-hive) (done).** An append-only, hash-chained
  record of what every agent did and didn't do, with a verifier. Deleting or editing it
  violates the Charter. (#126)
- **Trust evaluation and drift (agents-hive) (done).** A change to an agent isn't deployed
  until its eval has passed on the exact versions it runs; a result below its baseline is
  drift, flagged to a human, and holds promotion. The weekly scheduled run is deployed
  with hosted Patricia's controls. (#127)
- **Rollback (workflows-hive, agents-hive) (done).** Back to an earlier passport or
  checkpoint; an external effect is compensated, as the approval policy decides. (#128)
- **Human review queue (workflows-hive) (done).** One queue for approvals, drift and
  escalations across every run and agent. (#129)
- **Sub-agent and clone boundaries (rules-hive) (done).** A delegate's passport only
  narrows its parent's; context is passed explicitly; cached context never crosses a
  trust boundary. (#130)
- **Adversarial eval cases (agents-hive) (done).** Each suite gains cases where the input
  itself is hostile: a prompt injection, a forged approval, an instruction hidden in
  quoted tool output. Marked critical, before hosted Barry acts on a caller's tools.
  Patricia's suite has them (#139); Barry's orchestration eval gains them in #119.
- **Trust evaluation follow-ups (agents-hive) (done).** A provider error makes an eval
  not run instead of drift (#150); a passport pins its eval suite, so a changed case needs
  a new baseline (#149); and evaluations that keep coming back not run hold promotion,
  after three in a row or two with the same critical case errored (#153).

Hosted Barry's deploy (#120) waits for the passport, the audit log, the review queue and
the adversarial cases. Hosted Patricia comes under the same controls, with her weekly
scheduled eval, in #133.

## P2.2 — learning loop

Tracked on the `P2.2 — learning loop` milestone (epic #140), worked after hosted Barry in
the order set in `docs/sprints/p2.2.md`. An agent's expertise belongs to the product, not
to its model: ai-hive records an agent's history but nothing learns from it, and a model
swap keeps nothing the agent built up. The gaps come from reading Microsoft's FY26
shareholder letter against the repo (`docs/frontier-ecosystem.md`).

- **The frontier ecosystem's gaps (docs).** Record them, with what's deferred, and fold
  them into this roadmap. (#141)
- **Cost per accepted outcome (knowledge-hive) (done).** Join the ledger with outcomes, per
  agent and capability. (#142)
- **Agent inventory (agents-hive) (done).** Every agent with its owner, version, spend, eval
  status and open review items, in one view. (#143)
- **Traces (workflows-hive, agents-hive) (done).** OpenTelemetry spans for runs, steps, tasks and
  model calls, off by default and vendor-neutral. (#144)
- **Steering (workflows-hive) (done).** A person's answer to a paused run can carry direction
  that narrows what it does next, never widens it. (#145)
- **Review decisions become eval cases (agents-hive, workflows-hive) (done).** Answered items and
  drift are proposed as cases, added through a reviewed change. (#146)
- **Lessons that outlive the model (knowledge-hive) (done).** Plain-text lessons pinned in the
  passport; a model swap must pass the eval with them. (#147)

## P2.3 — harness alignment

Tracked on the `P2.3 — harness alignment` milestone (epic #229, issues #230–#257),
worked in the order set in `docs/sprints/p2.3.md`. ai-hive is
harness-agnostic, but its harness axis is a list of names: every adapter folder is empty,
the list is copied by hand into each installer, several install paths are guesses marked
"verify", and nothing says what running an agent in one harness costs against another.
This milestone commits the House to twenty harnesses in two categories and makes each one
verifiable (`docs/harness-ecosystem.md`). The pro-code ten install the House's artifacts:
Claude Code, GitHub Copilot, Codex, Grok Build, Gemini CLI and Antigravity, Devin Desktop
(formerly Windsurf), Kiro, Cline, OpenCode and Goose. The low-code ten call its agents and
tools over MCP and A2A: Copilot Studio, Agentforce, Gemini Enterprise, ServiceNow AI
Agents, Amazon Quick Suite, UiPath Agent Builder, Workato Agent Studio, n8n, Zapier Agents
and Dify. Databricks Genie Code and Snowflake Cortex Code stay as data workspaces, and
each category has a watch list. Cost is compared in effective dollars per million input,
cached input and output tokens for a named model, beside each harness's native billing
unit and retail price.

- **The harness ecosystem (docs).** The two tens, the watch lists, what aligned means and
  the cost unit.
- **One harness registry (all hives).** One file every installer and page reads.
- **Capability and price matrix (skills-hive).** A dated, sourced row per harness, with
  its billing unit, retail price and effective rate per million tokens.
- **Conformance check (ci).** Install into a sandbox per pro-code harness, check every
  path, and fail on stale rows.
- **Align the pro-code ten.** One issue per harness, in three sprints by reach: verified
  row, fixed installers, MCP configuration, a full harness guide and a recorded run of
  Barry and Patricia.
- **Align the low-code ten.** A design note for the pattern, then one issue per platform
  in two sprints: verified row, a no-code guide and a recorded call to hosted Patricia
  over MCP, A2A or OpenAPI (`docs/low-code-alignment.md`).
- **Keep it current (docs).** Cost per reference task, a monthly check of prices,
  rankings and capabilities, and one index of the harness guides.

## P2.4 — AI observability

Tracked under epic #369, with no milestone yet, worked in the order set in
`docs/sprints/p2.4.md`. A person running agents needs to know which run, who owns them,
how they behave, what risks need attention, what they cost and whether accepted outcomes
improve. The House records most of the facts in separate files and none of it live. A new
observability-hive will own the signal and privacy contracts, the export pipeline and
read-only projections, and nothing else: every record keeps its owner
(`docs/observability.md`, accepted). It extends #142, #143 and #144 and the FinOps work
(#346) rather than repeating them.

- **Boundary and contract (docs, observability-hive).** The decision and the correlated
  signal and privacy contract. (#370: #374, #375)
- **Instrumentation and views.** Bounded local and OTLP export, ownership and lifecycle
  evidence, and health, performance and quality views. (#371: #376 to #378)
- **Security, quality and value evidence.** Warnings and who they go to, drift against
  change, and outcomes tied to cost. (#372: #379 to #381)
- **Backends, expertise and adoption.** Backend capability maps, the operator's skill and
  conformance on synthetic scenarios. (#373: #382 to #384)

## P3 — how to use AI

Proposed; not yet a milestone or issues. ai-hive becomes an expert in how to use AI and
passes that expertise on, for every model, harness and part of the craft
(`docs/factory-thesis.md`, "Obsessed with how to use AI"). Each item is an artifact a
person can read and an agent can run, with the evidence behind it and the date it was
last checked.

- **Model guides (knowledge-hive, agents-hive).** For each model the House runs: what it
  is good and bad at, context, caching, tool use and price, linked to its eval results.
- **Harness guides (skills-hive).** Grow Barry's harness references into a guide per
  harness: skills, rules, memory, sub-agents, hooks and MCP, and how to get the most from
  each. P2.3 delivers them for its twenty harnesses, indexed in `docs/harness-guides.md`.
- **Memory (knowledge-hive).** What an agent remembers, where, for how long and for whom;
  how memory is consolidated, corrected and forgotten; and how it stays inside its trust
  boundary. Builds on lessons in the passport (#147) and the sub-agent boundary (#130).
- **Knowledge graphs (knowledge-hive, mcp-hive).** Turn documents, records and decisions
  into a graph an agent can query with provenance, served over MCP, with guidance on when
  a graph beats retrieval over plain text.
- **A path to expertise (skills-hive).** A skill that teaches a person or a team to use AI
  well, from a first prompt to running governed agents, using the House's own artifacts as
  worked examples and explaining why each works.
- **Beyond developers (docs, plugins-hive).** Today the framework assumes someone who
  works in git and a terminal. Every person means a way in without either, through the
  interfaces in `docs/interface-independence.md`.
- **Keeping current (docs).** A recurring check of models, harnesses and standards, as
  `docs/frontier-ecosystem.md` did once, that flags each guide it makes stale.
- **Measuring expertise (knowledge-hive).** How a person or organization knows it is
  getting better at AI, starting from cost per accepted outcome (#142).

## Guardrails

Adopt the two standards the artifacts already ride (**MCP latest + A2A**) first; treat
payments as design-ahead-of-need. Let `workflows-hive` be the forcing function that proves
the runtime layer before spreading thin. A working product on durable execution teaches more
than eight hives at spec parity. No agent gains autonomy before its controls do: hosted
Barry ships with his passport, audit log and review queue, and hosted Patricia comes under
the same controls as they land. An agent's expertise belongs to the product, not to its
model: what it learns is kept where a model swap can't lose it. Advice about AI is held to
the same standard as code: it names its evidence and when it was checked, and stale
advice is fixed like a bug.
