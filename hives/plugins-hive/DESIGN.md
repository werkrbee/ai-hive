# plugins-hive design notes

## Carrying a pack's controls to a target (#528)

Status: decided 2026-12-14. The owner chose option (a), below. It isn't built yet; the
implementation follows under #528.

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
own installer for each harness the pack lists, and those write the harness's native files:

| Control | Grok Build, native | Codex, native |
|---|---|---|
| Ruleset | `.cursor/rules/queen-charter.mdc` | `AGENTS.md` |
| Agent tool limits | `readonly: true` in `.cursor/agents/<name>.md`, which stops file edits and state-changing shell commands; all four agents are read-only (`Read, Grep, Glob`) | not carried: a Codex agent file has no tools field, and agents-hive's installer only warns that the session needs `--sandbox read-only` |
| filesystem and git servers | `.cursor/mcp.json`, with `${WORKSPACE}` replaced by the project path at install time | printed as a snippet for `~/.codex/config.toml`, with the project path filled in, for a person to add; nothing is written |

So the approval gates an install on a question the install doesn't depend on: whether an
Agent Plugins package would carry the controls, not whether the files it actually writes
do. For Grok Build every control carries natively. For Codex, the agents' tool limits
don't. `werkrbee-core` doesn't list Codex among its harnesses today anyway: it lists
claude-code, grok-build and github-copilot.

### Options

**(a) Judge an install by its native install, and keep the package export a separate
answer.** An install approval names the harness that `install.py` writes for. It
qualifies when every component of the plan carries there with its control enforced, as
`install_plan.py` and each hive's installer report it; an agent's tool limits that a
harness can't enforce (agents-hive's `UNENFORCED`) count as a lost control. The package
export keeps its own approval for distributing a package, unchanged.
- Enforced: everything the install writes, as each harness's own files.
- What the approver sees: each component, where it lands for that harness, what enforces
  it there (such as `readonly: true`), and anything that would be lost.
- Changes:
  - `package_approval.py` takes its qualification from a native report for installs;
  - `install.py` asks with the harness it writes for;
  - agents-hive's installer reports unenforced tool limits in a form the plan can read;
  - `export_pack.py` and the target profiles stay as they are.
- #463: settled for installs, since mcp-hive substitutes `${WORKSPACE}` natively. It stays
  open for the package export.
- Result: `werkrbee-core` can be approved for a Grok Build project install. It stays
  unqualified for Codex until a Codex agent file can carry tool limits, or a pack leaves
  those agents out.

**(b) Export Grok Build's own plugin format as a second package.** `export_pack.py` would
also build a `.cursor-plugin/plugin.json` package carrying rules and agents.
- Enforced: whatever that format carries. Whether a plugin's agent keeps `readonly` isn't
  shown on the page checked; its plugins reference page would have to confirm it.
- Changes: a second package builder, a second kind of target profile with its own
  evidence, and approvals over two package formats.
- #463: not settled. No workspace variable is documented for plugins.
- Result: Grok Build only, and only for a product that installs plugins. Codex is
  unchanged.

**(c) Stay unqualified until a target documents rules and agents in Agent Plugins.**
- Enforced: as today.
- Changes: none.
- #463: unchanged.
- Result: `werkrbee-core` keeps going in through each hive's own installer, outside any
  approval, for as long as the standard doesn't cover rules or agents.

### Decision

Option (a), chosen by the owner on 2026-12-14. The approval exists to control what goes
into a product, and a project install writes native files, not a package. Judging those files keeps every control
enforced where it lands. It also makes `werkrbee-core` approvable for Grok Build without
waiting on the standard. Codex stays honestly unqualified for the review agents, and it
isn't one of the pack's harnesses today. Option (b) can follow later if a product needs a
distributable Grok Build plugin.
