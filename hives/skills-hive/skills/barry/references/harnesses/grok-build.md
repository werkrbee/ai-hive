# Barry on Grok Build

Every surface the House installs into Grok Build, where Grok Build reads it, and what is
specific to this harness. Checked against Grok Build's docs (docs.grok.com/build) on
2026-12-11. The registry row in `harnesses.json` is the source of truth for paths; this
guide explains them.

Grok Build (formerly Cursor) runs as the desktop app (the Agents Window), as the Terminal
UI (`grok`), and as Cloud Agents, which work in their own VMs and open pull requests. The
desktop app and Cloud Agents read the project's `.cursor/` folder; Cloud Agents don't see
your home directory. The Terminal UI also reads `.grok/`, with its settings in
`~/.grok/config.toml`. The installers write to Grok Build's own `.cursor/` folders, except
personal skills, which go to the shared `~/.agents/skills/` so both the desktop app and the
Terminal UI read them.

**Rules.** Project rules are `.mdc` files in `.cursor/rules/`, each with frontmatter that
says when it applies: `alwaysApply: true` for every request, `globs` for matching files,
or a `description` the agent uses to decide. A plain `.md` file there is ignored. Grok Build
also reads `AGENTS.md`, and keeps User Rules (in settings) and Team Rules (in the
dashboard) outside the repository. The rules installer writes the Charter to
`.cursor/rules/queen-charter.mdc` with `alwaysApply: true`.

**Skills.** The desktop app reads `.cursor/skills/` or `.agents/skills/` in the project,
including nested folders in a monorepo, which then apply only under that folder, and
`~/.cursor/skills/` or `~/.agents/skills/` for the person. For compatibility it also loads
`.claude/skills/`, `.codex/skills/` and their home-directory versions. The Terminal UI
reads `./.grok/skills/` in the project and `~/.grok/skills/` or `~/.agents/skills/` for the
person, so `~/.agents/skills/` is the only folder both read. Cloud Agents get project
skills, and personal skills only from `~/.cursor/skills/` with Sync Skills for Cloud Agents
on; `~/.agents/skills/` stays local. The skills installer writes to `.cursor/skills` in the
project, which the Terminal UI doesn't read, and `~/.agents/skills` for the person, which
reaches both local surfaces but not Cloud Agents.

**Subagents.** Markdown files with YAML frontmatter in `.cursor/agents/` or
`~/.cursor/agents/`; Grok Build also reads `.claude/agents/` (and its home version), so
agents installed for Claude Code show up too, and `.grok/agents/` with Include Third-Party
Plugins, Skills, and Other Configs turned on. `.cursor/` wins a name conflict. The fields are
`name`, `description`, `model` (`inherit` or a model ID, with options such as
`claude-opus-5[effort=high]`), `readonly` and `is_background`. There is no tools list.
Instead `readonly: true` stops file edits and state-changing shell commands, so the agents
installer sets it for every agent whose tools list holds no tool that writes, which keeps
`explore` and the review agents read-only as the Charter requires. Grok Build also has two
built-in subagents, Explore and Browser.

**Delegation.** Map Barry's logical roles to Grok Build's agents:

| Barry role | Grok Build equivalent |
|------------|-------------------|
| explore | the built-in Explore subagent, or the House's `explore` agent |
| generalPurpose | the main agent |
| shell | the terminal tool |
| code-review | the `code-review` agent; Bugbot reviews pull requests |
| security-review | the `security-review` agent |
| best-of-n-runner | several subagents (`is_background: true`), or Cloud Agents in parallel |

**Cloud Agents.** Start one from the desktop app (Cloud in the dropdown under the agent
input), the web or iOS app, a mention in another service (below), or the API. They need
source control connected by an admin, and a plan that includes them: Premium and above,
Teams, Enterprise or a legacy paid plan.

**Mentions.** The [rename announcement](https://grok.com/news/cursor-is-now-grok-build)
(November 30, 2026) told people to switch from `@Cursor` to `@Build` from December 7 in
Slack, GitHub, Linear, Jira and other apps. The docs, checked on 2026-12-12, haven't all
caught up:

| Service | Mention the docs give | App listed as |
|---------|-----------------------|---------------|
| [Slack](https://docs.grok.com/build/agents-window/integrations/slack) | `@Build` | Build (fka Cursor) |
| [Microsoft Teams](https://docs.grok.com/build/agents-window/integrations/microsoft-teams) | `@Build` | Cursor |
| [Linear](https://docs.grok.com/build/agents-window/integrations/linear) | `@Build`, or assign the issue to Build | Build |
| [Jira](https://docs.grok.com/build/agents-window/integrations/jira) | `@Cursor`, or assign the work item to Cursor | Cursor |
| [GitHub](https://docs.grok.com/build/agents-window/integrations/github) | `@cursor` on a pull request or issue ([Cloud Agents page](https://docs.grok.com/build/agents-window/cloud-agent) only) | Cursor |
| [Bitbucket](https://docs.grok.com/build/agents-window/integrations/bitbucket) | `@build` on a pull request ([Cloud Agents page](https://docs.grok.com/build/agents-window/cloud-agent) only) | Cursor |

Use the mention each service's page gives. Where a page still says Cursor, that is a gap
in the docs, not a tested behavior: none of them says whether the other mention works. A
renamed app needs no reconnecting and no new permissions.

**Automation.** The announcement says command-line and API automations that call `agent`
keep working as written. The Terminal UI is a separate program, `grok` (headless
`grok -p`), with its own settings in `~/.grok/config.toml`; don't assume it takes
`agent`'s flags, paths or approval settings. The House's installers still accept the
harness's former id, `cursor`, and install as for `grok-build`, with a note.

**MCP servers.** `.cursor/mcp.json` in the project or `~/.cursor/mcp.json` for the person,
under `mcpServers`, with `${env:NAME}` for values from the environment.
`python3 hives/mcp-hive/scripts/install.py --harness grok-build` writes the project file, and
`--global` the personal one.

**Hooks.** `hooks.json` in `.cursor/` (project) or `~/.cursor/` (person): scripts that talk
JSON over stdio on events such as `beforeShellExecution`, `beforeReadFile`,
`afterFileEdit`, `preToolUse`, `postToolUse`, `beforeSubmitPrompt` and `stop`. Cloud
Agents run the project's hooks but not the person's, and skip `sessionStart`,
`sessionEnd`, the MCP execution events and the Tab events. The House installs no hooks today.

**Memory.** Grok Build documents no memory feature for its agent: rules are how context
carries from one session to the next. The House's knowledge-hive files are the way to
keep state.

**Permissions.** The Terminal UI reads a `[permission]` block from `~/.grok/config.toml`;
its default mode, Auto, approves tools a classifier judges safe. The desktop app sets its
run mode (Auto-review, Allowlist or Run Everything) in Settings > Agents > Approvals &
Execution, and Auto-review reads plain-English `allow_instructions` and
`block_instructions` from `~/.cursor/permissions.json` and the project's
`.cursor/permissions.json`.

**Headless.** `grok -p "<prompt>"` runs once and exits. `--output-format json` gives one
result at the end, and `streaming-json` streams events; `--always-approve` approves every
tool, and `--no-auto-update` suits scripts. Barry's recorded run was headless, under the
older CLI (`docs/harness-matrix.md`). Patricia's waits on #268: the account's Free plan
ran out after Barry's run, so Grok Build's row stays unverified until it's recorded.

**Models.** Only pass a model when the user asks, with `--model` or `model` in a subagent.
Grok Build's included models (Grok 4.7, 4.6 and 4.5, and Composer 2.5) draw from the
plan's weekly pool, shared with Grok; third-party models such as `claude-*` and `gpt-*`
bill per token.

**Cost.** Grok Build is sold as part of The X Subscription. Each paid plan includes a weekly
pool for Grok Build's own models. Third-party models are billed at their API list price from
prepaid credit, on Premium and above. Teams and Enterprise add the Grok Build Token Rate,
$0.25 per million input, output and cached tokens, on eligible third-party models. A model
whose cache-read price is under $0.10 per million on every tier is exempt. Hobby, Pro,
Pro+, the older Ultra, Start, and Teams Standard and Premium seats are legacy plans that
keep working as they were. See the matrix for the current figures and their sources.
