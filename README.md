<p align="center">
  <img src="assets/ai-hive-overview.svg" alt="the ai-hive — a hive of hives, orchestrated by Barry" width="640">
</p>

# ai-hive

> **The House of Hives.** A family of portable, versioned hives for
> [werkrbee](https://github.com/werkrbee)'s reusable AI artifacts — each built on
> an open standard, harness-agnostic, and installable across every major agent
> harness. Barry, the chief-of-staff orchestrator, is the king at the center.

`ai-hive` is the **House**. Each hive lives under `hives/` as a self-contained
directory with its own installer; the top level explains how they fit together and
defines the shared conventions every hive follows. Think of it as the entry hall of
the House of Agents — each room (hive) furnishes one layer of an agent system.

## Vision and mission

**Vision.** Every person and every organization on the planet is the world's best user of
AI, and an expert at it.

**Mission.** ai-hive is the AI agent development framework that gets them there. It is
obsessed with how to use AI: every model, every harness and every part of the craft, from
prompts, context and tools to memory, knowledge graphs, evaluation, cost and governance.
It turns what works into portable artifacts anyone can install, and explains why it works,
so the people who use it become experts rather than depend on one. Write-up:
[`docs/factory-thesis.md`](docs/factory-thesis.md#vision-and-mission).

**How: build the factory, then the product.** werkrbee is a bet on building the
**factory**, not one-off products. Instead of prompting an agent, shipping one app, and
starting over from zero, ai-hive builds the reusable layer that *stamps out* agent
products — so every next product ships faster and stronger. In Allie K. Miller's framing,
we invest in the factory behind the task, not the task itself.

- **Primitives** → open standards (`SKILL.md`, `AGENTS.md`, MCP) + connectors + reusable skills/rules/agents.
- **The factory** → the House of Hives (the two-axis pattern, `plugins-hive` packs, `projects-hive` scaffolds).
- **Products** → `lineup` today; each future product cheaper and stronger than the last.

**Objective:** be a *harness-agnostic factory for AI-agent products* — a portable,
standard-backed set of layers that lets a small team with agency assemble and ship new
agent products on any harness, each faster than the last. Success isn't any one product;
it's the **slope** — the marginal cost of the next product trending toward zero.

**Defensive co-scaling.** The factory builds the agents' control systems at the same pace
as the agents, because the more an agent does on its own, the stronger its boundaries
must be. The plan, not yet built, is that every agent carries a passport stating what it
may and may not do. Four controls hold it there: a trust evaluation that catches drift, a
tamper-evident log of what the agent did and didn't do, rollback to an earlier version or
state, and a human review queue, because accountability sits with a human at the top.
Sub-agents and clones will only narrow their parent's passport.
Write-up: [`docs/factory-thesis.md`](docs/factory-thesis.md#defensive-co-scaling-the-controls-grow-with-the-agents);
plan: the `P2.1 — assurance loop` milestone in [`ROADMAP.md`](ROADMAP.md).

**`lineup` is our Basecamp.** Just as Ruby on Rails was hardened by building a real
product (Basecamp) on it, `lineup` is the first real product we run through the factory
to prove it works — its job is to stress-test the hives against live data, real
connectors, and real governance, so every gap it finds improves the factory, not just
the app. Full write-up: [`docs/factory-thesis.md`](docs/factory-thesis.md).

**Interface independence.** The factory produces capabilities; a delivery principle for
*any* product built on the hives is that those capabilities shouldn't be bound to one
interface. A dashboard is one client; the enduring product is the service that understands
goals, coordinates work, protects budgets, and delivers results — reachable interchangeably
via dashboard, chat, voice, or another agent (API + MCP in front; durable execution,
replaceable workers, and human-controlled budgets behind). werkrbee/lineup is the worked
example. Architecture direction: [`docs/interface-independence.md`](docs/interface-independence.md).

## Who reigns over what

<p align="center">
  <img src="assets/two-thrones.svg" alt="Two thrones: Patricia over governance, Barry over execution" width="600">
</p>

The colony is ruled by two sovereigns with a clean separation of powers:

- **Patricia, the Queen Bee — governance.** Like a queen's pheromones regulate the
  hive, Patricia sets the always-on *law* every agent inherits. Her domain is
  [`rules-hive`](hives/rules-hive) and the **Queen Bee's
  Charter** (`AGENTS.md`): identity, safety, human-in-the-loop, and the rules of
  the house. She legislates.
- **Barry, the King Bee — execution.** Barry takes the Queen's law as given and
  *runs operations*: decomposing goals, delegating to the fleet, synthesizing
  results. His domain is [`skills-hive`](hives/skills-hive)
  and orchestration (`SKILL.md`). He executes.

Everything else is the colony they co-reign over: **the harnesses** are the worker
bees, **mcp-hive** is their foraging (tools), **knowledge-hive** is the stored
comb (memory), and **ai-hive** is the colony itself. Patricia governs; Barry acts;
the humans still own the house.

## The layered model

An agent system is a stack of reusable artifacts. Each layer has exactly one
portable artifact worth versioning — and that's what earns a hive:

| Layer | Hive | Artifact / standard | Status |
|-------|------|---------------------|--------|
| State | [`knowledge-hive`](hives/knowledge-hive) | `STATE.md`, memory, results and usage ledgers | ✅ **built** |
| Instructions | [`rules-hive`](hives/rules-hive) | `AGENTS.md`, `CLAUDE.md` | ✅ **built** |
| Capabilities | [`skills-hive`](hives/skills-hive) | `SKILL.md` | ✅ **built** |
| Tools | [`mcp-hive`](hives/mcp-hive) | MCP server configs | ✅ **built** |
| Actors | [`agents-hive`](hives/agents-hive) | subagent / persona defs | ✅ **built** |
| Orchestration | [`workflows-hive`](hives/workflows-hive) | durable workflow plans, designed around MCP Tasks | ✅ **built** |
| Observability | [`observability-hive`](hives/observability-hive) | signal contract on OpenTelemetry and W3C Trace Context, opt-in | 🚧 **contract** |

**Composition & delivery** (not layers, but how the above ship together):

| Role | Hive | Purpose |
|------|------|---------|
| Bundles | [`plugins-hive`](hives/plugins-hive) ✅ | package skills + rules + tools + agents into installable packs |
| Containers | [`projects-hive`](hives/projects-hive) ✅ | scaffolds & workspace templates that assemble hives per initiative |

Prompts, evals, and hooks intentionally **fold into the cells above** rather than
standing alone — prompts live inside skills, evals ship beside the skill/agent
they test, and hooks are per-harness config.

<p align="center">
  <img src="assets/architecture.svg" alt="ai-hive architecture: humans, Patricia and Barry over the six artifact hives, composed by plugins-hive and projects-hive into products on every harness, with the assurance loop, the opt-in observability-hive and the Azure hosting" width="900">
</p>

The architecture diagram is drawn from the repo by `scripts/architecture.py`, which reads
the hives, harnesses and Azure resources it shows, and CI fails when it's out of date. Each
release stamps its version into it.

## What earns a hive

A category becomes a hive only when its artifact passes two tests:

1. **Portable** — reusable across projects *and* across harnesses, not tied to one tool.
2. **Standard-backed** — there's an open convention (`SKILL.md`, `AGENTS.md`, MCP)
   so the collection doesn't fragment.

That's why `skills-hive`, `rules-hive`, and `mcp-hive` are clear yeses — each has
a real standard — and `workflows-hive` is designed around MCP Tasks. `knowledge-hive` is
the exception: no cross-harness standard for operational state exists yet, so it
defines its own format in plain Markdown and JSONL that any harness can read.
Categories without one (models, datasets, raw prompts) are better as config *inside*
projects than as hives of their own.

## The hives

### 🐝 skills-hive — *capabilities* ✅

Portable `SKILL.md` skills, installable into every major harness. Home of
**Barry** (the King Bee, orchestrator) and **Patricia** (the Queen Bee, governance
guardian), and the two-axis pattern the other hives copy.
→ [`hives/skills-hive`](hives/skills-hive)

### rules-hive — *instructions* ✅

Always-on guardrails as portable `AGENTS.md` / `CLAUDE.md` files — Patricia's
domain, home of the **Queen Bee's Charter**. The most portable sibling to skills,
since `AGENTS.md` is a cross-harness standard.
→ [`hives/rules-hive`](hives/rules-hive)

### mcp-hive — *tools* ✅

A registry of MCP server configs — where agents actually act. Merges into every
harness's MCP config from one source of truth.
→ [`hives/mcp-hive`](hives/mcp-hive)

### agents-hive — *actors* ✅

Subagent and persona definitions — Barry's fleet (explore, code-review,
security-review) and Patricia's `charter-review`, as durable artifacts. Agent
formats vary by harness, so each persona is rendered per harness. It also holds the
execution contracts, Barry's and Patricia's A2A Agent Cards, and the reference A2A server
that werkrbee runs on Azure as hosted Patricia, for werkrbee products only.
→ [`hives/agents-hive`](hives/agents-hive)

### workflows-hive — *orchestration* ✅

Durable, resumable multi-step workflows. Barry is the runtime version of this;
`workflows-hive` is the saved version. A workflow is a portable plan that checkpoints
after every step, so it survives a restart and resumes where it stopped. MCP Tasks is
the interface, and a reference engine runs plans today; the MCP Tasks server comes next.
→ [`hives/workflows-hive`](hives/workflows-hive)

### knowledge-hive — *state* ✅

What a product knows about itself between sessions: a current `STATE.md`, one memory
file per durable fact, and append-only results and usage ledgers. It standardizes the
status and memory files products used to hand-roll, with templates, a worked lineup
example and a validator.
→ [`hives/knowledge-hive`](hives/knowledge-hive)

### observability-hive — *observability* 🚧

Evidence about the agents, read together: which run, who owns them, how they behave,
what risks need attention, what they cost and whether accepted outcomes improve. It holds
one signal contract every producer and reader uses, content-free by default and pinned
to OpenTelemetry's GenAI conventions and W3C Trace Context. It owns no record: passports,
run records, the ledger and the audit log stay with their hives. Opt-in; with it off,
nothing changes. The contract is built; export and views come next
(`docs/observability.md`).
→ [`hives/observability-hive`](hives/observability-hive)

### plugins-hive & projects-hive — *composition*

**`plugins-hive`** ✅ bundles the others into installable packs — one `pack.json`
and one command fans out to the hives it names (its `werkrbee-core` pack ships Barry,
Patricia, the Charter, core tools, the review fleet, and a `knowledge/` directory
together).
→ [`hives/plugins-hive`](hives/plugins-hive)

**`projects-hive`** ✅ holds scaffolds that assemble the right hives for a given
initiative — `init.py --name "…"` stands up a workspace and, once a person approves its
pack for that project, calls plugins-hive to wire in the House.
→ [`hives/projects-hive`](hives/projects-hive)

## Shared conventions

Every hive in the House follows the same pattern (see `skills-hive` for the
reference implementation):

- **Harness-agnostic by design** — artifacts are portable; nothing is locked to one agent.
- **Two axes** — a `<thing>/` tree for *what* the artifact is (portable source of
  truth) and an `adapters/<harness>/` tree for *where* it runs (harness taxonomy
  and overrides). Sub-harnesses nest one level deeper
  (`adapters/<harness>/<sub-harness>/`).
- **Product-name directories** in kebab-case (`claude-code`, `github-copilot`,
  `databricks-genie-code`).
- **Cross-platform install** — a Bash-3.2-safe `install.sh` (it reads the harness
  registry with `python3`) and a Windows
  `install.ps1` (junctions + settings) fan the artifacts into each harness.
- **Naming** — `<thing>-hive`, all under the `werkrbee` org.

## Setup

ai-hive is a monorepo: all eight hives live under `hives/` as plain directories, so a
normal clone gives you the whole House.

```bash
git clone https://github.com/werkrbee/ai-hive.git
cd ai-hive
```

With every hive under `hives/`, plugins-hive and projects-hive resolve their siblings
automatically — from `hives/projects-hive` you can run
`python3 scripts/init.py --name "New Initiative"` to create one, and its pack installs into
it once a person has approved it for that project (projects-hive's README). Each hive's own
installer under `scripts/` still installs that hive on its own.

The hives were previously separate repositories pulled in as git submodules. They were
consolidated here at the commits ai-hive had pinned, and the old repositories
(`github.com/werkrbee/<name>-hive`) are archived read-only: they keep each hive's
history before the move, point back here, and take no changes. Develop every hive in
this repository.

Building a product on the House? [`docs/product-adoption.md`](docs/product-adoption.md)
covers pinning this repo at a release, installing from the pin, Barry and Patricia's
roles in a product, the execution contracts and Agent Cards, and calling hosted Patricia.
To choose where the product's agents run, [`docs/harness-guides.md`](docs/harness-guides.md)
lists the twenty harnesses the House aligns with, each with its guide, what works in it,
what it costs and the runs recorded in it.

## Roadmap

1. ✅ **skills-hive** — shipped.
2. ✅ **rules-hive** — shipped (`AGENTS.md` guardrails; the Queen Bee's Charter).
3. ✅ **mcp-hive** — shipped (tool/connector registry).
4. ✅ **agents-hive** — shipped (Barry's fleet + Patricia's review agents).
5. ✅ **plugins-hive** — shipped (bundle the four core hives into one installable pack).
6. ✅ **projects-hive** — shipped (scaffold an initiative with the whole House assembled).
7. ✅ **workflows-hive** — shipped in P0 (durable, resumable workflows and a reference engine).
8. ✅ **knowledge-hive** — shipped in P1 (operational state, results and the usage ledger).

Eight hives are built under one ai-hive roof, ruled by Barry and Patricia. What comes
next, by priority, is in [`ROADMAP.md`](ROADMAP.md).

## License

MIT.
