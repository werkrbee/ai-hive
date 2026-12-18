# Contributing to ai-hive

ai-hive is werkrbee's harness-agnostic factory for AI agent products. Contributions are
welcome — code, hives, docs, and evals.

## Ground rules

- **Harness-agnostic.** Nothing locks to one agent, model, or vendor. Ride the open standards
  (`SKILL.md`, `AGENTS.md`, MCP, A2A).
- **Two axes.** `<thing>/` is the portable source of truth; `adapters/<harness>/` is where it
  runs. Keep them separate.
- **Docs voice.** Plain prose, sentence case, minimal bullets. Match the existing docs.

## Workflow

1. Find or open an issue; keep changes scoped to it.
2. Branch from `main`: `feat/…`, `fix/…`, `refactor/…`, `docs/…` (one issue per branch).
3. Make the change; run the checks in `.github/workflows/ci.yml` locally until green.
4. Commit with **Conventional Commits** (`type(scope): summary`) referencing the issue.
5. Open a PR using the template. CI must pass and a Charter review must pass before merge.
6. Squash-merge. Releases are automated from Conventional Commits — don't bump versions by hand.

Workflows pin each action by its full commit SHA, with the version in a comment on the same
line, so an action can't change under us. Dependabot (`.github/dependabot.yml`) checks those
pins weekly and opens a `ci:` pull request when an action has a newer release. Its pull
requests go through the same gates as any other: green CI, a Patricia review, and a merge by
a maintainer. Nothing merges on its own.

The architecture diagram, `assets/architecture.svg`, is drawn by `scripts/architecture.py`;
edit the script, not the SVG, and run it to redraw. CI fails when the repo has a hive,
harness or Azure resource the diagram doesn't account for, or when the SVG is out of date.
The release PR stamps the new version into it. Before merging a release PR, check that the
diagram's words still hold for what the changelog says is shipping; if they don't, fix the
script in its own PR first.

## Harness rows

`harnesses.json` is the harness registry: every harness, its install paths and, for each
one in the pro-code and low-code tens, a row saying what works in it and what it costs
(`docs/harness-ecosystem.md`). CI holds the registry to two checks, and both name what to
fix.

The conformance check, in `scripts/check-installers.sh`, installs the House for each
harness into a sandbox and fails when a pro-code harness in the ten has a file missing
from where its row says it lands. Either the installer or the row is wrong. If the
harness has moved a path, confirm the new one in the vendor's docs, change the path in
`harnesses.json`, and update the capability's source and date. If the installer is wrong,
fix it; installers read their paths from the registry, so they shouldn't need a path of
their own. A harness outside the tens is only reported.

A row's cost and every model's list price go stale 30 days after they were checked, and a
row's capabilities 30 days after the oldest of them was. A model on a launch price records
the price's last day as `until`, and the price after it as `then`; it goes stale the day
after `until`, however recently it was checked. Once any of these dates is stale, `python3 scripts/harnesses.py
check` fails and says whether a price or the capabilities went stale, and where. A stale
model price names the rows that quote it. Re-verify each stale field against the
vendor's own docs or price page. When a launch price has ended, record the new price and
drop `until` and `then`. Change what has changed, set its source to the page you
read and its date to today, and run `python3 scripts/harnesses.py matrix` to redraw
`docs/harness-matrix.md` and `docs/harness-guides.md`, the index of harness guides. A
field you can't confirm goes back to unknown; it isn't re-dated without being re-read.

Prices and capabilities are listed a week before they go stale. `python3
scripts/harnesses.py due --within 7` lists each price, and each row's capabilities, with
the due date and the pages to read again, and a daily workflow
(`.github/workflows/price-due.yml`) opens one issue, "Prices and capabilities due for
re-verification", or updates the open one, with that list. The workflow never changes the
repo. Re-verification stays a reviewed PR that reads each page again; close the issue once
its dates are recorded. The ranking, the watch lists and the capabilities are checked monthly too, as
`docs/harness-ecosystem.md`, "Keeping it current", sets out.

A row becomes verified in its harness's alignment issue. Every field is checked against
the vendor's docs, none is left unknown, and for a pro-code harness Barry and Patricia
are each run once in the real harness. Record each run under the row's `runs`: the agent,
date, harness version, model, the command, the input, cache-write, cached and output
tokens, the cost as the harness reports it, and the result. Claude Code's row is the
example. A low-code harness instead calls Patricia once from an agent built in the
platform, and its run records her as the agent, the date, the platform's version (null
where it shows none), the binding (`mcp`, `a2a` or `openapi`), the auth route (`app` or
`delegated`), the platform's units (amount, unit, basis `reported`, `estimated` or
`not-reported`, and the usage report or rates they come from), the platform's input,
cache-write, cached and output tokens, each null where it doesn't report them and never
zero, the House's tokens and dollars from her ledger entry (with its `taskId` where it has
one), the cost and the result (`docs/low-code-alignment.md`, "Units consumed"). `check`
refuses a verified row that falls short of any of these.

## Using a coding agent

`AGENTS.md` carries the repo's context for any coding agent that reads the open standard.
Each harness adapter adds only what is specific to its harness.

This repo is set up for Claude Code: `CLAUDE.md` imports `AGENTS.md`, `.claude/commands/`
provides `/sprint-plan`, `/next`, `/work`, `/ship`, `/release`, and `.claude/agents/` has the
Barry (orchestrator) and Patricia (reviewer) subagents. You don't need Claude Code to
contribute — it's one supported path.

## Don't commit

`.DS_Store`, `node_modules/`, secrets, `.env`. See `.gitignore`.

### Installer registry fields

The `mcp` surface records `format`, project/global paths, and for JSON configs,
`keys` and `env` by scope. A null environment reference leaves secret headers for
the person to fill in; `%s` marks an environment variable name. TOML/YAML targets
set `snippet: true`: the installer prints snippets at either scope, as before.
`default_order` keeps MCP's default target selection stable. Windows skills use
`windows_order` to preserve their existing auto-detected target set and order,
and `windows_aliases` for deprecated short labels. A harness is detected by its
skills folder's parent, or by `windows_detect`, a folder under `~/`, when that
folder is shared with other harnesses (Grok Build installs to `~/.agents/skills`
but is detected by `~/.cursor`). Rules use
`windows_default_order` for their default target selection. Paths remain shared
with the other installers; PowerShell expands `~` under `USERPROFILE`.

A renamed harness keeps working under its old id. `former_ids` lists the ids it had
before a rename (Grok Build's is `cursor`), written like an id. The skills, rules, MCP and
agents installers accept one, say what it is now, and install as for the current id, so
existing scripts and setups keep working. Bash matches names exactly; PowerShell ignores
case, as it does for current ids.
`python3 scripts/harnesses.py resolve NAME` prints the current id. The plugin pack
checker refuses a former id with the current one named, because what a pack names is a
reviewed edit and a rename renews no approval. `formerly` is the old display name, which
the generated matrix and guides index show after the current one.
