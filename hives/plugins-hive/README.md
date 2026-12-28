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
  "harnesses": ["claude-code", "grok-build", "github-copilot"],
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
├── schema/
│   ├── pack.schema.json          # every field a pack can have, and nothing else
│   └── agent-plugins/1.0.0/      # the Agent Plugins schemas, pinned with their digests
├── targets/                      # codex.json, grok-build.json: what each client documents for export
├── tests/                        # the checker, the plan, installing a pack, and exporting one
├── scripts/
│   ├── check_pack.py             # the one checker: schema, and every name a pack uses
│   ├── install_plan.py           # where a pack would install, shown before anything is written
│   ├── export_pack.py            # a pack as an Agent Plugins package for one target, with its report
│   ├── package_approval.py       # approve exact contents for one audience; status, record, revoke
│   └── install.py                # check, plan, then fan out one pack to every hive's installer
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

# Install the whole pack into one project, for whoever works in it, once a person has
# approved it for that use and audience (see the owner's guide below)
python3 scripts/install.py werkrbee-core --scope project --dir /path/to/project \
  --harness claude-code --audience proj_web --use "Outcome discovery in the web team's project"

# The same with --dry-run shows the plan and changes nothing; an unapproved package is
# refused there too, with what holds it back

# Later: is what's installed still what was installed?
python3 scripts/install.py werkrbee-core --scope project --dir /path/to/project --verify

# If the hives live elsewhere
python3 scripts/install.py werkrbee-core --scope project --dir /path/to/project --hives-dir ~/src/ai-hive/hives
```

### Where a pack installs

`--scope` says whose the install is. **project** puts everything in the selected project's
folders, for whoever works in that project, and nothing in anyone's personal folders; this
is the scope for company or private material. **personal** puts everything in your own
folders under your home directory, for you alone. **organization** is always refused today:
no harness in `harnesses.json` records an organization-managed location, and naming a folder
or copying files doesn't make an install organization-managed.

Without `--scope`, skills go to your personal folders and everything else to `--dir`, as
before. The plan says so, and that company skills installed this way reach every project
you open. Whatever it would put into the project (rules, MCP servers, agents, knowledge or
plans) takes the same approval check as `--scope project`, so it needs `--harness`, `--use`
and `--audience`, and is held until a person approves; leaving out `--scope` doesn't get
around the check (#478). A pack with only skills writes your personal folders and needs no
approval.

Before anything is written, the installer prints the plan (`install_plan.py`). It shows the
scope and who it reaches, every component with the digest of what would be copied, including
dependencies a skill brings (`barry` brings `discover-outcomes`), each destination per harness
from `harnesses.json`, and what writing there would do:

- **add** where nothing is there yet, and **unchanged** where the same content already is;
- **keep** for a product's `knowledge/` and plans, which are never overwritten, and for an MCP
  config that isn't valid JSON;
- **merge** into an MCP config, adding or replacing the pack's servers and keeping the rest;
- **replace** what this pack installed and nobody has changed since, or an instruction or
  agent file that holds this pack's ruleset or agent and nothing else (the hive's installer
  rewrites the whole file, so a file with anything more is a conflict);
- **conflict** for anything else already there, such as the product's own `CLAUDE.md`, a skill
  this pack didn't install, a name that differs only by case or a link. `--replace` accepts
  them.

A scope a harness can't honor, such as agents in personal scope or Grok Build rules outside a
project, is listed as unsupported and the whole install is refused. Nothing falls back to a
broader place. A destination that leads outside the selected project, through `..` or a link,
is refused the same way. `--dry-run` prints the plan and the commands and writes nothing; it
exits 1 when the real install would be refused.

After an install, `.ai-hive/packs/<pack>.json` under the project (or your home directory, for
personal scope) records each skill, ruleset and agent the pack placed, where, with the digest
of what landed. `--verify` compares the install with it: a file changed since, or a skill
replaced by a link or junction (a development link whose content follows the checkout, which is
what skills-hive's `install.ps1` makes on Windows), is no longer the recorded snapshot. The
pack's version label is never taken as proof that contents are unchanged. An install made
before records existed has none, so its copies read as conflicts; pass `--replace` once.

The plan is for an owner to review. It doesn't approve an audience, grant access, enroll
anyone or enforce who may read the files: in a project, that is whoever can read or clone it.
Knowledge and workflows don't depend on a harness, and an install never overwrites a product's
own state, logs or plans.

## Exporting a pack

`export_pack.py` turns a pack into an [Agent Plugins](https://agent-plugins.org/specification)
1.0.0 package for one target, and reports what carries. It generates the package from the
pack's canonical sources: a root `plugin.json`, `skills/<name>/` with each skill's
references, scripts and assets, `mcp.json` when a server carries, the license, and
`provenance.json` with each component's source and digest, the pinned schemas' digests and
the commit. No skill is copied by hand.

```bash
python3 scripts/export_pack.py werkrbee-core --target codex           # the report only
python3 scripts/export_pack.py my-pack --target grok-build --out ./my-pack-grok-build
```

Each component the pack names gets one answer for the target:

- **portable core**: Agent Plugins 1.0.0 standardizes it (skills and MCP servers), and the
  target documents it;
- **supported client extension**: the target documents an equivalent in its extension
  namespace, with a source;
- **optional/omitted**: left out on purpose, and nothing the pack needs goes with it. A
  product's `knowledge/` is its own state, so it is always omitted;
- **required/unsupported**: the pack needs it and the target documents no equivalent. An MCP
  server that relies on a placeholder Agent Plugins never expands, such as `${WORKSPACE}`, or
  on a Server Card fetched at install time lands here, as does a skill with a link to a file
  outside it. For mcp-hive's `filesystem` and `git`, the reason comes from mcp-hive's
  `packaging.json` (#463).

Rules, agents and workflows are controls: a ruleset is the pack's ground rules, an agent's
tool limits are a data boundary, and a plan carries its approval gates. If one would be lost,
the target isn't qualified and nothing is written, even when the package format is valid. A
README note or an ignored extension isn't enforcement. So `werkrbee-core` is refused for both
targets today, because neither documents a way to carry the Charter or the review agents in an
Agent Plugins package. A pack of skills and servers that carry can qualify.

The report keeps three levels apart. **Static validation** checks the package against the
pinned schemas in `schema/agent-plugins/1.0.0/`, the specification's normative rules (paths
stay inside the package, including through links; one transport form per server; matching
versions) and the [Agent Skills](https://agentskills.io/specification) constraints.
**Simulated loading** is a scripted loader that follows the specification's discovery and
failure rules with the target's documented support; it proves nothing about the client. An MCP
server loads there only over a transport the target documents for a plugin's `mcp.json`, and is
skipped only over one the target documents as not loading. Every other transport is reported as
undocumented, because silence in the docs isn't a refusal. Today Codex documents
`streamable-http` and Grok Build (formerly Cursor) documents `stdio`; each claim carries a quote,
a source and the date checked (#464).
**Native behavior** is a real load in the client, which no target records yet. Package-format
validity and a usable configuration are separate answers.

Nothing is fetched while exporting or testing, and no MCP endpoint is contacted. The schemas
are pinned with their digests in `pin.json`, and each target profile in `targets/` records what
its client's documentation says, with sources and the date checked. A profile can claim only
skills and MCP servers as portable, an extension only with a namespace, evidence and a source,
and native behavior only with a recorded run. `export_pack.py --check` checks all of that, and
CI runs it. `--out` writes a local directory, only for a qualified target, and never over files
already there. Exporting publishes and distributes nothing.

## Approving a package: the owner's guide

`package_approval.py` is how a skill you wrote for yourself becomes something other people
may use. An approval covers one package's exact contents for one use, one scope and one
audience, and grants nothing else. It is one of two kinds:

- an **install approval** (`--harness`) covers what `install.py` writes for one harness, in
  that harness's own files. It's the one `install.py` asks for.
- a **package approval** (`--target`) covers an Agent Plugins export for one target, for
  distributing the package. `install.py` doesn't ask for it, and it doesn't stand in for an
  install approval.

An install approval qualifies only where every component lands with its control enforced as
written (`DESIGN.md`, #528). A control that is narrowed, lost, or that the harness isn't
confirmed to honor holds it. For `werkrbee-core`, Claude Code qualifies: it carries the
Charter, the review agents' `Read, Grep, Glob` and the MCP servers as written. Grok Build
doesn't, since its agent files take only `readonly: true`, which is narrower than that list.
GitHub Copilot is unconfirmed: its agent files take Claude Code's tool names unchanged, and
whether Copilot honors them isn't established. agents-hive's `install.py --report` prints the
same answer for each agent and harness.

The audience is an opaque ID, such as a project or group ID like `proj_web`, never a name,
team name or email address. Release records are committed to the repository, so whatever
the audience says stays in git history. The mapping from the ID to real people stays with
whoever assigns access. `request` and `record` refuse an email address, or anything with a
space, before writing. A single-word name such as `webteam` still gets past that check, so
choosing an ID that names no one is up to you.

**What you review.** `request` puts the package in workflows-hive's review queue, where a
person sees everything the approval would cover:
- the owner;
- the harness, and for each component whether the native install carries it there:
  carried, narrowed, lost or unconfirmed (`install_plan.py`'s native report); or, for a
  package approval, the target and whether the export qualifies there (`export_pack.py`);
- each component with its digest, and the dependencies it brings;
- the access it needs, such as each MCP server's command and the environment variables it
  reads;
- what enforces the audience in that scope (`install_plan.py`), with anything no harness can
  honor;
- the independent review, such as a PR with its Patricia verdict.

A person approves or denies it with `review_queue.py`, and `record` then writes the release
record to `packs/<pack>/results.jsonl` in knowledge-hive's results format. The answer itself
is in the hash-chained audit log, with who gave it and how. When the same use was asked
more than once, the request that counts is the latest in the audit log, not the one with
the latest `createdAt`, which can run ahead of the clock (workflows-hive's `DESIGN.md`). A
request the log doesn't name holds the use, however it was answered, since anyone who can
write the queue folder could have put it there. After the log is archived, ask for the use
again: a request made before the new log began doesn't count.

```bash
python3 scripts/package_approval.py request web-discovery --harness claude-code --scope project \
  --audience proj_web --use "Outcome discovery in the web team's project" --owner usr_owner \
  --review "PR 123 with its Patricia verdict"
python3 ../workflows-hive/scripts/review_queue.py approve <id>
python3 scripts/package_approval.py record web-discovery --harness claude-code --scope project \
  --audience proj_web --use "Outcome discovery in the web team's project" --owner usr_owner
python3 scripts/package_approval.py status web-discovery --harness claude-code --scope project \
  --audience proj_web --use "Outcome discovery in the web team's project" --dir /path/to/project
```

**Install.** `status` recomputes the contents from the sources every time, and exits 1 with
what holds the use back:
- no approval, an open one or a denied one;
- an answer the audit log doesn't back: the queue item says a person approved, but no
  matching `package.answered` entry sits in the unbroken part of the hash-chained log;
- a queue that no longer matches the log: an item edited since it was written (each item's
  ID is the digest of its contents), an item the log names for this configuration missing
  from the queue, or a queue file that can't be read;
- a request for this use that the log doesn't name. If no one asked for it, move its file out
  of the queue folder. If someone did, its entry was lost: see "When the audit log fails its
  check" below;
- an audit log that fails knowledge-hive's `check_audit.py`, one cut short before its last
  package entry included;
- a harness or target that doesn't qualify;
- a scope no harness can honor (organization scope always, today);
- a revocation;
- or no release record yet.

`install.py` asks the same question before it writes at a shared scope. With
`--scope project` it needs `--harness`, `--use` and `--audience` as the approval names
them, writes for that harness only, prints what the harness enforces for each component,
and refuses to write, printing the reasons, while anything holds the use back.
It reads the same queue and audit log as `package_approval.py`, and takes the same
`--state-dir`, `--queue-dir` and `--audit`. `--scope personal` doesn't ask.

```bash
python3 scripts/install.py web-discovery --scope project --dir /path/to/project \
  --harness claude-code --audience proj_web --use "Outcome discovery in the web team's project"
```

The audit log is the record and the queue is a copy. The log's chain catches an entry
edited, removed or reordered in the middle of the log. The approval anchor beside it
(`audit.packages.json` for `audit.jsonl`) keeps the seq and hash of the last package, team
or quality entry, so a log cut short before a later denial, answer or revocation holds every use, and
`package_approval.py --audit PATH check` reports it. A removed anchor, or one moved back
behind such an entry, holds every use too, and nothing about packages, teams or quality is
written to the log until a person has looked at it. The anchor stops someone who cuts the log without
touching the file beside it, and no more: cutting the log and copying an earlier approval
entry's seq and hash into the anchor isn't caught, since both are in the log, and neither
are entries appended to it, since the chain has no key. Cutting or appending takes write
access to the log, and forging the anchor write access to the file beside it, so keep the
folder holding both where only the people who answer can write it. Team and quality
approvals rely on the same log and the same anchor.

An audit log written before the anchor existed holds package entries with no anchor beside
it, and one written before the anchor covered teams and quality can hold team or quality
entries past it, so after upgrading, every use is held and no package, team or quality
entry is written until a person checks the log and puts an anchor in place. So does a
failure between writing the anchor and its entry. "When the audit log fails its check",
below, says how to recover.

That check is the install path only, and an install with no `--scope` takes it too for
whatever it puts into the project. It doesn't stop someone who copies the files by hand,
another hive's own installer run directly, or another tool that writes the same folders, and it doesn't touch
anything already installed. Revoking or changing a package holds the next install, not the
copies already in a project.

A release record names the commit its sources came from, and names none
(`publisher.commit` is null) when the working tree has changes git hasn't committed, so a
record never claims provenance it doesn't have.

**Update.** Any material change is a new configuration that needs a fresh approval, even
under the same version. That means a change to a skill, reference, linked file, dependency,
server setting, harness entry in `harnesses.json`, native report, target profile, scope,
audience or use. A version label or a local hash is
never proof that contents are unchanged. There is no exception path that keeps an old
approval: a person approves the changed contents, saying why, through the same queue.

**Disable or retire.** `revoke --release <id> --reason …` asks for an interactive terminal,
like any queue answer. It writes a record that supersedes the release, then an audit entry
naming that record's digest. `status` holds new use from then on. Because the record comes
first, a failure between the two writes leaves a revocation without its audit entry, never an
audit entry without its record. `package_approval.py --audit PATH check` reports either
mismatch. A revocation counts if either the record or the audit entry shows it: `status`
and `install.py` also hold new use when the log records a revocation of the configuration
whose record is missing from `results.jsonl` or has been edited, so deleting the record
doesn't bring the release back. They hold every use while the log fails knowledge-hive's
`check_audit.py`, so removing or editing a revocation's entry in the middle of the log
doesn't bring it back either. Revoking doesn't remove installed copies, stop work already
under way, or disconnect MCP servers other packages use, and the record says so. Remove copies with each
harness's own tools, and roll back runs with workflows-hive's rollback, under its own
approvals. A version approved before, and not itself revoked, stays approved, so returning
to it needs no new review.

A revocation is permanent. A revoked configuration can't be approved again, even by the
same person with the same contents, use, scope and audience: `status` and `record` go on
holding it, and `request` warns before putting it in the queue and shows the revocation in
the queue item, so the person who answers sees it too: `review_queue.py show` prints it,
and `review_queue.py list` marks the item's line "revoked: can't be released". A
revocation after the request was queued shows too, since the queue also reads the audit
log live: `list` marks an open package request whose configuration has a `package.revoked`
entry "a release of this configuration was revoked: see show", and `show`, the queue MCP
server's `list_items` and `show_item`, and the question `answer_item` asks add a note
naming the entry. The entry names only the configuration, while a revocation is of one
use, scope and audience, so the marker speaks of the configuration, not the request, and
the note says the revocation may not be for this request's use and that `status` tells
whether it holds this one. The note prints the entry's values escaped, as `show` prints
the rest. The marker shows only what the unbroken part of the log holds: with a log that
fails its check, a revocation past a break, or an archived log, it can be absent while
`status` holds, so `status` decides, never the marker. The queued item isn't rewritten,
and the marker only informs: `status` and `record` decide, from the same log.
workflows-hive reads the log itself, through knowledge-hive's `check_audit`, rather than
importing plugins-hive, since its engine writes the `package.revoked` entry. If you
revoked by mistake, or the concern is resolved, make a new configuration and ask for its
approval through the queue like any change. Any change to the pack file that gives
contents not revoked before does it, and bumping its `version` to one not used before is
enough, because a configuration's digest covers the pack file's bytes. Going back to a
revoked version's exact contents brings the revocation back with it. That keeps the
revocation in the history and puts the way back through review.

**When the audit log fails its check.** While knowledge-hive's `check_audit.py` finds a
problem in the audit log, `status` and `install.py` hold every package's use, and the
engine writes no package, team or quality request, answer or revocation. Team and quality
uses are held the same way. Only a person repairs or archives the log or its approval
anchor, never an agent: the Charter forbids an agent to edit,
truncate or rewrite the log, and an agent that repaired either could as easily hide what
it changed.

First stop everything that writes the log: runs, the MCP and A2A servers, and scheduled
jobs. Do it as soon as an approval write fails, before any repair or archive. Other entries
don't check the approval anchor, so each one written after a failed approval write changes
what the check reports, and one written while the log is being moved can land in the
wrong file. Then run the check to find the problem:

```bash
python3 ../knowledge-hive/scripts/check_audit.py ~/.local/state/workflows-hive/audit.jsonl
```

Keep a copy of the log and its anchor before changing either. Then it depends on what the
check says:
- **The last line is incomplete** (the log `must end with a newline`), after a crash or a
  full disk in the middle of a write. That entry was never finished, so remove the line.
  If it was a package, team or quality entry, its anchor was already written, and the check
  then reports the next case.
- **The anchor is past the last approval entry after a failed write.** The anchor is
  written before its entry, so a package, team or quality request, answer or revocation
  that fails with a write error leaves the anchor one past the log. The check says the log
  `ends at entry N, before its last approval entry N+1`, or, once something else has written
  entry N+1, that `entry N+1 isn't the one the approval anchor recorded`. A filesystem that
  refuses to flush a folder does this on every approval write: some network, FUSE and SMB mounts do, so keep
  the audit log on a local disk. Point the anchor at the last approval entry the log holds
  once you're sure a failed write is what happened. A command reported the error, the
  chain is otherwise whole, and the queue agrees: after a failed request there's no queue
  item for it, after a failed answer the item is still open, and after a failed revocation
  its record is in `results.jsonl` with no audit entry. An item that shows an answer the
  log doesn't hold, or a package, team or quality item whose `package.requested`,
  `team.requested` or `quality.requested` entry isn't in the log at all, means the end of
  the log was cut, which is the last case. The second also holds the use it asks for, which
  says `request ... isn't in the audit log`, and the review queue's `list` marks it while it is
  open. An item that no one asked for looks the same, so find out which it is first.
- **There's no approval anchor** though the log holds package, team or quality entries,
  after upgrading from before the anchor existed, or **the anchor is behind a later team or
  quality entry** (`a writer that doesn't keep it wrote that entry`), after upgrading from
  before it covered them. The second gives the same message as an anchor moved back, so
  first look at every package, team or quality entry after the anchor's seq: repoint only
  if each is a `team.` or `quality.` entry written before the upgrade. A `package.` entry
  there means the anchor really was moved back, which is the last case. Once you're sure
  nobody has cut the log, point the anchor at its last approval entry.
- **Anything else**: an entry edited, removed, inserted or reordered, an anchor moved back,
  or a log cut short by more than a failed write explains. That is damage or tampering that
  can't be put right in place, so archive the log.

To point the anchor at the last approval entry, this writes that entry's seq and hash to
the anchor beside the log. If the log holds no package, team or quality entry, it leaves the anchor alone
and an empty `audit.packages.json.new` behind, to delete:

```bash
cd ~/.local/state/workflows-hive
grep -E '"kind": "(package|team|quality)\.' audit.jsonl | tail -1 \
  | python3 -c 'import json, sys; e = json.load(sys.stdin); print(json.dumps({"seq": e["seq"], "hash": e["hash"]}))' \
  > audit.packages.json.new && mv audit.packages.json.new audit.packages.json
```

Run the check again, then restart what you stopped. A revocation whose audit entry was
never written still holds new use through its record, but `package_approval.py --audit
PATH check` goes on reporting it as having no `package.revoked` entry. Don't revoke the
release again to clear that: it writes a second record.

To archive the log, move it and its anchor together into a dated folder, keeping their
names, since the check finds the anchor from the log's name. Keep them as the record of
what happened; the engine starts a new log at its next entry. The anchor goes too, since a
new log would never reach it. A new log is a new chain, so every package, team and quality
approval has to be asked for again through the same queue, and every answer given again: an
answer in the archived log no longer backs a queue item. Leave the drift and not-run items
in the queue, since a denied one still counts from there, and ask about them again with
agents-hive's `trust_eval.py ask-again` ("When an answer to drift stops counting" in its
README). Release records stay in `results.jsonl`, and a
revoked release stays revoked, since its record says so. From then on that rests on the
record and its git history alone, since the archived `package.revoked` entries are out of
the check's sight. `package_approval.py --audit PATH check` against the new log reports
each earlier revocation as having no audit entry. Against the archive it reports the
archive's own damage too, so read the revocations out of that report.

Run records are anchored to the log as well. After an archive, a run that ended before it
fails `check_audit.py --runs` against the new log from then on, and the archive can't
vouch for it, since the check skips run records in a log that fails. A run still open
picks up a new anchor with its next entry. So after an archive, check without `--runs`,
and treat a `--runs` failure for any run that ended later as new damage. Moving the run
records of runs that ended before the archive into its folder also quiets `--runs`, but
those runs are then gone from the engine: `rollback` and the other per-run commands report
`run not found`, so they can't be rolled back after a revocation, as "Disable or retire"
says to do. Check without `--runs` first, and move them only if you won't need those
commands again.

**When the queue no longer matches the log.** The log can pass its check while the queue
doesn't match it. `status` and `install.py` hold a package's use while a queue item for it
was edited after it was written, so its contents no longer give its ID, or while the log
names an item for this configuration that's missing from the queue. Team and quality uses
are held the same way. Asking again doesn't clear either hold, since the log goes on naming
the item. Each item is a JSON file in `queue/` beside the engine's state directory,
`~/.local/state/workflows-hive/queue/` by default, named by the part of its ID after
`sha256:`. As with the log, only a person puts this right, never an agent: an agent that
could restore the queue could as easily change it.

- **Restore the item from a copy**, such as a backup of the queue folder, written back
  unchanged under its own name. Its ID then matches its contents again. A copy taken after
  the item was answered brings the answer back, backed by the log's answer entry, so the
  use is decided as before; one taken before comes back open, for a person to answer.
- **With no copy, archive the log** as above, and move each edited item into the archive's
  folder with it. A new log names no earlier item, so a missing one no longer holds, but
  an edited item still does against any log, since its contents don't give its ID. Then ask
  for the use again and have a person answer the new item.

An item's status isn't part of its ID, so a status edited alone trips neither hold. A use is
decided by the log's answer, not the status, so a broken status can hold a use but never
grant one: a person sets it back in place, to `answered` if the item carries an answer or
`open` if not, and the review queue's refusal says so.

**What stays separate.** `status` lists seven states apart:
- **discoverable:** the pack exists here;
- **approved:** on these exact contents;
- **assigned:** who in the audience receives it, which is the host's;
- **installed:** `install.py`'s record in the project;
- **enabled:** the harness's;
- **connected:** each MCP server's own configuration and credentials;
- **authorized:** never this approval. The approval policy decides each action at run time.

An approval is evidence a person decided, and `install.py` enforces it at a shared scope,
but it isn't a lock on the files. Any other host or wrapper that shares or installs the
package should ask `status` the same way, and a catalog listing, a shared folder or an
install preview never makes access organization-managed.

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
4. Install it: `python3 scripts/install.py <name> --scope personal`, or, once a person has
   approved it for a project's audience, `python3 scripts/install.py <name> --scope project
   --dir /path/to/project --harness … --use … --audience …`.

`check_pack.py` is the one checker. `install.py` runs it before calling any hive's
installer, so a pack it refuses changes nothing in the product. A pass means the pack's
internal structure is valid, and that's all: it isn't conformance with the Agent Plugins
format (that is `export_pack.py`'s static validation), evidence of how a client behaves, a decision about where the pack may be installed,
or an approval. Whether a skill's own references are complete is the skill's check
(skills-hive's `skill_card.py`), which this one doesn't repeat.

## License

MIT — see [LICENSE](LICENSE).
