<p align="center">
  <img src="assets/plugins-hive-logo.svg" alt="plugins-hive — bundle skills, rules, tools, and agents in one install" width="620">
</p>

# plugins-hive

> **One pack, every hive.** Bundle **skills + rules + tools + agents**, a product's
> **knowledge** and its **workflows** into a single installable pack. One command fans
> out to each hive's installer, so the whole House ships together.

*Part of the **[ai-hive](https://github.com/werkrbee/ai-hive)** family — werkrbee's House of Hives (skills · rules · tools · agents · and more).*

The **composition** layer of the House of Hives. The four core hives
([skills](https://github.com/werkrbee/ai-hive/tree/main/hives/skills-hive),
[rules](https://github.com/werkrbee/ai-hive/tree/main/hives/rules-hive),
[mcp](https://github.com/werkrbee/ai-hive/tree/main/hives/mcp-hive),
[agents](https://github.com/werkrbee/ai-hive/tree/main/hives/agents-hive)) are independently useful — but
most of the time you want a curated set of all of them at once. A pack can also start
the product's `knowledge/` directory from
[knowledge-hive](https://github.com/werkrbee/ai-hive/tree/main/hives/knowledge-hive)'s
template and place
[workflows-hive](https://github.com/werkrbee/ai-hive/tree/main/hives/workflows-hive)
plans in it. A **pack** is that curated set, and this installer wires the House together
in one shot.

## Packs

| Pack | What it bundles |
|------|-----------------|
| [**werkrbee-core**](packs/werkrbee-core/pack.json) | Barry + Patricia + discover-outcomes (skills), the Queen Bee's Charter (rules), filesystem/git/fetch (tools), the review fleet — explore, code-review, security-review, charter-review (agents), and a `knowledge/` directory started from the template (knowledge) |

A pack is a small `pack.json` manifest naming which artifacts from each hive to
install, and for which harnesses. `knowledge` is true to start the product's
`knowledge/`, and `workflows` names plans to place:

```json
{
  "name": "werkrbee-core",
  "description": "The core werkrbee pack — …",
  "version": "1.0.0",
  "harnesses": ["claude-code", "cursor", "github-copilot"],
  "skills": ["barry", "patricia", "discover-outcomes"],
  "rules": ["queen-charter"],
  "mcp": ["filesystem", "git", "fetch"],
  "agents": ["explore", "code-review", "security-review", "charter-review"],
  "knowledge": true
}
```

`werkrbee-core` names no workflows. The plans in workflows-hive today are its demos, and a
product writes its own; a pack for a product line that shares plans would name them.

## Repository layout

```text
plugins-hive/
├── packs/
│   └── werkrbee-core/pack.json   # a curated bundle across the hives
├── schema/pack.schema.json       # every field a pack can have, and nothing else
├── tests/                        # the checker, and installing a pack into a product
├── scripts/
│   ├── check_pack.py             # the one checker: schema, and every name a pack uses
│   └── install.py                # check, then fan out one pack to every hive's installer
├── LICENSE
└── README.md
```

Unlike the hives it composes, plugins-hive has **no `adapters/` tree** — it holds no
harness-specific artifacts of its own. It *composes* the hives, which each carry
their own harness support. (Fewer patterns forced where they don't fit.)

## Install

The installer resolves the sibling hives and calls each hive's own installer.
It looks for the hives in `./hives/` first, then beside
plugins-hive; override with `--hives-dir`.

```bash
git clone https://github.com/werkrbee/ai-hive.git
cd ai-hive/hives/plugins-hive

# See exactly what will run, no changes made
python3 scripts/install.py werkrbee-core --dry-run --dir /path/to/project

# Install the whole pack into a project (rules/tools/agents) + globally (skills)
python3 scripts/install.py werkrbee-core --dir /path/to/project

# If the hives live elsewhere
python3 scripts/install.py werkrbee-core --dir /path/to/project --hives-dir ~/src/ai-hive/hives
```

One run installs, for each harness in the pack:

- **skills** → global skills dirs (`~/.claude/skills`, …)
- **rules** → the project's instruction files (`CLAUDE.md`, `.cursor/rules/…`, …)
- **mcp** → the project's MCP configs (`.mcp.json`, `.cursor/mcp.json`, …)
- **agents** → the project's agent files (`.claude/agents/…`, `.github/agents/…`, …)
- **knowledge** → the project's `knowledge/`, copied from the template only if the
  project has none
- **workflows** → the project's `workflows/<name>/workflow.json`, each placed only if the
  project doesn't have it

Skills install globally (they're reusable capabilities); rules, tools, agents, knowledge
and workflows install into the target project — matching how each hive is normally
scoped. Knowledge and workflows don't depend on a harness, and an install never
overwrites a product's own state, logs or plans.

## Getting the hives

Every hive lives in the [ai-hive](https://github.com/werkrbee/ai-hive) monorepo,
beside this one under `hives/`, so one clone gets them all. The hives' former standalone
repos are archived. If your hives live somewhere else, pass that directory with
`--hives-dir`.

## Adding a pack

1. Create `packs/<name>/pack.json` against
   [`schema/pack.schema.json`](schema/pack.schema.json): `name` (its directory),
   `description`, `version` and `harnesses`, and any of `skills`, `rules`, `mcp`, `agents`,
   `workflows` (arrays of artifact names) and `knowledge` (true or false). The schema
   allows no other field; a new one is added to the schema first, with whoever owns it.
2. Check it: `python3 scripts/check_pack.py <name>`. It checks the schema, and that every
   skill, ruleset, MCP server, persona and plan the pack names exists in its hive and every
   harness is in `harnesses.json`. CI runs it on every pack.
3. Update the packs table above.
4. Install it: `python3 scripts/install.py <name> --dir /path/to/project`.

`check_pack.py` is the one checker. `install.py` runs it before calling any hive's
installer, so a pack it refuses changes nothing in the product. A pass means the pack's
internal structure is valid, and that's all: it isn't conformance with the Agent Plugins
format, evidence of how a client behaves, a decision about where the pack may be installed,
or an approval. Whether a skill's own references are complete is the skill's check
(skills-hive's `skill_card.py`), which this one doesn't repeat.

## License

MIT — see [LICENSE](LICENSE).
