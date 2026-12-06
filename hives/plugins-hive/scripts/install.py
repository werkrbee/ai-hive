#!/usr/bin/env python3
"""Install a plugins-hive pack — one command that fans out to the hives it names.

A pack is a manifest (packs/<name>/pack.json) that names which skills, rules,
MCP servers, and agents to install, and for which harnesses, whether to start the
product's knowledge/ directory, and which workflow plans to place in it. This
installer resolves the sibling hives (ai-hive's hives/) and invokes each hive's own
installer, so the whole House ships together.

Before it runs any of them it checks the pack with check_pack.py, the one checker for
schema/pack.schema.json and the names a pack uses, so a misspelled field or a missing
skill, ruleset, server, persona, plan or harness stops the install before anything in
the product changes.

Usage:
  python3 scripts/install.py werkrbee-core --dir /path/to/project
  python3 scripts/install.py werkrbee-core --dry-run
  python3 scripts/install.py werkrbee-core --hives-dir ~/src/ai-hive/hives
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_pack  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent


def resolve_hives_dir(override):
    if override:
        return Path(override).expanduser().resolve()
    # Prefer ./hives, else sibling dirs next to plugins-hive (ai-hive's hives/ layout).
    if (REPO_ROOT / "hives").is_dir():
        return REPO_ROOT / "hives"
    return REPO_ROOT.parent


def run(cmd, dry):
    printable = " ".join(str(c) for c in cmd)
    print(f"$ {printable}", flush=True)
    if dry:
        return
    subprocess.run(cmd, check=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Install a plugins-hive pack across the hives it names.")
    ap.add_argument("pack", nargs="?", default="werkrbee-core", help="Pack name under packs/ (default: werkrbee-core)")
    ap.add_argument("--dir", default=".", help="Project directory for rules/mcp/agents/knowledge/workflows (default: current)")
    ap.add_argument("--hives-dir", default="", help="Directory containing the *-hive dirs, e.g. ai-hive's hives/ (default: ./hives or sibling dirs)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    manifest_path = REPO_ROOT / "packs" / args.pack / "pack.json"
    if not manifest_path.is_file():
        print(f"pack not found: {manifest_path}", file=sys.stderr)
        sys.exit(1)
    hives_dir = resolve_hives_dir(args.hives_dir)
    errs = check_pack.check(manifest_path, hives_dir)
    if errs:
        for e in errs:
            print(f"{manifest_path}: {e}", file=sys.stderr)
        print(f"Nothing was installed. Every hive ships in the ai-hive monorepo; run this from its "
              f"hives/plugins-hive, or pass --hives-dir pointing at its hives/ (looked in {hives_dir}).",
              file=sys.stderr)
        sys.exit(1)
    pack = json.loads(manifest_path.read_text())
    workflows = pack.get("workflows", [])
    harnesses = pack.get("harnesses", [])
    hflags = []
    for h in harnesses:
        hflags += ["--harness", h]

    print(f"Installing pack '{pack['name']}' v{pack.get('version','?')}")
    print(f"  harnesses: {', '.join(harnesses)}")
    print(f"  hives dir: {hives_dir}\n")

    # 1) skills (global capabilities)
    if pack.get("skills"):
        d = hives_dir / "skills-hive"
        cmd = ["bash", str(d / "scripts/install.sh"), "--global"] + hflags
        for s in pack["skills"]:
            cmd += ["--skill", s]
        run(cmd, args.dry_run)

    # 2) rules (per-project instruction files; one call per ruleset)
    if pack.get("rules"):
        d = hives_dir / "rules-hive"
        for r in pack["rules"]:
            cmd = ["bash", str(d / "scripts/install.sh"), "--dir", args.dir, "--ruleset", r] + hflags
            run(cmd, args.dry_run)

    # 3) mcp (tool configs merged into the project)
    if pack.get("mcp"):
        d = hives_dir / "mcp-hive"
        cmd = ["python3", str(d / "scripts/install.py"), "--dir", args.dir] + hflags
        for s in pack["mcp"]:
            cmd += ["--server", s]
        run(cmd, args.dry_run)

    # 4) agents (personas rendered into the project)
    if pack.get("agents"):
        d = hives_dir / "agents-hive"
        cmd = ["python3", str(d / "scripts/install.py"), "--dir", args.dir] + hflags
        for a in pack["agents"]:
            cmd += ["--agent", a]
        run(cmd, args.dry_run)

    # 5) knowledge (the product's knowledge/ directory, started from the template; never overwritten)
    if pack.get("knowledge"):
        d = hives_dir / "knowledge-hive"
        cmd = ["python3", str(d / "scripts/install.py"), "--dir", args.dir]
        run(cmd + (["--dry-run"] if args.dry_run else []), False)

    # 6) workflows (plans placed in the product's workflows/; the engine runs from ai-hive)
    if workflows:
        d = hives_dir / "workflows-hive"
        cmd = ["python3", str(d / "scripts/install.py"), "--dir", args.dir]
        for w in workflows:
            cmd += ["--workflow", w]
        run(cmd + (["--dry-run"] if args.dry_run else []), False)

    print()
    print(f"Pack '{pack['name']}' installed.")


if __name__ == "__main__":
    main()
