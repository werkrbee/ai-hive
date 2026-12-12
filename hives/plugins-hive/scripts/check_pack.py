#!/usr/bin/env python3
"""Check plugins-hive packs: the one checker for a pack's structure and the names it uses.

A pack (packs/<name>/pack.json) must match schema/pack.schema.json, which allows no field
it doesn't describe, and every name it uses must exist: each skill, ruleset, MCP server,
persona and workflow plan in its hive, knowledge-hive's template when it asks for
knowledge, and each harness in harnesses.json. install.py runs the same check before it
changes anything.

A pass means the pack's internal structure is valid, and nothing more. It isn't Agent
Plugins conformance, evidence of how a client behaves, a decision about where the pack may
be installed, or an approval. Whether a skill's own references are complete is the skill
contract's check (skills-hive's skill_card.py), not this one.

Usage:
  python3 scripts/check_pack.py                 every pack under packs/
  python3 scripts/check_pack.py werkrbee-core   one pack
"""
import json
import re
import sys
from pathlib import Path

HIVE = Path(__file__).resolve().parent.parent
HIVES = HIVE.parent
SCHEMA = json.loads((HIVE / "schema" / "pack.schema.json").read_text())
SCOPE = ("internal structure only; not Agent Plugins conformance, client behavior, "
         "install scope or approval")
# What each artifact field names, as the file that must exist in its hive.
ARTIFACTS = {
    "skills": ("skills-hive", "skills/{}/SKILL.md"),
    "rules": ("rules-hive", "rules/{}/AGENTS.md"),
    "agents": ("agents-hive", "agents/{}/agent.md"),
    "workflows": ("workflows-hive", "workflows/{}/workflow.json"),
}
HARNESS_FIELDS = ("skills", "rules", "mcp", "agents")
TYPES = {"object": dict, "array": list, "string": str, "boolean": bool}


def shape(value, schema, where, defs, err, noun="a pack field"):
    """The subset of JSON Schema the pack schema and the pinned Agent Plugins schemas use."""
    if "$ref" in schema:
        schema = {**defs[schema["$ref"].rsplit("/", 1)[1]],
                  **{k: v for k, v in schema.items() if k != "$ref"}}
    if "oneOf" in schema:
        fits = []
        for option in schema["oneOf"]:
            errs = []
            shape(value, option, where, defs, errs.append, noun)
            fits.append(not errs)
        if fits.count(True) != 1:
            err(f"{where} matches {fits.count(True)} of the {len(fits)} allowed forms, not exactly one")
        return
    if "const" in schema and value != schema["const"]:
        return err(f"{where} must be {schema['const']!r}")
    kind = schema.get("type")
    if kind and (not isinstance(value, TYPES[kind]) or (kind != "boolean" and isinstance(value, bool))):
        return err(f"{where or 'the document'} must be {'an' if kind[0] in 'ao' else 'a'} {kind}")
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                err(f"{key} is required" if not where else f"{where}.{key} is required")
        props, extra = schema.get("properties", {}), schema.get("additionalProperties")
        banned = schema.get("propertyNames", {}).get("not", {}).get("enum", [])
        for key, v in value.items():
            at = f"{where}.{key}" if where else key
            if key in banned:
                err(f"{at} isn't allowed")
            if key in props:
                shape(v, props[key], at, defs, err, noun)
            elif extra is False:
                err(f"{at} isn't {noun}; the schema describes {', '.join(k for k in props if k != '$schema')}")
            elif isinstance(extra, dict):
                shape(v, extra, at, defs, err, noun)
    elif isinstance(value, list):
        if schema.get("uniqueItems") and len(set(map(json.dumps, value))) != len(value):
            err(f"{where} names something twice")
        for i, v in enumerate(value):
            shape(v, schema.get("items", {}), f"{where}[{i}]", defs, err, noun)
    elif isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            err(f"{where} is empty")
        if len(value) > schema.get("maxLength", len(value)):
            err(f"{where} is longer than {schema['maxLength']} characters")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            err(f"{where} {value!r} doesn't match {schema['pattern']}")


def harness_ids(registry):
    return {h["id"] for h in json.loads(Path(registry).read_text())["harnesses"]}


def former_ids(registry):
    """Each harness's former id (from before a rename) and its current id. A pack that
    names a former id is refused, not rewritten: changing what the pack names is a
    reviewed edit, and a rename never renews its approval."""
    return {old: h["id"] for h in json.loads(Path(registry).read_text())["harnesses"]
            for old in h.get("former_ids", [])}


def mcp_names(hives):
    names = set()
    for f in (Path(hives) / "mcp-hive" / "servers").glob("*/mcp.json"):
        names.add(json.loads(f.read_text()).get("name"))
    return names


def check(path, hives=HIVES, registry=None):
    """What is wrong with the pack at path, or []. hives is the directory holding the
    *-hive directories; the registry defaults to harnesses.json beside it."""
    path, hives = Path(path), Path(hives)
    registry = Path(registry) if registry else hives.parent / "harnesses.json"
    try:
        pack = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        return [f"can't read it: {e}"]
    errs = []
    shape(pack, SCHEMA, "", SCHEMA["$defs"], errs.append)
    if errs:
        return errs
    if pack["name"] != path.parent.name:
        errs.append(f"name {pack['name']!r} isn't its directory, {path.parent.name!r}")
    for field, (hive, pattern) in ARTIFACTS.items():
        for name in pack.get(field, []):
            if not (hives / hive / pattern.format(name)).is_file():
                errs.append(f"{field}: {name} isn't in {hive} ({pattern.format(name)})")
    if pack.get("mcp"):
        known = mcp_names(hives)
        errs += [f"mcp: {n} isn't a server in mcp-hive" for n in pack["mcp"] if n not in known]
    if pack.get("knowledge") and not (hives / "knowledge-hive" / "templates" / "knowledge").is_dir():
        errs.append("knowledge: knowledge-hive's template isn't there")
    if not registry.is_file():
        errs.append(f"the harness registry isn't at {registry}")
    else:
        known, renamed = harness_ids(registry), former_ids(registry)
        errs += [f"harnesses: {h} is now {renamed[h]}; name {renamed[h]} instead" if h in renamed
                 else f"harnesses: {h} isn't in harnesses.json" for h in pack["harnesses"] if h not in known]
    if not pack["harnesses"] and any(pack.get(f) for f in HARNESS_FIELDS):
        errs.append("harnesses is empty, but the pack names skills, rules, MCP servers or agents to install for them")
    return errs


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    paths = [HIVE / "packs" / n / "pack.json" for n in argv] or sorted(HIVE.glob("packs/*/pack.json"))
    failed = False
    for p in paths:
        for e in check(p):
            failed = True
            print(f"FAIL  {p.relative_to(HIVE)}: {e}")
    if not paths:
        print("FAIL  no packs found")
        return 1
    if not failed:
        print(f"OK  {len(paths)} pack{'s' * (len(paths) != 1)} valid ({SCOPE})")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
