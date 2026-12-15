<p align="center">
  <img src="assets/projects-hive-logo.svg" alt="projects-hive — scaffold an initiative with the hives assembled" width="620">
</p>

# projects-hive

> **One command, a whole initiative.** Scaffolds a ready-to-work project
> workspace and assembles the House of Hives into it — skills, rules, tools, and
> agents, wired and ready.

*Part of the **[ai-hive](https://github.com/werkrbee/ai-hive)** family — werkrbee's House of Hives (skills · rules · tools · agents · and more).*

The **containers** layer of the House of Hives — *where it all comes together per
initiative*. A **scaffold** is a project template plus a manifest naming which
[plugins-hive](https://github.com/werkrbee/ai-hive/tree/main/hives/plugins-hive) pack to install. Running
it creates the project from the template, then fans the pack out to the hives it
names — so a new initiative starts fully equipped.

## Scaffolds

| Scaffold | What it stands up |
|----------|-------------------|
| [**werkrbee-initiative**](scaffolds/werkrbee-initiative/scaffold.json) | A working initiative wired to the `werkrbee-core` pack — Barry + Patricia, the Queen Bee's Charter, core tools, and the review fleet, plus a starter README and `docs/` |

A scaffold is a small `scaffold.json` plus a `template/` directory:

```json
{
  "name": "werkrbee-initiative",
  "pack": "werkrbee-core",
  "harnesses": ["claude-code", "grok-build", "github-copilot"]
}
```

## Repository layout

```text
projects-hive/
├── scaffolds/
│   └── werkrbee-initiative/
│       ├── scaffold.json         # which pack to assemble
│       └── template/             # files copied into the new project ({{PROJECT_NAME}}, …)
├── scripts/
│   └── init.py                   # scaffold a project + invoke plugins-hive
├── tests/
│   └── test_init.py              # a scaffold installs into the project, never the home folder
├── LICENSE
└── README.md
```

Like plugins-hive, projects-hive has **no `adapters/` tree** — it composes rather
than holding harness-specific artifacts.

## Use

```bash
git clone https://github.com/werkrbee/ai-hive.git
cd ai-hive/hives/projects-hive

# Preview
python3 scripts/init.py --name "Payments Revamp" --dry-run

# Create the initiative (default: ~/Projects/payments-revamp), without its pack until a
# person approves it
python3 scripts/init.py --name "Payments Revamp"

# Somewhere specific, from a chosen scaffold, installing the pack an approval names
python3 scripts/init.py werkrbee-initiative --name "Q3 Migration" --dir ~/Projects/q3 \
  --harness claude-code --use "Q3 migration work" --audience proj_q3
```

**Guardrail.** Initiatives default to `~/Projects/<slug>` — never the current
directory — and `init.py` refuses to scaffold into a path inside any `*-hive`
repo or a `hives/` tree (which would mix project files into the hives). Pass `--force` only if
you really mean to.

`init.py`:

1. Copies the scaffold's `template/` into the new project, substituting
   `{{PROJECT_NAME}}`, `{{PROJECT_SLUG}}`, and `{{DESCRIPTION}}`.
2. Calls `plugins-hive` to install the pack at project scope: **skills, rules, tools and
   agents** go into the new project, for the harness the approval names, and nothing into
   your home folder. The pack's skills land in that harness's project folder, such as
   `.claude/skills/` for Claude Code, never in personal folders like `~/.claude/skills/`.
   A project install writes only a package a person approved for that use, audience and
   harness, so pass the approval with `--harness`, `--use` and `--audience`. Without them
   the project is created without its pack, and `init.py` prints the install command to
   run once a person has approved it (plugins-hive's README, "Approving a package: the
   owner's guide").

With `--dry-run`, `init.py` writes nothing in the new project's place or your home folder:
it plans against a temporary copy of the template, which it then removes. It shows the
files it would create and the pack's plan for the new project: what each component is,
where it would be written, and what each of the pack's harnesses would enforce as its files
carry it. A project install can be approved only for a harness that carries every
component. With an approval named, the dry run is plugins-hive's own dry run for that
harness, including the approval check.

Once the pack is installed, the result is a project with `AGENTS.md`/`CLAUDE.md` (the
charter), MCP configs, the review agents, a `knowledge/` directory to keep its state, and
Barry + Patricia available, ready to open in the harness the approval names.
`werkrbee-core`, the scaffold's pack, can be approved for Claude Code. Grok Build and GitHub
Copilot stay held, because their agent files don't carry the review agents' tool limits as
written (#528).

## Getting the hives

projects-hive calls plugins-hive, which calls the hives its pack names. All of them live in
the [ai-hive](https://github.com/werkrbee/ai-hive) monorepo under `hives/`, so one clone
gets them all. Pass `--hives-dir` if your hives live somewhere else.

## Adding a scaffold

1. Create `scaffolds/<name>/scaffold.json` (`pack`, `harnesses`) and a `template/`.
2. Use `{{PROJECT_NAME}}` / `{{PROJECT_SLUG}}` / `{{DESCRIPTION}}` in template files.
3. Run `python3 scripts/init.py <name> --name "My Project"`.

## License

MIT — see [LICENSE](LICENSE).
