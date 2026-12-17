#!/usr/bin/env python3
"""Export a pack as an Agent Plugins 1.0.0 package for one target, and report what carries.

The package is generated from the pack's canonical sources; nothing in it is a second,
hand-kept copy. It holds a root plugin.json, skills/<name>/ for each skill (with its
references, scripts and assets), mcp.json when a server carries, the license, and
provenance.json: each component's source and digest, the pinned schemas' digests and the
commit it came from.

Each component the pack names gets one of four answers for the target:
  portable core               Agent Plugins 1.0.0 standardizes it and the target documents it
  supported client extension  the target documents an equivalent in its extension namespace
  optional/omitted            left out on purpose, and nothing the pack needs goes with it
  required/unsupported        the pack needs it and the target has no documented equivalent
Rules, agents and workflows are controls: a ruleset is the pack's ground rules, an agent's
tool limits are a data boundary, and a plan carries its approval gates. When one would be
lost, the target isn't qualified and nothing is written. A README note or an ignored
extension isn't enforcement. Knowledge is a product's own state and is always omitted.

Three levels are reported apart:
  static validation  the package against the pinned schemas (schema/agent-plugins/1.0.0),
                     the specification's normative rules and the Agent Skills constraints
  simulated loading  a scripted loader that follows the specification's discovery and
                     failure rules with the target's documented support; it proves nothing
                     about the client
  native behavior    a real load in the client, which this export never claims; each target
                     profile records it as not verified
Package-format validity and a usable configuration are separate answers.

Nothing is fetched: the schemas are pinned and the target profiles (targets/<harness>.json)
record what each client documents, with sources and the date checked. No MCP endpoint is
contacted. Nothing is published or distributed; --out writes a local directory, and only
for a qualified target.

Usage:
  python3 scripts/export_pack.py werkrbee-core --target codex
  python3 scripts/export_pack.py my-pack --target grok-build --out /path/to/new-dir
  python3 scripts/export_pack.py --check     the pinned schemas and the target profiles
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
HIVE = HERE.parent
HIVES = HIVE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HIVES / "skills-hive" / "scripts"))
import check_pack  # noqa: E402
import install_plan  # noqa: E402
import skill_card  # noqa: E402

PINNED = HIVE / "schema" / "agent-plugins" / "1.0.0"
PIN = json.loads((PINNED / "pin.json").read_text())
PLUGIN_SCHEMA = json.loads((PINNED / "plugin.schema.json").read_text())
MCP_SCHEMA = json.loads((PINNED / "mcp.schema.json").read_text())
TARGETS = HIVE / "targets"
CONTROLS = {"rules": "a ruleset is the pack's ground rules",
            "agents": "an agent's tool limits are a data boundary",
            "workflows": "a plan carries its approval gates"}
SKILL_NAME = re.compile(r"^(?!.*--)[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")
NAMESPACE = re.compile(r"^[a-z0-9-]+(?:\.[a-z0-9-]+)+$")
NOT_STRING = re.compile(r"^(?:true|false|yes|no|on|off|null|~|[-+]?\d+(?:\.\d+)?)$", re.I)
REFERENCE = re.compile(r"(?<![\w/.-])((?:references|scripts|assets)/[A-Za-z0-9._/-]*[A-Za-z0-9_/-])")
PLACEHOLDER = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
LOOPBACK = {"localhost", "127.0.0.1", "::1"}
TRANSPORTS = ("stdio", "streamable-http", "sse")


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# Target profiles.

def profile_errors(name, prof, registry):
    """What is wrong with a target profile: support is claimed only with a source and a date."""
    errs = []
    ids = {h["id"] for h in registry["harnesses"]}
    if prof.get("harness") != name or name not in ids:
        errs.append(f"harness must be {name!r}, a harness in harnesses.json")
    for key in ("checked", "level", "sources", "format", "components", "extensions", "not_carried", "native"):
        if key not in prof:
            errs.append(f"{key} is required")
    if errs:
        return errs
    if not prof["sources"] or not re.match(r"^\d{4}-\d{2}-\d{2}$", prof["checked"]):
        errs.append("support needs sources and the date they were checked")
    if prof["format"].get("agent_plugins") != PIN["version"] or not prof["format"].get("evidence"):
        errs.append(f"format must name Agent Plugins {PIN['version']} with evidence")
    for kind, c in prof["components"].items():
        if kind not in ("skills", "mcp") or c.get("support") != "portable" or not c.get("evidence"):
            errs.append(f"components.{kind}: Agent Plugins 1.0.0 standardizes only skills and mcp, "
                        "each claimed as portable with evidence")
    errs += transport_errors(prof["components"].get("mcp"))
    for kind, e in prof["extensions"].items():
        if not NAMESPACE.match(e.get("namespace", "")) or not e.get("evidence") or not e.get("source"):
            errs.append(f"extensions.{kind}: an extension needs a reverse-domain namespace, evidence and a source")
    if not prof["native"].startswith("not verified") and not prof.get("native_runs"):
        errs.append("native behavior is claimed without a recorded run")
    return errs


def transport_errors(mcp):
    """A transport is claimed to load, or not to, only with a quote, a source and a date (#464)."""
    if not mcp:
        return []
    errs, listed = [], {}
    for key in ("transports", "unsupported"):
        for t in mcp.get(key, []):
            if t not in TRANSPORTS:
                errs.append(f"components.mcp.{key}: {t!r} isn't an Agent Plugins transport ({', '.join(TRANSPORTS)})")
            if t in listed:
                errs.append(f"components.mcp: {t} is in both transports and unsupported")
            listed[t] = key
    for t in listed:
        e = mcp.get("transport_evidence", {}).get(t, {})
        if not e.get("quote") or not str(e.get("source", "")).startswith("https://"):
            errs.append(f"components.mcp: {t} needs transport_evidence with a quote and an https source")
    extra = set(mcp.get("transport_evidence", {})) - set(listed)
    if extra:
        errs.append(f"components.mcp.transport_evidence names {', '.join(sorted(extra))}, which no list claims")
    if listed and not re.match(r"^\d{4}-\d{2}-\d{2}$", str(mcp.get("transports_checked", ""))):
        errs.append("components.mcp: transports need the date they were checked (transports_checked)")
    return errs


def load_profile(name, targets=TARGETS, registry=None):
    path = Path(targets) / f"{name}.json"
    if not path.is_file():
        return None, [f"no target profile {path.name}; known: {', '.join(p.stem for p in sorted(Path(targets).glob('*.json')))}"]
    prof = json.loads(path.read_text())
    reg = json.loads(Path(registry or HIVES.parent / "harnesses.json").read_text())
    return prof, profile_errors(name, prof, reg)


# Components.

def classify(kind, profile):
    """(category, reason) for one kind of component on one target."""
    if kind == "knowledge":
        return "optional/omitted", ("a product's knowledge/ is its own state, started in the project by "
                                    "knowledge-hive's installer; a package doesn't carry it")
    comp = profile["components"].get(kind)
    if comp:
        return "portable core", f"Agent Plugins 1.0.0 standardizes it; {profile['harness']}: {comp['evidence']}"
    ext = profile["extensions"].get(kind)
    if ext:
        return "supported client extension", f"{ext['namespace']}/: {ext['evidence']}"
    return "required/unsupported", profile["not_carried"].get(
        kind, "Agent Plugins 1.0.0 has no component for it and the target documents no equivalent")


def packaging(hives):
    """mcp-hive's record of servers that can't be carried in a package, and why (#463)."""
    path = Path(hives) / "mcp-hive" / "packaging.json"
    return json.loads(path.read_text())["servers"] if path.is_file() else {}


def mcp_entry(name, hives, profile=None):
    """(entry, problem): an mcp-hive server as an Agent Plugins mcp.json entry. The standard's
    ${PLUGIN_ROOT} and ${PLUGIN_DATA} count as expanded unless the target's profile lists them
    under components.mcp.unexpanded, as Grok Build's does."""
    spec = json.loads(install_plan.sources("mcp", name, hives).read_text())
    if "discovery" in spec:
        return None, "its endpoint comes from a Server Card fetched at install time, which an offline export can't resolve"
    if spec.get("transport") != "stdio":
        return None, f"its transport {spec.get('transport')!r} isn't mapped to Agent Plugins"
    c = spec["config"]
    entry = {"type": "stdio", "command": c["command"], "args": list(c.get("args", []))}
    if c.get("env"):
        entry["env"] = dict(c["env"])
    record = packaging(hives).get(name)
    if record and not record.get("carries", True):
        return entry, f"{record['reason']} (mcp-hive/packaging.json, checked {record['checked']})"
    used = {v for s in entry["args"] + list(entry.get("env", {}).values()) for v in PLACEHOLDER.findall(s)}
    unexpanded = set(((profile or {}).get("components", {}).get("mcp") or {}).get("unexpanded", []))
    other = sorted(used - ({"PLUGIN_ROOT", "PLUGIN_DATA"} - unexpanded))
    if other and set(other) <= unexpanded:
        return entry, (f"it needs {', '.join('${' + v + '}' for v in other)}, which {profile['harness']} "
                       "doesn't expand in mcp.json, so the server would get the literal text")
    if other:
        return entry, (f"it needs {', '.join('${' + v + '}' for v in other)}, which Agent Plugins never expands, "
                       "so the server would get the literal text")
    return entry, None


def outside_links(src):
    """Links in a source folder that lead outside it: they can't be exported unchanged."""
    out = []
    for dirpath, dirs, files in os.walk(src):
        for n in dirs + files:
            p = Path(dirpath) / n
            if p.is_symlink() and not install_plan.inside(p, src):
                out.append(f"{p.relative_to(src)} links outside the skill, to {os.path.realpath(p)}; "
                           "a link to an outside source can't be exported unchanged")
    return out


def skill_license(src):
    return skill_card.frontmatter(src / "SKILL.md").get("license") or None


# Static validation.

def metadata_errors(md):
    """Agent Skills metadata is a map of string keys to string values."""
    errs, inside_block = [], False
    for line in md.read_text().splitlines()[1:]:
        if line.strip() == "---":
            break
        if not line.startswith(" "):
            inside_block = line.split(":", 1)[0] == "metadata"
            if inside_block and line.split(":", 1)[1].strip():
                errs.append("metadata must be a map of string keys to string values")
            continue
        m = re.match(r"^\s+([^:#]+):\s*(.*)$", line)
        val = m.group(2).strip() if m else ""
        if inside_block and m and NOT_STRING.match(val):
            what = ("a number" if re.match(r"^[-+]?\d", val) else
                    "null" if val.lower() in ("null", "~") else "a boolean")
            errs.append(f"metadata.{m.group(1).strip()} is {val}, which YAML reads as {what}; "
                        "Agent Skills wants string values")
    return errs


def skill_errors(skill, root):
    """A bundled skill against the Agent Skills constraints, and the files it names."""
    md = skill / "SKILL.md"
    if not install_plan.inside(md, root):
        return ["SKILL.md leads outside the package"]
    fm = skill_card.frontmatter(md)
    errs = []
    name, desc = fm.get("name", ""), fm.get("description", "")
    if not (1 <= len(name) <= 64 and SKILL_NAME.match(name)):
        errs.append(f"name {name!r} isn't 1-64 of a-z, 0-9 and single hyphens")
    if name != skill.name:
        errs.append(f"name {name!r} doesn't match its directory {skill.name!r}")
    if not 1 <= len(desc) <= 1024:
        errs.append(f"description is {len(desc)} characters; Agent Skills allows 1-1024")
    if "compatibility" in fm and not 1 <= len(fm["compatibility"]) <= 500:
        errs.append("compatibility must be 1-500 characters")
    errs += metadata_errors(md)
    texts = [md] + sorted((skill / "references").glob("*.md"))
    for t in texts:
        for ref in sorted(set(REFERENCE.findall(t.read_text()))):
            p = skill / ref
            if not install_plan.inside(p, skill):
                errs.append(f"{ref}, named in {t.relative_to(skill)}, leads outside the skill")
            elif not p.exists():
                errs.append(f"{ref}, named in {t.relative_to(skill)}, isn't in the package")
    card = skill_card.CARDS / f"{skill.name}.json"
    if card.is_file():
        errs += skill_card.refs_errors(skill_card.load(card), skill)
    return errs


def server_errors(name, entry, root):
    """One mcp.json entry against the pinned schema and the specification's rules."""
    errs = []
    check_pack.shape(entry, MCP_SCHEMA["$defs"]["server"], f"mcpServers.{name}", MCP_SCHEMA["$defs"],
                     errs.append, "a server field")
    if errs or not isinstance(entry, dict):
        return errs
    if entry["type"] == "stdio":
        cmd = entry["command"]
        if re.search(r"\s", cmd):
            errs.append(f"command {cmd!r} must be one executable token, not a shell string")
        elif "/" in cmd and not (cmd.startswith("./") and install_plan.inside(root / cmd, root)):
            errs.append(f"command {cmd!r} must be a bare name or a ./ path inside the package")
        cwd = entry.get("cwd", "")
        if cwd.startswith("./") and not install_plan.inside(root / cwd, root):
            errs.append(f"cwd {cwd!r} leads outside the package")
    else:
        u = urlsplit(entry["url"])
        if u.scheme not in ("http", "https") or not u.hostname:
            errs.append("url must be an absolute HTTP or HTTPS URL")
        elif u.username or u.password or u.fragment:
            errs.append("url must have no user information or fragment")
        elif u.scheme == "http" and u.hostname not in LOOPBACK:
            errs.append("url must use HTTPS for a host that isn't loopback")
        lower = [h.lower() for h in entry.get("headers", {})]
        if len(set(lower)) != len(lower):
            errs.append("headers names a header twice, differing only by case")
    return errs


def mcp_doc_errors(mcp, plugin):
    """(errors, document) for mcp.json as a whole; any error disables MCP for the package."""
    if not mcp.is_file():
        return ["mcp.json isn't a file"], None
    try:
        doc = json.loads(mcp.read_text())
    except ValueError as e:
        return [f"mcp.json isn't JSON: {e}"], None
    if not isinstance(doc, dict):
        return ["mcp.json must be an object"], None
    errs = []
    if doc.get("$schema") != MCP_SCHEMA["properties"]["$schema"]["const"]:
        errs.append(f"$schema must be {MCP_SCHEMA['properties']['$schema']['const']!r}")
    if not isinstance(doc.get("mcpServers"), dict):
        errs.append("mcpServers is required and must be an object")
    errs += [f"{k} isn't an mcp.json field" for k in doc if k not in ("$schema", "mcpServers")]
    version = str(plugin.get("$schema", "")).split("/")[-2:-1] if isinstance(plugin, dict) else []
    if str(doc.get("$schema", "")).split("/")[-2:-1] != version:
        errs.append("mcp.json targets a different Agent Plugins version than plugin.json")
    return errs, (None if errs else doc)


def validate(bundle):
    """Static validation of a package directory. Each list is empty when that part is valid:
    plugin (fatal to the whole package), mcp (disables MCP), servers and skills (each skips
    only itself), and paths (links that escape the package)."""
    root = Path(bundle)
    v = {"plugin": [], "mcp": [], "servers": {}, "skills": {}, "skill_location": [], "paths": []}
    for dirpath, dirs, files in os.walk(root):
        for n in dirs + files:
            p = Path(dirpath) / n
            if p.is_symlink() and not install_plan.inside(p, root):
                v["paths"].append(f"{p.relative_to(root)} leads outside the package")
    manifest = root / "plugin.json"
    if not manifest.is_file() or not install_plan.inside(manifest, root):
        v["plugin"].append("plugin.json is missing or leads outside the package")
        return v
    try:
        plugin = json.loads(manifest.read_text())
    except ValueError as e:
        v["plugin"].append(f"plugin.json isn't JSON: {e}")
        return v
    check_pack.shape(plugin, PLUGIN_SCHEMA, "", PLUGIN_SCHEMA.get("$defs", {}), v["plugin"].append, "a manifest field")
    mcp = root / "mcp.json"
    if mcp.exists():
        v["mcp"], doc = mcp_doc_errors(mcp, plugin)
        for name, entry in (doc or {}).get("mcpServers", {}).items():
            errs = server_errors(name, entry, root)
            if errs:
                v["servers"][name] = errs
    skills = root / "skills"
    if skills.exists() and not skills.is_dir():
        v["skill_location"].append("skills isn't a directory")
    elif skills.is_dir():
        for d in sorted(skills.iterdir()):
            if d.is_dir() and (d / "SKILL.md").is_file():
                errs = skill_errors(d, root)
                if errs:
                    v["skills"][d.name] = errs
    return v


def static_errors(v):
    out = [f"plugin.json: {e}" for e in v["plugin"]] + [f"mcp.json: {e}" for e in v["mcp"]]
    out += [f"MCP server {n}: {e}" for n, es in v["servers"].items() for e in es]
    out += [f"skills/: {e}" for e in v["skill_location"]]
    out += [f"skill {n}: {e}" for n, es in v["skills"].items() for e in es]
    return out + [f"path: {e}" for e in v["paths"]]


def simulate_load(bundle, profile, v=None):
    """What a client following the specification would load, given the target's documented
    support. A script, not the client: it proves nothing about native behavior."""
    v = v or validate(bundle)
    root = Path(bundle)
    out = {"plugin": "rejected" if v["plugin"] else "loaded", "skills": [], "skipped": [], "mcp": []}
    if v["plugin"]:
        return out
    if not v["skill_location"] and (root / "skills").is_dir():
        for d in sorted((root / "skills").iterdir()):
            if d.is_dir() and (d / "SKILL.md").is_file():
                (out["skipped"] if d.name in v["skills"] else out["skills"]).append(d.name)
    if (root / "mcp.json").exists():
        if v["mcp"]:
            out["mcp"].append(("all", "MCP disabled for the package: " + "; ".join(v["mcp"])))
        else:
            mcp = profile["components"].get("mcp", {})
            for name, entry in json.loads((root / "mcp.json").read_text())["mcpServers"].items():
                t = entry["type"]
                if name in v["servers"]:
                    out["mcp"].append((name, "skipped: invalid entry"))
                elif "mcp" not in profile["components"]:
                    out["mcp"].append((name, "ignored: the target documents no MCP support"))
                elif t in mcp.get("transports", []):
                    out["mcp"].append((name, f"would load over {t}, which the target documents for a plugin"))
                elif t in mcp.get("unsupported", []):
                    out["mcp"].append((name, f"skipped: the target documents that {t} doesn't load from a plugin"))
                else:
                    # Silence isn't a refusal: a transport the docs don't name stays an open question.
                    out["mcp"].append((name, f"offered; whether {t} loads from a plugin isn't documented"))
    return out


# Export.

def build(pack, comps, bundle, hives, profile):
    """Write the package for the components that carry."""
    bundle.mkdir(parents=True)
    lic_file = hives / "skills-hive" / "LICENSE"
    plugin = {"$schema": PLUGIN_SCHEMA["properties"]["$schema"]["const"], "name": pack["name"],
              "version": pack["version"], "description": pack["description"]}
    if lic_file.is_file() and lic_file.read_text().startswith("MIT License"):
        plugin["license"] = "MIT"
        shutil.copy2(lic_file, bundle / "LICENSE")
    (bundle / "plugin.json").write_text(json.dumps(plugin, indent=2) + "\n")
    servers = {}
    for c in comps:
        if c["category"] == "portable core" and c["kind"] == "skills":
            shutil.copytree(install_plan.sources("skills", c["name"], hives), bundle / "skills" / c["name"],
                            symlinks=True, ignore=shutil.ignore_patterns("__pycache__", ".DS_Store"))
        elif c["category"] == "portable core" and c["kind"] == "mcp":
            servers[c["name"]] = c.pop("entry")
        elif c["category"] == "supported client extension":
            ns = profile["extensions"][c["kind"]]["namespace"]
            src = install_plan.sources(c["kind"], c["name"], hives)
            dest = bundle / ns / c["kind"] / c["name"]
            if src.is_dir():
                shutil.copytree(src, dest, symlinks=True)
            else:
                dest.mkdir(parents=True)
                shutil.copy2(src, dest / src.name)
    if servers:
        (bundle / "mcp.json").write_text(json.dumps(
            {"$schema": MCP_SCHEMA["properties"]["$schema"]["const"], "mcpServers": servers}, indent=2) + "\n")
    try:
        commit = subprocess.run(["git", "-C", str(hives), "rev-parse", "HEAD"], capture_output=True,
                                text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        commit = None
    (bundle / "provenance.json").write_text(json.dumps({
        "generated_by": "hives/plugins-hive/scripts/export_pack.py",
        "pack": pack["name"], "version": pack["version"], "target": profile["harness"],
        "agent_plugins": PIN["version"], "commit": commit,
        "schemas": {n: f["sha256"] for n, f in PIN["files"].items()},
        "components": [{k: c[k] for k in ("kind", "name", "category", "source", "digest", "license")}
                       for c in comps if c["category"] in ("portable core", "supported client extension")],
    }, indent=2) + "\n")


def export(pack_path, target, out=None, hives=HIVES, targets=TARGETS, registry=None):
    """The export report for the pack at pack_path on target; writes out only when qualified."""
    pack_path, hives = Path(pack_path), Path(hives)
    r = {"pack": pack_path.parent.name, "target": target, "agent_plugins": PIN["version"],
         "components": [], "static": [], "simulated": None, "native": None,
         "format_valid": False, "qualified": False, "written": None, "problems": []}
    errs = check_pack.check(pack_path, hives, registry)
    if errs:
        r["problems"] = [f"pack: {e}" for e in errs]
        return r
    profile, perrs = load_profile(target, targets, registry)
    if perrs:
        r["problems"] = [f"target {target}: {e}" for e in perrs]
        return r
    pack = json.loads(pack_path.read_text())
    r.update(version=pack["version"], checked=profile["checked"], native=profile["native"])
    names, needed = install_plan.closure(pack)
    for kind in install_plan.KINDS:
        for name in names[kind]:
            src = install_plan.sources(kind, name, hives)
            cat, why = classify(kind, profile)
            c = {"kind": kind, "name": name, "category": cat, "reason": why, "control": kind in CONTROLS,
                 "source": str(src.relative_to(hives.parent)) if src.is_relative_to(hives.parent) else str(src),
                 "digest": install_plan.digest(src), "needed_by": needed.get(name),
                 "license": skill_license(src) if kind == "skills" else None}
            if cat == "portable core" and kind == "skills":
                links = outside_links(src)
                if links:
                    c["category"], c["reason"] = "required/unsupported", "; ".join(links)
            if cat == "portable core" and kind == "mcp":
                c["entry"], problem = mcp_entry(name, hives, profile)
                if problem:
                    c["category"], c["reason"] = "required/unsupported", problem
                    c.pop("entry")
            r["components"].append(c)
    with tempfile.TemporaryDirectory() as tmp:
        bundle = Path(tmp) / pack["name"]
        build(pack, r["components"], bundle, hives, profile)
        v = validate(bundle)
        r["static"] = static_errors(v)
        r["simulated"] = simulate_load(bundle, profile, v)
        r["format_valid"] = not r["static"]
        lost = [c for c in r["components"] if c["category"] == "required/unsupported"]
        r["qualified"] = r["format_valid"] and not lost
        if out and r["qualified"]:
            out = Path(out)
            if out.exists() and any(out.iterdir()):
                r["problems"].append(f"{out} isn't empty; nothing was written")
            else:
                shutil.copytree(bundle, out, symlinks=True, dirs_exist_ok=True)
                r["written"] = str(out)
    return r


def render(r):
    """The report in plain language."""
    if r["problems"] and not r["components"]:
        return "\n".join([f"Export {r['pack']} for {r['target']}: refused."] + [f"  {p}" for p in r["problems"]])
    out = [f"Export {r['pack']} {r['version']} as Agent Plugins {r['agent_plugins']} for {r['target']} "
           f"(its documentation, checked {r['checked']})", "", "Components:"]
    for c in r["components"]:
        what = "knowledge-hive's template" if c["kind"] == "knowledge" else f"{install_plan.SINGULAR[c['kind']]} {c['name']}"
        tags = [t for t in (c["license"], "control" if c["control"] else None,
                            f"brought by {c['needed_by']}" if c["needed_by"] else None) if t]
        out.append(f"  {c['category']:<27} {what}  {c['digest'][:19]}…" + (f"  ({', '.join(tags)})" if tags else ""))
        out.append(f"  {'':<27} {c['reason']}")
    out += ["", "Static validation (pinned schemas, the specification's rules, Agent Skills): "
            + ("pass" if not r["static"] else "fail")]
    out += [f"  {e}" for e in r["static"]]
    s = r["simulated"]
    out += ["", f"Simulated loading on {r['target']} (a scripted loader; proves nothing about the client):",
            f"  plugin: {s['plugin']}",
            f"  skills that would load: {', '.join(s['skills']) or 'none'}"]
    if s["skipped"]:
        out.append(f"  skills skipped as invalid: {', '.join(s['skipped'])}")
    out += [f"  MCP {n}: {state}" for n, state in s["mcp"]]
    out += ["", f"Native behavior on {r['target']}: {r['native']}.", ""]
    out.append("Package format: " + ("valid." if r["format_valid"] else "not valid."))
    lost = [c for c in r["components"] if c["category"] == "required/unsupported"]
    if r["qualified"]:
        out.append(f"Usable configuration on {r['target']}: qualified on documented support; native loading not verified.")
    else:
        why = []
        controls = [c for c in lost if c["control"]]
        if controls:
            why.append("a required control would be lost (" + ", ".join(
                f"{install_plan.SINGULAR[c['kind']]} {c['name']}: {CONTROLS[c['kind']]}" for c in controls)
                + "), and a README note or an ignored extension isn't enforcement")
        others = [c for c in lost if not c["control"]]
        if others:
            why.append("required components can't carry: " + ", ".join(
                f"{install_plan.SINGULAR[c['kind']]} {c['name']}" for c in others))
        if not r["format_valid"]:
            why.append("the package doesn't pass static validation")
        out.append(f"Usable configuration on {r['target']}: refused, because " + "; ".join(why) + ".")
    out += [f"  {p}" for p in r["problems"]]
    out.append(f"Written to {r['written']}." if r["written"] else "Nothing was written.")
    return "\n".join(out)


def check(targets=TARGETS, registry=None):
    """The pinned schemas match their recorded digests, and every target profile is valid."""
    errs = []
    for name, f in PIN["files"].items():
        p = PINNED / name
        if not p.is_file() or sha256(p) != f["sha256"]:
            errs.append(f"schema/agent-plugins/1.0.0/{name} doesn't match its pinned digest")
    profiles = sorted(Path(targets).glob("*.json"))
    for p in profiles:
        errs += [f"targets/{p.name}: {e}" for e in load_profile(p.stem, targets, registry)[1]]
    return errs, len(profiles)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Export a pack as an Agent Plugins 1.0.0 package for one target.")
    ap.add_argument("pack", nargs="?", help="Pack name under packs/")
    ap.add_argument("--target", help="A target profile under targets/, e.g. codex or grok-build")
    ap.add_argument("--out", help="An empty or new directory to write the package to, only if the target qualifies")
    ap.add_argument("--json", action="store_true", help="Print the report as JSON")
    ap.add_argument("--check", action="store_true", help="Check the pinned schemas and the target profiles")
    args = ap.parse_args(argv)
    if args.check:
        errs, n = check()
        for e in errs:
            print(f"FAIL  {e}")
        if not errs:
            print(f"OK  pinned Agent Plugins {PIN['version']} schemas and {n} export targets valid "
                  "(documented support only; native loading not verified)")
        return 1 if errs else 0
    if not args.pack or not args.target:
        ap.error("name a pack and a --target, or pass --check")
    r = export(HIVE / "packs" / args.pack / "pack.json", args.target, args.out)
    print(json.dumps(r, indent=2) if args.json else render(r))
    return 0 if r["qualified"] else 1


if __name__ == "__main__":
    sys.exit(main())
