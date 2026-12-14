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

Then it builds the installation plan (install_plan.py) and prints it: the scope, who that
reaches, every component and dependency with its digest, each destination and what writing
there would do. A scope a harness can't honor, or a write that would overwrite something
this pack didn't install, refuses the whole install before anything is written; --replace
accepts the overwrites. --scope personal or project chooses where everything goes, and is
required: the earlier default, which put skills in personal folders and the rest in --dir,
wrote into a project without asking for an approval, so it's gone. After an install it
records what landed where, with digests; --verify compares the install with that record.

A shared scope (project, and organization once a harness records one) installs only a
package a person approved for that use and audience: install.py asks package_approval.py the
same question status answers, and refuses to write while anything holds the use back, such
as a missing, denied, stale or revoked approval, or an answer the audit log doesn't back.
--target, --use and --audience name the approval. --scope personal is unchanged.

Usage:
  python3 scripts/install.py werkrbee-core --scope project --dir /path/to/project \
    --target codex --use "Outcome discovery in the web team's project" --audience proj_web
  python3 scripts/install.py werkrbee-core --scope personal --dry-run
  python3 scripts/install.py werkrbee-core --scope project --dir /path/to/project --verify
  python3 scripts/install.py werkrbee-core --scope personal --hives-dir ~/src/ai-hive/hives
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_pack  # noqa: E402
import install_plan  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent
SHARED = ("project", "organization")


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
    ap.add_argument("--dir", default=".", help="The project --scope project installs into (default: current)")
    ap.add_argument("--scope", choices=install_plan.SCOPES,
                    help="personal (your own folders) or project (--dir, once approved); organization is always unsupported. Required")
    ap.add_argument("--replace", action="store_true", help="Overwrite the conflicts the plan lists")
    ap.add_argument("--verify", action="store_true", help="Compare what is installed with the record of the last install, and change nothing")
    ap.add_argument("--hives-dir", default="", help="Directory containing the *-hive dirs, e.g. ai-hive's hives/ (default: ./hives or sibling dirs)")
    ap.add_argument("--dry-run", action="store_true")
    approval = ap.add_argument_group("approval", "what a shared-scope install checks first (package_approval.py)")
    approval.add_argument("--target", help="The export target the approval names, e.g. codex")
    approval.add_argument("--use", help="The use the approval covers, as it was requested")
    approval.add_argument("--audience", help="The audience the approval names, as an opaque ID")
    approval.add_argument("--state-dir", help="workflows-hive's run records (default: the engine's own)")
    approval.add_argument("--queue-dir", help="The review queue (default: queue/ beside --state-dir)")
    approval.add_argument("--audit", metavar="PATH", help="The audit log (default: audit.jsonl beside --state-dir)")
    args = ap.parse_args(argv)
    if args.scope is None:
        ap.error("pass --scope personal to install into your own folders, or --scope project to install into "
                 "--dir, which needs an approval named by --target, --use and --audience. Nothing was installed")
    shared = args.scope in SHARED and not args.verify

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
    root, home = Path(args.dir).expanduser().resolve(), Path.home()
    plan = install_plan.plan(manifest_path, args.scope, root, hives_dir, home)
    if args.verify:
        rec = Path(plan["record"])
        if not rec.is_file():
            print(f"No record of an install at {rec}.", file=sys.stderr)
            sys.exit(1)
        states = install_plan.verify(rec)
        for dest, state in states:
            print(f"{dest}: {state}")
        sys.exit(0 if all(s == "unchanged" for _, s in states) else 1)
    print(install_plan.preview(plan) + "\n")
    if plan["unsupported"]:
        print("Refused: nothing was installed.", file=sys.stderr)
        sys.exit(1)
    if shared and not (args.target and args.use and args.audience):
        print(f"Refused: {args.scope} scope installs only an approved package, and nothing was installed. Pass "
              "--target, --use and --audience as the approval names them (see package_approval.py status).",
              file=sys.stderr)
        sys.exit(1)
    if shared:
        import package_approval  # only a shared scope needs it
        state = Path(args.state_dir or package_approval.engine_module().DEFAULT_STATE_DIR).expanduser()
        try:
            reasons = package_approval.install_holds(
                args.pack, args.target, args.use, args.scope, args.audience,
                Path(args.queue_dir).expanduser() if args.queue_dir else state.parent / "queue",
                Path(args.audit).expanduser() if args.audit else state.parent / "audit.jsonl",
                hives_dir, REPO_ROOT / "packs")
        except ValueError as err:
            reasons = [str(err)]
        if reasons:
            print(f"Held: {args.pack} isn't approved for {args.use!r} for {args.scope} {args.audience} "
                  f"on {args.target}:", file=sys.stderr)
            for r in reasons:
                print(f"  - {r}", file=sys.stderr)
            print("Refused: nothing was installed. package_approval.py status says the same.", file=sys.stderr)
            sys.exit(1)
        print(f"Approved: {args.pack} for {args.use!r} for {args.scope} {args.audience} on {args.target}.\n")
    if install_plan.conflicts(plan) and not args.replace:
        print("Refused because of the conflicts above: nothing was installed. Pass --replace to overwrite them.",
              file=sys.stderr)
        sys.exit(1)
    workflows = pack.get("workflows", [])
    harnesses = pack.get("harnesses", [])
    hflags = []
    for h in harnesses:
        hflags += ["--harness", h]
    # Where each hive's installer writes: its user-level place, or the project.
    personal = {k: args.scope == "personal" for k in ("skills", "rules", "mcp")}

    print(f"Installing pack '{pack['name']}' v{pack.get('version','?')}")
    print(f"  harnesses: {', '.join(harnesses)}")
    print(f"  hives dir: {hives_dir}\n")

    # 1) skills
    if pack.get("skills"):
        d = hives_dir / "skills-hive"
        where = ["--global"] if personal["skills"] else ["--dir", str(root)]
        cmd = ["bash", str(d / "scripts/install.sh")] + where + hflags
        for s in pack["skills"]:
            cmd += ["--skill", s]
        run(cmd, args.dry_run)

    # 2) rules (per-project instruction files; one call per ruleset)
    if pack.get("rules"):
        d = hives_dir / "rules-hive"
        for r in pack["rules"]:
            where = ["--global"] if personal["rules"] else ["--dir", str(root)]
            cmd = ["bash", str(d / "scripts/install.sh")] + where + ["--ruleset", r] + hflags
            run(cmd, args.dry_run)

    # 3) mcp (tool configs merged into the project)
    if pack.get("mcp"):
        d = hives_dir / "mcp-hive"
        where = ["--global"] if personal["mcp"] else ["--dir", str(root)]
        cmd = ["python3", str(d / "scripts/install.py")] + where + hflags
        for s in pack["mcp"]:
            cmd += ["--server", s]
        run(cmd, args.dry_run)

    # 4) agents (personas rendered into the project)
    if pack.get("agents"):
        d = hives_dir / "agents-hive"
        cmd = ["python3", str(d / "scripts/install.py"), "--dir", str(root)] + hflags
        for a in pack["agents"]:
            cmd += ["--agent", a]
        run(cmd, args.dry_run)

    # 5) knowledge (the product's knowledge/ directory, started from the template; never overwritten)
    if pack.get("knowledge"):
        d = hives_dir / "knowledge-hive"
        cmd = ["python3", str(d / "scripts/install.py"), "--dir", str(root)]
        run(cmd + (["--dry-run"] if args.dry_run else []), False)

    # 6) workflows (plans placed in the product's workflows/; the engine runs from ai-hive)
    if workflows:
        d = hives_dir / "workflows-hive"
        cmd = ["python3", str(d / "scripts/install.py"), "--dir", str(root)]
        for w in workflows:
            cmd += ["--workflow", w]
        run(cmd + (["--dry-run"] if args.dry_run else []), False)

    print()
    if args.dry_run:
        print("Dry run: nothing was written.")
        return
    rec = install_plan.write_record(plan)
    print(f"Pack '{pack['name']}' installed." + (f" Record: {rec}" if rec else ""))


if __name__ == "__main__":
    main()
