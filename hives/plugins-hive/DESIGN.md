# plugins-hive design notes

## Carrying a pack's controls to a target (#528)

Status: decided and built 2026-12-14. The owner chose option (a), below; "As built", at the
end, says how the code follows it.

### The problem

`werkrbee-core` can't be approved for Codex or Grok Build. `package_approval.py` holds any
use whose target doesn't qualify, and the target qualifies only when `export_pack.py` can
carry every control in an Agent Plugins package. Neither target can carry two of them: the
`queen-charter` ruleset, which is the pack's ground rules, and the tool limits of `explore`,
`code-review`, `security-review` and `charter-review`, which are data boundaries. #463
covers the third gap, the filesystem and git MCP servers' `${WORKSPACE}`.

The export is right to refuse. Dropping a control, or noting it in a README, isn't
enforcement.

### What was checked (2026-12-14)

Each target's documentation, as the profiles in `targets/` cite it:

- **Codex.** "Package your plugin" (developers.openai.com) says a portable package holds
  `plugin.json`, `skills/`, `mcp.json` and assets. It also lists hooks, but only for
  plugins installed by hand in Codex desktop. Instruction files and custom agents aren't
  plugin components. No per-agent tool limit is documented for a plugin, and no
  placeholder for MCP server arguments.
- **Grok Build.** "Plugins" (docs.grok.com) marks rules, agents, commands and hooks as
  "Grok Build Plugins" only. Those load from its own `.cursor-plugin/plugin.json`, while
  skills and MCP servers work in both formats. It also says Grok Build doesn't expand the
  standard's `${PLUGIN_ROOT}` and `${PLUGIN_DATA}` in `mcp.json`, and to use
  `${CURSOR_PLUGIN_ROOT}` instead.

The profiles' `not_carried` entries still match, so none changes here. The Grok Build note
about MCP variables matters to #463 and to any server that relies on the standard's
variables.

### What the native install already does

An approved install doesn't use the package. `install.py --scope project` runs each hive's
own installer for every harness the pack lists, in one run, and those installers write
each harness's native files. `werkrbee-core` lists claude-code, grok-build and
github-copilot, not Codex.

| Control | Claude Code | Grok Build | Codex |
|---|---|---|---|
| Ruleset | `CLAUDE.md` | `.cursor/rules/queen-charter.mdc` | `AGENTS.md` |
| Agent tool limits (`Read, Grep, Glob` for all four) | carried: `tools` in `.claude/agents/<name>.md` | narrowed: `readonly: true` only | lost: no tools field |
| filesystem and git servers | `.mcp.json`, `${WORKSPACE}` filled in | `.cursor/mcp.json`, `${WORKSPACE}` filled in | a snippet for `~/.codex/config.toml`, not written |

The agent tool limits differ by harness:

- **Grok Build:** its agent files have no tools list, and `readonly: true` only stops file
  edits and state-changing shell commands. A review agent there could still reach the web,
  call MCP tools (the pack installs `fetch`), and run shell commands that only read. That is
  less than `Read, Grep, Glob`. agents-hive's installer gives no warning for it:
  `UNENFORCED` lists Codex and Antigravity, not Grok Build. And an agent that can write
  gets no `readonly` and no warning there either.
- **GitHub Copilot:** its agent files take a `tools` key, but agents-hive passes Claude
  Code's tool names to it unchanged. Whether Copilot honors those names isn't established
  here.

So the approval gates an install on a question the install doesn't depend on: whether an
Agent Plugins package would carry the controls, not whether the files the install actually
writes do. Judged by those files, Claude Code carries all three controls. Grok Build and
Codex each lose the agents' tool limits, and GitHub Copilot is unconfirmed.

### Options

**(a) Judge an install by its native install, one harness at a time, and keep the package
export a separate answer.** An install approval names one harness, and `install.py` gets a
`--harness` option so that a shared-scope install writes for that harness only. The
install qualifies when every component of its plan carries there with its control
enforced as written. A control that is narrowed counts as lost, as one that is dropped
does: an agent's tools list counts only where the harness enforces that list itself, not
merely where `UNENFORCED` stays silent. The package export keeps its own approval, for
distributing a package, unchanged.

- **Enforced:** everything the install writes, in that harness's own files, as written.
- **What the approver sees:** each component, where it lands, what enforces it there, and
  anything narrowed or lost.
- **Changes:**
  - `package_approval.py` takes an install's qualification from a native report for the
    harness;
  - `install.py` gains `--harness` and asks with it;
  - agents-hive's installer reports, for each agent and harness, whether its tools list is
    carried, narrowed or lost, in a form the plan can read;
  - `export_pack.py` stays as it is. The target profiles get their re-check date, and Grok
    Build's gets the `${PLUGIN_ROOT}` and `${PLUGIN_DATA}` note.
- **#463:** settled for installs, since mcp-hive fills in `${WORKSPACE}` natively. It stays
  open for the package export.
- **Result:** `werkrbee-core` can be approved for a Claude Code project install. Grok Build
  and Codex stay unqualified for its review agents until their agent files can carry a
  tools list, or a pack leaves those agents out. GitHub Copilot qualifies once it's
  confirmed to honor the tools list as written.
- **#455:** a scaffold can then install the approved pack into the new project at project
  scope for Claude Code.

**(b) Export Grok Build's own plugin format as a second package.** `export_pack.py` would
also build a `.cursor-plugin/plugin.json` package carrying rules and agents.

- **Enforced:** whatever that format carries. The page checked shows no file layout for
  agents and no tools list.
- **Changes:** a second package builder, a second kind of target profile with its own
  evidence, and approvals over two package formats.
- **#463:** not settled. No workspace variable is documented for plugins.
- **Result:** Grok Build only, and only for a product that installs plugins. The agents'
  limit would still be narrowed. Codex is unchanged.

**(c) Stay unqualified until a target documents rules and agents in Agent Plugins.**

- **Enforced:** as today.
- **Changes:** none.
- **#463:** unchanged.
- **Result:** `werkrbee-core` keeps going in through each hive's own installer, outside any
  approval, for as long as the standard doesn't cover rules or agents.

### Decision

The owner chose option (a) on 2026-12-14, with two further decisions after review:

- **Strict about narrowed controls.** Grok Build's `readonly` is narrower than the agents'
  `Read, Grep, Glob`, so it counts as a lost limit, not an enforced one.
- **One harness per approval.** An install approval covers one harness, through a new
  `--harness` option.

The approval exists to control what goes into a product, and a project install writes
native files, not a package. Judging those files, harness by harness, keeps every control
enforced where it lands, and the approval states plainly where it wouldn't be. Option (b)
can follow later if a product needs a distributable Grok Build plugin.

### As built

- **Two kinds of approval.** `package_approval.py --harness` is an install approval: its
  configuration is each component's digest, the harness's entry in `harnesses.json`, the
  access the package needs and the native report. `--target` stays a package approval, for
  distributing an export. `install.py` asks only for an install approval, so an approved
  export never opens an install. A release record names `harness` or `target`, never both,
  and knowledge-hive's results check holds it to that.
- **The native report.** `install_plan.native()` gives each component a state on the harness:
  carried, narrowed, lost or unconfirmed. Skills, rulesets, knowledge and plans are carried
  where the install writes them. An MCP server is carried where it's merged into the
  harness's config, and lost where mcp-hive only prints a snippet (Codex). An agent takes
  agents-hive's `carrying()`, which `install.py --report` there prints as JSON. Only carried
  qualifies.
- **Agents.** Claude Code is the one harness recorded as enforcing a tools list as written.
  GitHub Copilot is unconfirmed. Grok Build's `readonly: true` is narrowed, and an agent
  that can write gets no `readonly`, so its list is lost there. Codex and Antigravity lose
  the list. Devin, Kiro and Cline take it in their own names, which is unconfirmed until it's
  shown they enforce it, and narrowed where a tool has no name there or a name grants more than
  the list (Kiro's `web` also allows web search). OpenCode's deny rules and Goose's extensions
  are narrowed. agents-hive's installer now warns for Grok Build and GitHub Copilot too.
- **One harness.** `install.py --harness` limits the plan and every hive's installer to that
  harness, and a harness the pack doesn't list is refused. The approval is judged against an
  empty project, so `install.py` also refuses a shared install where the project's own files
  would keep a component from carrying, such as an `.mcp.json` that isn't valid JSON.
  projects-hive's `init.py` takes the same option.
- **The export.** It's unchanged except for one fix: Grok Build's profile lists
  `${PLUGIN_ROOT}` and `${PLUGIN_DATA}` under `components.mcp.unexpanded`, and a server
  that needs either doesn't carry there. No server uses them today. Both profiles carry the
  2026-12-14 re-check date.
