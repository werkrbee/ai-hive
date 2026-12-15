#!/usr/bin/env python3
"""Plan where a pack installs, and show it, before anything is written.

An installation plan says whose the install is (its scope), where its files go (the
target root), who that reaches (the audience, which is people, not a folder), every
component it brings with the digest of what would be copied, including the dependencies
it adds, each destination per harness, and what each write would do there: add, keep,
merge, replace, or conflict. A scope a harness can't honor is unsupported and refused for
that use; nothing falls back to a broader place.

Scopes:
  personal      your own folders under your home directory, for you alone.
  project       the selected project's folders, for whoever works in that project.
  organization  organization-managed. No harness in harnesses.json records a managed
                location, so it is always unsupported. Naming a folder or copying files
                doesn't make an install organization-managed.

With no scope, install.py keeps its earlier behavior as an explicit compatibility
default: skills go to personal folders, everything else to the project, which takes the
same approval check as project scope (#478).

Building a plan or a preview writes nothing; installing is a separate step. After an
install, install.py records what it put where, with digests, in .ai-hive/packs/<pack>.json
under the target root, and verify() compares what is installed now with that record. A
copy is a snapshot. A link or junction (skills-hive's install.ps1 makes junctions) is a
development link: its content follows the source checkout, so it is never the recorded
snapshot. A version label is never taken as proof that contents are unchanged.
"""
import hashlib
import json
import os
from pathlib import Path

SCOPES = ("personal", "project", "organization")
REGISTRY_SCOPE = {"personal": "global", "project": "project"}
# Barry's intake invokes discover-outcomes, so skills-hive's install.sh adds it to any
# install that names barry. The plan names the same closure; a test holds the two together.
DEPENDS = {"barry": ["discover-outcomes"]}
SOURCES = {
    "skills": ("skills-hive", "skills/{}"),
    "rules": ("rules-hive", "rules/{}/AGENTS.md"),
    "agents": ("agents-hive", "agents/{}/agent.md"),
    "workflows": ("workflows-hive", "workflows/{}/workflow.json"),
}
KINDS = ("skills", "rules", "mcp", "agents", "knowledge", "workflows")
# What this pack owns once written, so a later install may replace it only if unchanged.
OWNED = ("skills", "rules", "agents")
SINGULAR = {"skills": "skill", "rules": "ruleset", "mcp": "MCP server", "agents": "agent",
            "knowledge": "knowledge", "workflows": "workflow plan"}


def digest(path):
    """sha256 of a file, or of every file in a folder by relative path, the way skills-hive's
    skill_card.py digests a skill."""
    p, h = Path(path), hashlib.sha256()
    if p.is_file():
        h.update(p.read_bytes())
    else:
        for f in sorted(x for x in p.rglob("*") if x.is_file()):
            h.update(f.relative_to(p).as_posix().encode() + b"\0" + f.read_bytes() + b"\0")
    return "sha256:" + h.hexdigest()


def is_link(p):
    p = str(p)
    return os.path.islink(p) or (hasattr(os.path, "isjunction") and os.path.isjunction(p))


def inside(dest, base):
    """Whether dest, with every link on the way followed, stays under base."""
    try:
        Path(os.path.realpath(dest)).relative_to(os.path.realpath(base))
        return True
    except ValueError:
        return False


def body(text):
    """A markdown file's text after its frontmatter."""
    if text.startswith("---\n"):
        end = text.find("\n---", 4)
        if end != -1:
            return text[end + 4:].strip()
    return text.strip()


def sources(kind, name, hives):
    if kind == "mcp":
        for f in sorted((hives / "mcp-hive" / "servers").glob("*/mcp.json")):
            if json.loads(f.read_text()).get("name") == name:
                return f
        return None
    if kind == "knowledge":
        return hives / "knowledge-hive" / "templates" / "knowledge"
    hive, pattern = SOURCES[kind]
    return hives / hive / pattern.format(name)


def closure(pack):
    """Each kind's names, in install order, with the skills a named skill brings."""
    out = {k: list(pack.get(k, [])) for k in KINDS if k != "knowledge"}
    out["knowledge"] = ["knowledge"] if pack.get("knowledge") else []
    needed = {}
    for s in list(out["skills"]):
        for dep in DEPENDS.get(s, []):
            if dep not in out["skills"]:
                out["skills"].append(dep)
                needed[dep] = s
    return out, needed


def kind_scope(scope, kind):
    if scope is None:
        return "personal" if kind == "skills" else "project"
    return scope


def destination(kind, name, harness, scope, reg):
    """(template, how) for one artifact on one harness at scope; template is None when the
    harness has no such place, and then how says why."""
    surfaces = next((h["surfaces"] for h in reg["harnesses"] if h["id"] == harness), {})
    if kind == "knowledge":
        return ("knowledge", "copy") if scope == "project" else \
            (None, "knowledge-hive starts knowledge/ in a project only")
    if kind == "workflows":
        return (f"workflows/{name}/workflow.json", "copy") if scope == "project" else \
            (None, "workflows-hive places plans in a project only")
    if kind == "agents":
        if scope != "project":
            return None, "agents-hive installs agents into a project only"
        s = surfaces.get("agents", {})
        if "fallback" in s:
            s = next(h["surfaces"] for h in reg["harnesses"] if h["id"] == s["fallback"])["agents"]
        if "project" not in s:
            return None, f"{harness} has no agents location in harnesses.json"
        return s["project"].replace("{name}", name), "render"
    s = surfaces.get(kind, {})
    rscope = REGISTRY_SCOPE[scope]
    if kind == "mcp" and s.get("snippet"):
        return s.get("global", "its config"), "snippet"
    if rscope not in s:
        return None, f"{harness} has no {scope} location for {kind} in harnesses.json"
    t = s[rscope]
    if kind == "skills":
        return f"{t}/{name}", "copy"
    if kind == "mcp":
        return t, "merge"
    return t.replace("{name}", name), "write"


def place(template, scope, root, home):
    """The absolute path for template at scope, or None if it doesn't belong there."""
    if scope == "personal":
        return home / template[2:] if template.startswith("~/") else None
    return None if template.startswith("~") or os.path.isabs(template) else root / template


def collision(dest):
    """Another entry in dest's folder whose name differs from dest's only by case."""
    parent = dest.parent
    if not parent.is_dir():
        return None
    for other in parent.iterdir():
        if other.name != dest.name and other.name.lower() == dest.name.lower():
            return other.name
    return None


def action(kind, src, dest, recorded):
    """What writing kind from src to dest would do: (action, why)."""
    if kind == "knowledge":
        return ("keep", "knowledge/ is never overwritten") if dest.exists() else ("add", "")
    if kind == "workflows":
        return ("keep", "plans are never overwritten") if dest.exists() else ("add", "")
    if kind == "mcp":
        if not dest.exists():
            return "add", ""
        try:
            json.loads(dest.read_text() or "{}")
        except ValueError:
            return "keep", "it isn't valid JSON, so mcp-hive leaves it alone"
        return "merge", "adds or replaces the pack's servers and keeps the rest"
    other = collision(dest)
    if other:
        return "conflict", f"collides with {other} where names ignore case"
    if is_link(dest):
        return "conflict", f"is a link to {os.path.realpath(dest)}"
    if not dest.exists():
        return "add", ""
    now = digest(dest)
    if kind == "skills" and now == digest(src):
        return "unchanged", "already the same content"
    # The hive's installer rewrites the whole file, so only a file that is this artifact and
    # nothing else (frontmatter aside) is safe to write again; anything more is the product's.
    if kind in ("rules", "agents") and dest.is_file() and body(dest.read_text()) == body(src.read_text()):
        return "replace", f"holds only this {SINGULAR[kind]}; written again from its source"
    if recorded.get(str(dest)) == now:
        return "replace", "installed by this pack and unchanged since"
    if str(dest) in recorded:
        return "conflict", "changed since this pack installed it"
    return "conflict", "exists and wasn't installed by this pack"


def record_path(scope, root, home):
    return (home if scope == "personal" else root) / ".ai-hive" / "packs"


def plan(pack_path, scope, root, hives, home, registry=None, harnesses=None):
    """The installation plan for the pack at pack_path. Writes nothing. harnesses, when given,
    limits it to those of the pack's harnesses; one the pack doesn't list is unsupported."""
    pack = json.loads(Path(pack_path).read_text())
    hives, home, root = Path(hives), Path(home), Path(root)
    reg = json.loads(Path(registry or hives.parent / "harnesses.json").read_text())
    names, needed = closure(pack)
    rec_file = record_path(scope, root, home) / f"{pack['name']}.json"
    recorded = {}
    if rec_file.is_file():
        recorded = {e["dest"]: e["digest"] for e in json.loads(rec_file.read_text())["entries"]
                    if e.get("digest")}
    chosen = list(harnesses) if harnesses else pack["harnesses"]
    p = {"pack": pack["name"], "version": pack["version"], "scope": scope, "root": str(root),
         "home": str(home), "harnesses": [h for h in chosen if h in pack["harnesses"]], "record": str(rec_file),
         "components": [], "entries": [], "unsupported": [], "setup": []}
    p["unsupported"] += [f"harness {h}: the pack doesn't list it (it lists {', '.join(pack['harnesses'])})"
                         for h in chosen if h not in pack["harnesses"]]
    if scope == "organization":
        p["unsupported"].append(
            "organization scope: no harness in harnesses.json records an organization-managed "
            "location, and naming a folder or copying files doesn't make one")
        return p
    if scope == "project" and not root.is_dir():
        p["unsupported"].append(f"project scope: the selected project {root} isn't a directory")
        return p
    by_dest = {}
    for kind in KINDS:
        for name in names[kind]:
            src = sources(kind, name, hives)
            p["components"].append({"kind": kind, "name": name, "digest": digest(src),
                                    "needed_by": needed.get(name)})
            per_harness = p["harnesses"] if kind in ("skills", "rules", "mcp", "agents") else [None]
            for h in per_harness:
                ks = kind_scope(scope, kind)
                template, how = destination(kind, name, h, ks, reg)
                who = f"{SINGULAR[kind]} {name}" + (f" for {h}" if h else "")
                if template is None:
                    p["unsupported"].append(f"{who}: {how}")
                    continue
                if how == "snippet":
                    same = [e for e in p["entries"] if e["action"] == "manual" and e["harnesses"] == [h]]
                    if same:
                        same[0]["name"] += f", {name}"
                        continue
                    p["entries"].append({"kind": kind, "name": name, "harnesses": [h], "dest": template,
                                         "action": "manual", "why": f"mcp-hive prints it for you to add to {template}"})
                    p["setup"].append(f"Add the printed {h} MCP snippet to {template}.")
                    continue
                dest = place(template, ks, root, home)
                if dest is None or (ks == "project" and not inside(dest, root)):
                    where = "the selected project" if ks == "project" else "your home directory"
                    p["unsupported"].append(f"{who}: {template} leads outside {where}")
                    continue
                key = str(dest)
                if key in by_dest:
                    e = by_dest[key]
                    if (e["kind"], e["name"]) == (kind, name) or e["kind"] == kind == "mcp":
                        if name not in e["name"].split(", "):
                            e["name"] += f", {name}"
                        if h not in e["harnesses"]:
                            e["harnesses"].append(h)
                    else:
                        e["action"], e["why"] = "conflict", f"{SINGULAR[kind]} {name} writes the same file"
                    continue
                act, why = action(kind, src, dest, recorded)
                if ks == "personal" and os.path.realpath(dest) != str(dest) and act != "conflict":
                    why = (why + "; " if why else "") + f"through a link, it lands at {os.path.realpath(dest)}"
                e = {"kind": kind, "name": name, "harnesses": [h] if h else [], "dest": key,
                     "scope": ks, "action": act, "why": why}
                by_dest[key] = e
                p["entries"].append(e)
    return p


def agents_installer(hives):
    """agents-hive's installer, whose carrying() says how an agent's tools list reaches a harness."""
    import importlib.util
    path = Path(hives) / "agents-hive" / "scripts" / "install.py"
    spec = importlib.util.spec_from_file_location("agents_hive_install", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def native(p, hives):
    """What the plan's native install carries, component by component and harness by harness:
    [{kind, name, harness, state, why}], state carried, narrowed, lost or unconfirmed. A
    component counts as carried only where the files the install writes hold it and the harness
    enforces it as written (#528). A component the scope can't honor has no entry here; the
    plan's unsupported list names it."""
    out, agents = [], None
    for c in p["components"]:
        kind, name = c["kind"], c["name"]
        for h in (p["harnesses"] if kind in ("skills", "rules", "mcp", "agents") else [None]):
            e = next((e for e in p["entries"] if e["kind"] == kind and name in e["name"].split(", ")
                      and (h is None or h in e["harnesses"])), None)
            if e is None:
                continue
            where = Path(e["dest"]).name if e["action"] == "manual" else shown(p, e["dest"])
            if e["action"] == "manual":
                state, why = "lost", f"mcp-hive prints it for you to add to {e['dest']}; the install doesn't write it"
            elif kind == "mcp" and e["action"] == "keep":
                state, why = "lost", f"{where} {e['why']}"
            elif kind == "agents":
                if agents is None:
                    agents = agents_installer(hives)
                fm, _ = agents.parse_agent(sources(kind, name, Path(hives)))
                state, why = agents.carrying(fm, h)
                why = f"{why} (in {where})"
            elif kind == "mcp":
                filled = "${WORKSPACE}" in sources(kind, name, Path(hives)).read_text()
                state, why = "carried", f"merged into {where}" + (", with ${WORKSPACE} filled in" if filled else "")
            else:
                state, why = "carried", f"written to {where}" + (f" ({e['why']})" if e["why"] else "")
            out.append({"kind": kind, "name": name, "harness": h, "state": state, "why": why})
    return out


def conflicts(p):
    return [e for e in p["entries"] if e["action"] == "conflict"]


def audience(p):
    root, scope = p["root"], p["scope"]
    if scope == "personal":
        return (f"you alone: the account whose home is {p['home']}. Nothing goes into a project.",
                "Your operating system's file permissions on your home directory. Nothing else "
                "limits who uses what is installed.")
    if scope == "project":
        return (f"whoever works in {root}, which is the selected project and nothing else. "
                "Nothing goes to anyone's personal folders.",
                "None from this install. Who receives these files is decided by who can read or clone "
                "the project; keep the project private if the material is.")
    if scope == "organization":
        return ("an organization, which this install can't reach.",
                "Organization-managed installs need a harness that records a managed location and a "
                "control that enforces it. Neither is recorded.")
    return (f"skills: you, in every project you open with these harnesses; everything else: whoever "
            f"works in {root}.",
            "None from this install beyond file permissions. Company or private skills installed this "
            "way reach your personal folders; pass --scope project to keep them in the project.")


def shown(p, dest):
    """dest as an owner reads it: relative to the project, or under ~ for personal folders."""
    for base, prefix in ((p["root"], ""), (p["home"], "~/")):
        if p["scope"] != "personal" or prefix:
            try:
                return prefix + Path(dest).relative_to(base).as_posix()
            except ValueError:
                pass
    return dest


def preview(p):
    """The plan in plain language, for an owner to review before anyone installs it."""
    names = {"personal": "personal scope", "project": "project scope",
             "organization": "organization-managed scope"}
    scope = names.get(p["scope"], "no scope given, so the compatibility default")
    who, enforced = audience(p)
    out = [f"Pack {p['pack']} {p['version']}, {scope}", "", f"Who it reaches: {who}"]
    if p["scope"] == "project":
        out.append(f"Where it goes: {p['root']}")
    elif p["scope"] == "personal":
        out.append(f"Where it goes: {p['home']}")
    elif p["scope"] is None:
        out.append(f"Where it goes: skills to {p['home']}, as before --scope existed; everything else to {p['root']}")
    if p["components"]:
        out += ["", "What it brings, with the digest of what would be copied (the pack's version is a "
                "label, not proof of contents):"]
        for c in p["components"]:
            extra = f", included because {c['needed_by']} needs it" if c["needed_by"] else ""
            what = "knowledge-hive's template" if c["kind"] == "knowledge" else f"{SINGULAR[c['kind']]} {c['name']}"
            out.append(f"  {what}  {c['digest'][:19]}…{extra}")
    if p["entries"]:
        out += ["", "What it would write:"]
        for e in p["entries"]:
            hs = f" ({', '.join(e['harnesses'])})" if e["harnesses"] else ""
            why = f": {e['why']}" if e["why"] else ""
            out.append(f"  {e['action']:<9} {shown(p, e['dest'])}{hs}{why}")
    if conflicts(p):
        out += ["", f"Conflicts: {len(conflicts(p))}. The install is refused unless you pass --replace, "
                "which overwrites them."]
    if p["unsupported"]:
        out += ["", "Unsupported, so the install is refused; nothing falls back to a broader place:"]
        out += [f"  {u}" for u in p["unsupported"]]
    out += ["", f"Enforcement: {enforced}"]
    if p["setup"]:
        out += ["Setup still needed:"] + [f"  {s}" for s in p["setup"]]
    if p["scope"] != "organization" and not p["unsupported"]:
        out.append(f"Record: {shown(p, p['record'])} will hold what was installed where, with digests.")
    out += ["", "This preview changes nothing. Installing is a separate step."]
    return "\n".join(out)


def write_record(p):
    """After an install: what this pack owns now, where, with the digest of what landed. Returns
    the record's path, or None when the pack owns nothing it installed."""
    entries = []
    for e in p["entries"]:
        if e["kind"] in OWNED and e["action"] != "manual":
            dest = Path(e["dest"])
            entries.append({"kind": e["kind"], "name": e["name"], "harnesses": e["harnesses"],
                            "dest": e["dest"], "digest": digest(dest) if dest.exists() else None,
                            "mode": "link" if is_link(dest) else "snapshot"})
    if not entries:
        return None  # knowledge and plans belong to the product once placed; nothing to record
    rec = Path(p["record"])
    rec.parent.mkdir(parents=True, exist_ok=True)
    rec.write_text(json.dumps({"pack": p["pack"], "version": p["version"], "scope": p["scope"],
                               "entries": entries}, indent=2) + "\n")
    return rec


def verify(record):
    """Whether what the record says was installed is still there, unchanged: [(dest, state)]."""
    rec = json.loads(Path(record).read_text())
    out = []
    for e in rec["entries"]:
        dest = Path(e["dest"])
        if is_link(dest):
            state = ("a development link: its content follows the source checkout, so it is never "
                     "the recorded snapshot")
        elif not dest.exists():
            state = "missing"
        elif digest(dest) != e["digest"]:
            state = "changed since install, so it is no longer what was recorded"
        else:
            state = "unchanged"
        out.append((e["dest"], state))
    return out
