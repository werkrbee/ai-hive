#!/usr/bin/env python3
"""Render agents-hive personas into each harness's native agent format.

Agent formats are fragmented across harnesses (Claude Code subagents, Copilot
custom agents, Codex's TOML agents, the AGENTS.md ecosystem, …), so each canonical agent is stored once in
a neutral form (frontmatter + system prompt) and rendered per harness. Each agent
is its own file, so writes are non-destructive by construction.

It also says whether each agent's tools list reaches a harness as a limit the harness enforces
itself (carrying): carried, narrowed, lost or unconfirmed. --report prints that as JSON, and
plugins-hive's install approval reads the same function.

Usage:
  python3 scripts/install.py --dir /path/to/project
  python3 scripts/install.py --harness claude-code --agent explore --agent code-review
  python3 scripts/install.py --dry-run
  python3 scripts/install.py --harness grok-build --agent explore --report
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
AGENTS_DIR = REPO_ROOT / "agents"
sys.path.insert(0, str(REPO_ROOT.parent.parent / "scripts"))
import harnesses  # noqa: E402  the House's harness registry, harnesses.json


def agent_target(harness):
    """(path template, keys to keep, harness it falls back to or None, file format) for a
    harness's agents, from the registry; None if it has no agent format. {name} is the
    agent name. The format is markdown (frontmatter and a body) unless the registry says
    toml or recipe (Goose). A harness whose agent format isn't settled falls back to another's."""
    s = harnesses.surface(harness, "agents")
    if not s:
        return None
    fallback = s.get("fallback")
    if fallback:
        s = harnesses.surface(fallback, "agents")
    return s["project"], s["keys"], fallback, s.get("format", "markdown")


def parse_agent(path):
    text = path.read_text()
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
    if not m:
        raise ValueError(f"{path} missing frontmatter")
    fm_block, body = m.group(1), m.group(2).lstrip("\n")
    fm = {}
    for line in fm_block.splitlines():
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        v = v.strip()
        if v:
            fm[k.strip()] = v
    return fm, body


# Tools that may write, run commands or delegate to a writer. MCP tools are also possible
# writers: a name alone doesn't prove what a server's tool does.
WRITE_TOOLS = {"edit", "write", "multiedit", "notebookedit", "bash", "shell", "execute", "task", "agent"}


def readonly(fm):
    """"true" when no listed tool may write, ignoring a tool's (...) scope, else None."""
    tools = [t.partition("(")[0].strip().lower() for t in fm.get("tools", "").split(",") if t.strip()]
    return "true" if tools and not any(t in WRITE_TOOLS or t.startswith("mcp__") for t in tools) else None


# Claude Code's tool names -> a harness's own, for harnesses whose agent files take a tools
# list in their own names, and the frontmatter key it goes under. Devin's names are from Devin
# CLI's permissions reference, Kiro's are its tool categories, and Cline's are ClineCore's
# built-ins (it offers editor or apply_patch by model, so an edit tool maps to both).
# Only mapped tools are carried over, with a warning for the rest. If none map, refuse
# to render: omitting the list can grant all tools, and empty-list behavior isn't
# established for every harness. OpenCode has no tools list: its permission actions stand
# in for one, and opencode_permissions turns the ones an agent lacks into deny rules. There it
# fails closed: a tool with no action is denied too, since without rules OpenCode allows it all.
NATIVE_TOOLS = {
    "devin-desktop": ("allowed-tools", {"read": "read", "grep": "grep", "glob": "glob", "edit": "edit",
                                        "write": "edit", "multiedit": "edit", "bash": "exec"}),
    "kiro": ("tools", {"read": "read", "grep": "read", "glob": "read", "edit": "write",
                       "write": "write", "multiedit": "write", "bash": "shell",
                       "webfetch": "web", "websearch": "web"}),
    "cline": ("tools", {"read": "read_files", "grep": "search_codebase", "glob": "search_codebase",
                        "edit": "editor, apply_patch", "write": "editor, apply_patch",
                        "multiedit": "editor, apply_patch", "bash": "run_commands",
                        "webfetch": "fetch_web_content"}),
    "opencode": ("permissions", {"read": "read", "grep": "grep", "glob": "glob", "edit": "edit",
                                 "write": "edit", "multiedit": "edit", "bash": "shell",
                                 "webfetch": "webfetch", "websearch": "websearch", "task": "subagent",
                                 "agent": "subagent"}),
}
# The OpenCode actions that change files, run commands, reach the web or start agents. An agent
# is denied each one its tools don't grant; reads are left to the session's own rules, so its
# defaults (such as asking before reading .env files) still apply.
OPENCODE_GUARDED = ("edit", "shell", "webfetch", "websearch", "subagent")


def tool_names(fm):
    return [t.strip().lower() for t in fm.get("tools", "").split(",") if t.strip()]


def translatable(fm, harness):
    """True when the agent has a tools list and the harness has a name for every tool in it."""
    tools = tool_names(fm)
    return harness in NATIVE_TOOLS and bool(tools) and all(t in NATIVE_TOOLS[harness][1] for t in tools)


def opencode_permissions(granted):
    """OpenCode deny rules, as an indented YAML list, for the guarded actions not granted."""
    rules = [f'\n  - action: {a}\n    resource: "*"\n    effect: deny' for a in OPENCODE_GUARDED
             if a not in granted]
    return "".join(rules) or None


def native_tools(fm, harness):
    """The agent's tools as a list in the harness's own names, or None if it has none, the
    harness takes Claude Code's names, or OpenCode needs no deny rules.
    Refuse a non-empty list with no mapped tools rather than grant default tools."""
    names = NATIVE_TOOLS.get(harness, ("", {}))[1]
    tools = tool_names(fm)
    if harness == "opencode" and tools:
        return opencode_permissions({names[t] for t in tools if t in names})
    if not names or not tools:
        return None
    native = list(dict.fromkeys(n.strip() for t in tools if t in names for n in names[t].split(",")))
    if not native:
        raise ValueError(f"no mapped tools for {harness}: {', '.join(tools)}; refusing to render an agent "
                         "with default tool access; add the required native tools by hand")
    return "[" + ", ".join(native) + "]"


def render(fm, body, keys, name, harness=None):
    out = ["---"]
    derived = {"name": name, "readonly": readonly(fm), "mode": "subagent"}  # mode: OpenCode's
    if harness in NATIVE_TOOLS:
        derived[NATIVE_TOOLS[harness][0]] = native_tools(fm, harness)
    for k in keys:
        val = derived[k] if k in derived else fm.get(k)
        if val:
            out.append(f"{k}:{val}" if val.startswith("\n") else f"{k}: {val}")
    out.append("---")
    out.append("")
    out.append(body.rstrip() + "\n")
    return "\n".join(out)


def toml_string(text):
    """A TOML string: a multi-line literal string when it can be one, else a basic string
    with every control character escaped (TOML allows only tab and newline unescaped)."""
    controls = [c for c in text if (ord(c) < 32 and c not in "\t\n") or ord(c) == 127]
    if "'''" not in text and not controls:
        return "'''\n" + text + "'''"
    return json.dumps(text, ensure_ascii=False).replace("\x7f", "\\u007f")


def render_toml(fm, body, keys, name):
    """A Codex custom agent: one TOML file, with the system prompt as developer_instructions.
    Codex has no tools list (a subagent inherits its parent's sandbox), so tools is dropped;
    see UNENFORCED."""
    out = []
    for k in keys:
        val = fm.get(k) if k != "name" else name
        if val:
            out.append(f"{k} = {json.dumps(val, ensure_ascii=False)}")
    out.append("developer_instructions = " + toml_string(body.rstrip() + "\n"))
    return "\n".join(out) + "\n"


# Claude Code's tool names -> the Goose tools that stand in for them, as (extension, tool), with
# None for every tool of the extension. Goose's developer extension has write, edit, shell, tree
# and read_image, and no tool that only reads a file's text: that goes through shell, which can
# also change files, so a read tool gets tree, read_image and the analyze extension instead. An
# agent's recipe lists only the extensions and tools its own tools map to, so a tool Goose has no
# stand-in for is left out and the recipe fails closed; without that list a recipe inherits every
# extension of the session that runs it.
GOOSE_TOOLS = {"read": [("developer", "tree"), ("developer", "read_image"), ("analyze", None)],
               "grep": [("analyze", None)], "glob": [("developer", "tree")],
               "edit": [("developer", "edit")], "write": [("developer", "write")],
               "multiedit": [("developer", "edit")], "bash": [("developer", "shell")]}


def goose_extensions(fm):
    """The recipe's extensions list, as YAML lines, for an agent with a tools list, else None."""
    granted = {}
    for t in tool_names(fm):
        for ext, tool in GOOSE_TOOLS.get(t, []):
            tools = granted.setdefault(ext, [])
            if tool and tool not in tools:
                tools.append(tool)
    if not tool_names(fm):
        return None
    if not granted:
        return ["extensions: []"]
    out = ["extensions:"]
    for ext, tools in granted.items():
        out += ["  - type: platform", f"    name: {ext}"]
        if tools:
            out.append(f"    available_tools: [{', '.join(tools)}]")
    return out


def render_recipe(fm, body, keys, name):
    """A Goose recipe: the agent's prompt as its instructions, and the extensions its tools grant.
    Goose runs one as a subagent through its delegate tool, or with goose run --recipe."""
    fields = {"title": json.dumps(name),
              "description": json.dumps(fm.get("description", name), ensure_ascii=False)}
    out = ["version: 1.0.0"]
    for k in keys:
        if k in fields:
            out.append(f"{k}: {fields[k]}")
        elif k == "instructions":
            out.append("instructions: |")
            out += [("  " + line).rstrip() for line in body.rstrip().splitlines()]
        elif k == "extensions":
            out += goose_extensions(fm) or []
    return "\n".join(out) + "\n"


# How to keep an agent read-only in a harness whose agent files can't carry its tools list.
# Codex has no tools field. Antigravity names its own tools, and a name it doesn't know can
# hang the subagent, so Claude Code's names aren't passed on; it reads the shared
# .agents/agents/ folder, so that target carries no tools list either.
UNENFORCED = {
    "codex": ("a Codex agent file", "it inherits the session's sandbox, so run that session "
                                    "with --sandbox read-only to keep this agent from editing"),
    "gemini-cli": ("an Antigravity agent file", "its main agent decides its tools and permissions, "
                                                "so deny write_file(*) and command(*) in that "
                                                "session's permissions to keep this agent from editing"),
}
UNENFORCED["agents"] = ("the shared .agents/agents/ folder, which Antigravity reads",
                        UNENFORCED["gemini-cli"][1])


def unenforced(fm, harness):
    """The warning for an agent whose tools list the harness's agent files can't carry, or
    None. Unmapped native tools are omitted; unsupported formats need session restrictions."""
    tools = fm.get("tools")
    if harness == "goose" and tools:
        notes = []
        unmapped = [t for t in tool_names(fm) if t not in GOOSE_TOOLS]
        if unmapped:
            notes.append(f"Goose has no tool for {', '.join(unmapped)}, so its recipe leaves it out; "
                         "add the extension by hand if it needs one")
        if {"read", "grep"} & set(tool_names(fm)) and "bash" not in tool_names(fm):
            notes.append("Goose reads a file's text only through shell, which can also change files, "
                         "so this agent can list files and outline code (tree, analyze) but not read "
                         "them; add shell to its developer tools by hand if it must")
        return "; ".join(notes) or None
    if not tool_names(fm) or translatable(fm, harness):
        return None
    if harness == "opencode":
        unmapped = [t for t in tool_names(fm) if t not in NATIVE_TOOLS["opencode"][1]]
        return (f"OpenCode has no permission action for {', '.join(unmapped)}; the agent's rules "
                "deny every edit, shell, web and subagent action its other tools don't grant, so "
                "add an allow rule by hand if it needs more")
    if harness in NATIVE_TOOLS:
        unmapped = [t for t in tool_names(fm) if t not in NATIVE_TOOLS[harness][1]]
        return (f"{harness} has no tool name for {', '.join(unmapped)}; the agent's tools list "
                "leaves them out and keeps the mapped tools; add the required native tools by hand "
                "if the agent needs them")
    if harness not in UNENFORCED:
        return None
    where, advice = UNENFORCED[harness]
    return f"tools ({tools}) can't be enforced in {where}; {advice}"


# Whether an agent's tools list reaches a harness as a limit the harness enforces itself, as
# plugins-hive's install approval asks it (DESIGN.md there, #528). Only a list the harness is
# known to enforce as written counts as carried. CONFIRMED names those harnesses, with the
# evidence; a harness whose files take a tools key with Claude Code's names, but isn't here, is
# unconfirmed.
CONFIRMED = {"claude-code": "Claude Code enforces a subagent's tools list"}
STATES = ("carried", "narrowed", "lost", "unconfirmed")


def carrying(fm, harness):
    """(state, why) for the agent's tools list on harness: carried, narrowed (some of it is
    enforced, or not as written), lost (nothing enforces it) or unconfirmed (the file carries
    it, but whether the harness honors it isn't established)."""
    tools = tool_names(fm)
    if not tools:
        return "carried", "it has no tools list to carry"
    found = agent_target(harness)
    if found is None:
        return "lost", f"{harness} has no agent format in harnesses.json"
    _, keys, fallback, fmt = found
    h = fallback or harness
    if h in CONFIRMED:
        return "carried", f"tools ({fm['tools']}) as written; {CONFIRMED[h]}"
    if h == "opencode":
        return "narrowed", ("OpenCode has no tools list: deny rules stand in for its edit, shell, web and "
                            "subagent actions, and reads follow the session's own rules")
    if h == "goose":
        return "narrowed", ("a Goose recipe lists extensions, not tools: " +
                            (unenforced(fm, h) or "the extensions that stand in for its tools"))
    if h in NATIVE_TOOLS:
        if not translatable(fm, h):
            return "narrowed", unenforced(fm, h)
        key, names = NATIVE_TOOLS[h]
        granted = {n.strip() for t in tools for n in names[t].split(",")}
        wider = sorted({t for t, n in names.items() if t not in tools
                        and granted & {x.strip() for x in n.split(",")}})
        if wider:
            return "narrowed", (f"{h}'s names are broader than the list: its {key} also grant "
                                f"{', '.join(wider)}, which the agent's tools ({fm['tools']}) don't")
        return "unconfirmed", (f"tools as {key}, in {h}'s own names; whether {h} enforces that list "
                               "isn't established")
    if "tools" in keys:
        return "unconfirmed", (f"{h}'s agent files take a tools key, and Claude Code's names go there "
                               f"unchanged; whether {h} honors them isn't established")
    if "readonly" in keys:
        if readonly(fm):
            return "narrowed", (f"{h}'s agent files have no tools list, only readonly: true, which stops "
                                "file edits and state-changing shell commands but not web access, MCP tools "
                                f"or shell commands that only read; that is less than {fm['tools']}")
        return "lost", (f"{h}'s agent files have no tools list, and an agent that can write gets no "
                        "readonly either")
    if h in UNENFORCED:
        where, advice = UNENFORCED[h]
        return "lost", f"{where} can't carry tools ({fm['tools']}); {advice}"
    return "lost", f"{h}'s agent files have no tools list"


def report(names, harness_ids):
    """Each agent's carrying on each harness: [{agent, harness, state, why}]."""
    return [{"agent": name, "harness": h, "state": s, "why": why}
            for h in harness_ids for name, (fm, _) in load_agents(names).items()
            for s, why in [carrying(fm, h)]]


def load_agents(names):
    agents = {}
    for d in sorted(AGENTS_DIR.iterdir()):
        f = d / "agent.md"
        if not f.is_file():
            continue
        name = d.name
        if names and name not in names:
            continue
        agents[name] = parse_agent(f)
    for missing in (set(names) - set(agents) if names else set()):
        print(f"warning: agent not found: {missing}", file=sys.stderr)
    return agents


def main():
    ap = argparse.ArgumentParser(description="Install agents-hive personas into harness agent formats.")
    ap.add_argument("--harness", action="append", default=[],
                    help="Target harness (repeatable). Default: claude-code github-copilot agents")
    ap.add_argument("--agent", action="append", default=[],
                    help="Agent to install (repeatable). Default: all in agents/")
    ap.add_argument("--dir", default=".", help="Project directory (default: current)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--report", action="store_true",
                    help="Print, as JSON, whether each agent's tools list is carried, narrowed, lost or "
                         "unconfirmed on each harness, and write nothing")
    args = ap.parse_args()

    # A harness's former id (from before a rename, such as cursor) still works, with a note.
    for i, h in enumerate(args.harness):
        current = harnesses.resolve(h)
        if current and current != h:
            print(f"note: harness '{h}' is now '{current}'", file=sys.stderr)
            args.harness[i] = current
    targets = args.harness or ["claude-code", "github-copilot", "agents"]
    agents = load_agents(args.agent)
    if not agents:
        print("no agents to install", file=sys.stderr)
        sys.exit(1)
    if args.report:
        unknown = [h for h in targets if agent_target(h) is None]
        if unknown:
            print(f"unknown harness: {', '.join(unknown)}", file=sys.stderr)
            sys.exit(1)
        print(json.dumps(report(list(agents), targets), indent=2))
        return

    for h in targets:
        found = agent_target(h)
        if found is None:
            print(f"unknown harness: {h}", file=sys.stderr)
            sys.exit(1)
        tmpl, keys, fallback, fmt = found
        if fallback:
            print(f"note: {h} agent format varies — using the shared {Path(tmpl).parent}/ fallback (verify vs its docs)", file=sys.stderr)

        for name, (fm, body) in agents.items():
            rel = tmpl.format(name=name)
            target = Path(args.dir) / rel
            try:
                content = (render_toml(fm, body, keys, name) if fmt == "toml"
                           else render_recipe(fm, body, keys, name) if fmt == "recipe"
                           else render(fm, body, keys, name, fallback or h))
            except ValueError as e:
                ap.error(f"{h}: {name}: {e}")
            warning = unenforced(fm, fallback or h)
            state, why = carrying(fm, h)
            if not warning and state in ("narrowed", "lost", "unconfirmed"):
                warning = f"its tools list is {state}: {why}"  # Grok Build's readonly, Copilot's names
            if warning:
                print(f"warning: {h}: {name}: {warning}", file=sys.stderr)
            if args.dry_run:
                print(f"[dry-run] would write {target}")
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content)
            print(f"wrote: {target}")
    print("done.")


if __name__ == "__main__":
    main()
