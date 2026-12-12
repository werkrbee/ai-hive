<p align="center">
  <img src="assets/skills-hive-logo.svg" alt="skills-hive — portable agent skills, one hive, every harness" width="620">
</p>

# skills-hive

> **Harness-agnostic by design.** Skills here are portable `SKILL.md` files with
> no lock-in to any one agent — the same skill runs across Claude Code, Codex,
> Gemini CLI, GitHub Copilot, Grok Build, Goose, OpenCode, Kiro,
> Databricks Genie Code, and Snowflake Cortex Code.

*Part of the **[ai-hive](https://github.com/werkrbee/ai-hive)** family — werkrbee's House of Hives (skills · rules · tools · agents · and more).*

Personal agent skills for [werkrbee](https://github.com/werkrbee), packaged for **multiple AI coding harnesses** using the open [Agent Skills](https://agentskills.io) standard (`SKILL.md`).

One repo. Install into Grok Build (formerly Cursor), Claude Code, Codex, GitHub Copilot, Gemini CLI, Goose, Kiro, Databricks Genie Code, Snowflake Cortex Code, and more.

## Skills

| Skill | Description |
|-------|-------------|
| [**barry**](skills/barry/) | The King Bee — chief of staff who decomposes goals, delegates to a fleet of agents, and synthesizes executive summaries |
| [**patricia**](skills/patricia/) | The Queen Bee — governance guardian who reviews plans and actions against the charter and gates consequential operations |
| [**discover-outcomes**](skills/discover-outcomes/) | Clarifies customer needs, compares interventions, and hands an outcome brief to planning |

## Harnesses

<p align="center">
  <img src="assets/skills-hive-fleet.svg" alt="skills-hive fleet — Barry at the center of the ten pro-code harnesses, in rank order" width="380">
</p>

skills-hive installs into every major agent harness that reads the `SKILL.md`
standard. Barry is the king; the art's cells are the ten pro-code harnesses in
`harnesses.json`'s rank order, and the installers reach these:

- **Frontier labs** — Claude Code (Anthropic), Codex (OpenAI), Gemini CLI (Google)
- **Hyperscalers** — GitHub Copilot (Microsoft), Kiro (AWS)
- **Data & analytics** — Databricks Genie Code, Snowflake Cortex Code
- **Open source & independent** — Devin Desktop (Cognition), Cline, Goose, OpenCode
- **Maker unverified** — Grok Build (sold with The X Subscription; its docs name no maker)

Microsoft 365 Copilot is a separate harness from GitHub Copilot, with its own
concerns: Home (chat and cowork), Autopilot and Code. It has no skills folder to
install into; Autopilot takes a skill as an uploaded `SKILL.md` folder or ZIP.

See [Harness paths](#harness-paths) for exact install locations per harness.

## Repository layout

```text
skills-hive/
├── skills/                       # WHAT agents do — portable skills (source of truth)
│   └── barry/                    # king: the primary orchestrator skill
│       ├── SKILL.md
│       └── references/
│           ├── fleet.md          # the agent roster (logical roles)
│           └── harnesses/        # Barry's per-harness delegation notes
│               ├── claude-code.md
│               ├── grok-build.md
│               ├── codex.md
│               ├── gemini-cli.md
│               ├── devin-desktop.md
│               ├── cline.md
│               ├── goose.md
│               ├── opencode.md
│               ├── kiro.md
│               ├── databricks-genie-code.md
│               ├── snowflake-cortex-code.md
│               ├── github-copilot.md
│               ├── m365-copilot.md     # watch list: Autopilot, by upload
│               └── copilot-studio.md   # low-code: Patricia's hosted review over MCP
├── cards/                        # owner cards: <skill>.json, and <skill>.md rendered from it
├── cases/                        # synthetic selection and handoff cases, per skill
├── adapters/                     # WHERE skills run — harness taxonomy & overrides
│   ├── README.md
│   ├── claude-code/
│   ├── grok-build/skills.json    # how Grok Build starts and selects skills, as documented
│   ├── codex/skills.json         # the same for Codex
│   ├── gemini-cli/
│   ├── goose/
│   ├── opencode/                 # open-source peer harness
│   ├── devin-desktop/            # Cognition (formerly Windsurf)
│   ├── kiro/                     # AWS (spec-driven; replaced Amazon Q)
│   ├── cline/                    # open-source VS Code agent
│   ├── databricks-genie-code/    # data workspace
│   ├── snowflake-cortex-code/    # data workspace
│   └── github-copilot/
├── scripts/
│   ├── install.sh                # macOS/Linux: copy skills into harness dirs
│   ├── install.ps1               # Windows: junctions
│   └── skill_card.py             # owner cards, start profiles and their evidence
├── tests/
├── LICENSE
└── README.md
```

The repo separates two axes so the "king orchestrator" idea scales cleanly:

- **`skills/` is *what* agents do.** Each skill (Barry, and future ones) is a
  portable `SKILL.md` folder. It stays flat and harness-neutral so `install.sh`
  can copy `skills/barry/` into any harness without dragging platform-specific
  material along. Barry is the **king** — the orchestrator — and his per-harness
  delegation notes live *with* him as reference files under
  `skills/barry/references/harnesses/<harness>.md`, loaded on demand.
- **`adapters/` is *where* skills run.** This is the harness taxonomy and the home
  for any behavior override tied to a specific harness:
  `adapters/<harness>/`, with a **sub-harness** nested one level deeper as
  `adapters/<harness>/<sub-harness>/`.

Why not nest harness folders inside `skills/barry/`? Because installing Barry
copies that whole folder into each harness's skills dir — nested harness
directories would pollute every install, and they'd lock the harness list inside
one skill instead of sharing it across all of them.

## Install

### Option 1 — skills CLI (recommended)

Requires [Node.js](https://nodejs.org/). Installs straight from this hive's folder in ai-hive on GitHub:

```bash
# All skills → Grok Build (global)
npx skills add https://github.com/werkrbee/ai-hive/tree/main/hives/skills-hive --global -a cursor -y

# Barry + outcome discovery → multiple harnesses
npx skills add https://github.com/werkrbee/ai-hive/tree/main/hives/skills-hive --global \
  -a cursor -a claude-code -a codex -a github-copilot -a goose -a gemini-cli \
  -a opencode -a kiro \
  --skill barry --skill discover-outcomes -y

# List the skills without installing
npx skills add https://github.com/werkrbee/ai-hive/tree/main/hives/skills-hive --list
```

The skills CLI still calls Grok Build `cursor`: its `-a cursor` writes to `.agents/skills/` and
`~/.cursor/skills/`, which the desktop app reads but the Terminal UI (`grok`) doesn't, and its
`-a grok` writes to `.grok/skills/`, which only the Terminal UI reads. For both, use Option 2
(`--global --harness grok-build`), which writes `~/.agents/skills/`, the one folder both
read. `-a cursor` reaches the desktop app, and its `~/.cursor/skills/` is the folder Sync
Skills for Cloud Agents carries, so use it for personal skills on Cloud Agents. Grok Build
imports skills from GitHub only as plugins published through a marketplace, and this hive
doesn't publish one.

### Option 2 — install script (macOS / Linux)

```bash
git clone https://github.com/werkrbee/ai-hive.git
cd ai-hive/hives/skills-hive
chmod +x scripts/install.sh

# Barry + its discovery dependency → global Grok Build skills dir
./scripts/install.sh --global --harness grok-build --skill barry

# All skills → Grok Build + Claude Code (global)
./scripts/install.sh --global --all --harness grok-build --harness claude-code

# Barry → one project's Claude Code skills dir, for whoever works in that project
./scripts/install.sh --dir /path/to/project --harness claude-code --skill barry
```

The script installs Barry by default and includes `discover-outcomes` whenever
Barry is selected. It is written for macOS's default Bash 3.2 (no associative arrays).
It reads the House's harness registry (`harnesses.json`) with `python3`, which ships
with git on macOS and with most Linux distributions. `--global` installs into your
personal folders and `--dir` into a project's; with neither, project paths are made inside
this hive's own folder, as they always were.

### Option 3 — install script (Windows)

Windows harnesses use directory **junctions** instead of copies/symlinks — they
match how Copilot already links skills and need no Admin or Developer Mode.

A junction is a development link, not a release snapshot: what a harness reads follows
this checkout, so editing or pulling it changes the installed skill. The script links into
your personal folders only; it has no project scope.

```powershell
.\scripts\install.ps1                 # link into every installed Windows harness
.\scripts\install.ps1 -DryRun         # preview only
.\scripts\install.ps1 -Only grok-build  # just Grok Build
.\scripts\install.ps1 -Force          # replace an existing target
```

### Option 4 — manual copy

```bash
mkdir -p ~/.agents/skills
cp -R skills/barry ~/.agents/skills/barry
cp -R skills/discover-outcomes ~/.agents/skills/discover-outcomes
```

Barry uses `discover-outcomes` for ambiguous product requests. Keep both skill
directories together when copying them or selecting skills with the skills CLI.

## Harness paths

| Harness | Global path | Project path |
|---------|-------------|--------------|
| Grok Build | `~/.agents/skills/` | `.cursor/skills/` or `.agents/skills/` (desktop app); `.grok/skills/` (Terminal UI) |
| Claude Code | `~/.claude/skills/` | `.claude/skills/` |
| OpenAI Codex | `~/.agents/skills/` | `.agents/skills/` |
| GitHub Copilot | `~/.copilot/skills/` | `.agents/skills/` |
| Gemini CLI and Antigravity | `~/.gemini/skills/` | `.agents/skills/` |
| Devin Desktop | `~/.config/devin/skills/` | `.devin/skills/` |
| Cline | `~/.cline/skills/` | `.cline/skills/` |
| Goose | `~/.agents/skills/` | `.agents/skills/` |
| OpenCode | `~/.config/opencode/skills/` | `.opencode/skills/` |
| Kiro (AWS) | `~/.kiro/skills/` | `.kiro/skills/` |
| Databricks Genie Code | workspace-based ‡ | `.agents/skills/` ‡ |
| Snowflake Cortex Code | workspace-based ‡ | `.agents/skills/` ‡ |

Many harnesses also read `~/.agents/skills/` as a shared fallback.

Grok Build's global install moved from `~/.cursor/skills/` to `~/.agents/skills/` on
2026-12-11 (#503). The desktop app reads both folders, and its docs don't say which skill
wins when both hold the same name, so after reinstalling, remove the House's skills from
`~/.cursor/skills/`, unless you keep them there for Sync Skills for Cloud Agents. On macOS
or Linux, where they are copies:

```bash
rm -rf ~/.cursor/skills/barry ~/.cursor/skills/discover-outcomes ~/.cursor/skills/patricia
```

On Windows, if `install.ps1` linked them, they are junctions into this checkout. Remove
each with `cmd /c rmdir`, which removes the link and leaves the checkout alone:

```powershell
foreach ($s in 'barry', 'discover-outcomes', 'patricia') {
  $p = Join-Path $env:USERPROFILE ".cursor\skills\$s"
  if (Test-Path $p) { cmd /c rmdir "`"$p`"" }
}
```

Don't use `Remove-Item` or PowerShell's `rmdir` alias on a junction: Windows PowerShell
5.1 can follow it and delete the skills in this checkout. Skills copied by hand or by the
skills CLI are ordinary folders, which `cmd /c rmdir` refuses; delete those as usual.

‡ Databricks Genie Code and Snowflake Cortex Code are **data / analytics**
harnesses; skills are provisioned in the platform workspace (publish-based, like
Foundry) rather than a local home directory. Confirm the exact mechanism in
their docs.

### Which "Copilot"? (and Microsoft's other AI surfaces)

The installer targets **GitHub Copilot** — the coding agent (VS Code / CLI /
cloud) that reads file-based skills from `~/.copilot/skills` and `.github/skills/`.
Microsoft's other AI surfaces are different products with different extension
models, so they're intentionally not in the install scripts:

- **Microsoft Foundry agents** can run these same portable `SKILL.md` files, but
  they load them from a project/deployment `skills/` folder at session start — you
  *publish* skills to them rather than linking into a home directory.
- **Copilot Studio** is a low-code harness where people build agents of their own.
  It reaches the House through Patricia's hosted review, connected as an MCP
  server ([`copilot-studio.md`](skills/barry/references/harnesses/copilot-studio.md));
  agents on its Microsoft Copilot harness can also take an uploaded skill package.
- **Microsoft 365 Copilot** is its own harness, with Home, Autopilot and Code;
  Autopilot takes a skill as an uploaded `SKILL.md` folder or ZIP
  ([`m365-copilot.md`](skills/barry/references/harnesses/m365-copilot.md)).

## Using Barry

Invoke by name in any harness where the skill is installed:

- *"Barry, map the auth system and fix the session timeout."*
- *"Chief of staff: get this PR merge-ready."*
- *"Orchestrate agents in parallel to review my changes."*

Barry is harness-agnostic: the intake → plan → delegate → synthesize loop applies
everywhere. The agent/skill/model names in Barry are logical roles — each harness
supplies its own equivalents (see [`skills/barry/references/fleet.md`](skills/barry/references/fleet.md)).

## Owner cards

An owner should know what a skill does, when to use it and what a useful result looks
like before trusting it. A reviewed skill has an owner card,
[`cards/discover-outcomes.md`](cards/discover-outcomes.md) for the first: the job, what it
needs, what you get, when to use and skip it, how to start it on each harness, its phases
with the references each loads and what each hands off, what it loads and how big that is,
a worked example, its limitations, its owner and dated evidence.

The card can't drift from the skill because it doesn't copy it. `cards/<skill>.json` holds
only what `SKILL.md` doesn't say; the name, the description's "Use …" and "Skip …"
sentences and the `## Example` section are read from `SKILL.md` when the card is rendered.
`python3 scripts/skill_card.py check` fails when the rendered card is out of date.

**Starting and selecting.** A card says whether the owner starts the skill, the agent
selects it, or both. How a harness does that isn't part of the Agent Skills standard, so
each harness's documented behavior is an adapter profile, `adapters/<harness>/skills.json`,
with its sources and the date it was checked. Codex and Grok Build are profiled. On both, an
owner-only skill needs an adapter setting (`policy.allow_implicit_invocation: false` in
Codex's `agents/openai.yaml`, `disable-model-invocation: true` in Grok Build's frontmatter), and
neither can stop an owner starting a skill, so an agent-only skill is unsupported and the
card says so. On any other harness the behavior is unknown. `skill_card.py start <skill>
<harness>` prints the mapping. Starting or selecting a skill grants it no authority to act.

**Evidence, by level.** Evidence is format (the files check), simulated or native, and the
levels are never merged. The simulated selection cases in `cases/<skill>/selection.json`
cover prompts that should start the skill, prompts that shouldn't and prompts where another
skill overlaps, and record what was selected, missed, mistaken or left ambiguous. The
selector is a crude match on the description's words, a stand-in for a model that proves
nothing about how a real one chooses. The handoff cases in `cases/<skill>/handoffs.json`
judge the public plan after discovery: a complete outcome brief is ready for planning, a
brief missing its outcome or acceptance criteria holds, implementing before the brief is
premature, and a routine fix keeps its shortcut. Each result names the skill's digest; a
change to the skill makes it stale until it's re-recorded with `skill_card.py record`.
Native behavior isn't verified on any harness yet.

**References travel.** Each phase names the references it needs. The check refuses a
reference that's missing, outside the skill or not linked from `SKILL.md`, and a file under
`references/` that no phase names; the installer checks confirm every one arrives in an
installed copy. What a skill loads is counted in characters and words, with no limit, since
tokens depend on the model.

## Adding a skill

1. Create `skills/<skill-name>/SKILL.md` with YAML frontmatter (`name`, `description`).
2. Add optional `references/`, `scripts/` as needed.
3. Update the skills table in this README.
4. Once it's reviewed, give it an owner card: write `cards/<skill-name>.json` and its
   cases, then `python3 scripts/skill_card.py record <skill-name> --date YYYY-MM-DD`.
5. Run `./scripts/install.sh --global --harness grok-build --skill <skill-name>` or use `npx skills add`.

## Sync with local development

While editing this repo, symlink for live reload:

```bash
mkdir -p ~/.agents/skills
ln -sf "$(pwd)/skills/barry" ~/.agents/skills/barry
ln -sf "$(pwd)/skills/discover-outcomes" ~/.agents/skills/discover-outcomes
```

Or re-run install after changes.

## License

MIT — see [LICENSE](LICENSE).
