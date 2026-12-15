#!/usr/bin/env python3
"""Scaffold a new werkrbee initiative and wire in the House of Hives.

A scaffold (scaffolds/<name>/) is a project template plus a manifest naming which
plugins-hive pack to install. This creates a new project directory from the
template, then calls plugins-hive to install the pack into the project, at project scope.
A project install writes only a package a person approved for that use and audience, so
the pack is installed when --harness, --use and --audience name an approval; without them
the project is created and init.py prints the command that installs the pack once a
person has approved it.

Usage:
  python3 scripts/init.py --name "Payments Revamp"
  python3 scripts/init.py werkrbee-initiative --name "Q3 Migration" --dir ~/Projects/q3 \
    --harness claude-code --use "Q3 migration work" --audience proj_q3
  python3 scripts/init.py --name "Demo" --dry-run
"""
import argparse
import json
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def slugify(name):
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return s or "project"


def resolve_hives_dir(override):
    if override:
        return Path(override).expanduser().resolve()
    if (REPO_ROOT / "hives").is_dir():
        return REPO_ROOT / "hives"
    return REPO_ROOT.parent


def show_plan(plugins, pack, root, hives_dir):
    """The pack's project-scope plan for root and what each of its harnesses would enforce, from
    plugins-hive's install_plan: what a person is asked to approve, before anyone has."""
    sys.path.insert(0, str(plugins / "scripts"))
    import install_plan
    p = install_plan.plan(plugins / "packs" / pack / "pack.json", "project", root, hives_dir, Path.home())
    out = ["", install_plan.preview(p)]
    if p["unsupported"]:
        return "\n".join(out)
    rows = install_plan.native(p, hives_dir)
    for h in p["harnesses"]:
        out += ["", f"What {h} would enforce, as its files carry each component:"]
        for r in rows:
            if r["harness"] in (h, None):
                what = "knowledge-hive's template" if r["kind"] == "knowledge" else \
                    f"{install_plan.SINGULAR[r['kind']]} {r['name']}"
                out.append(f"  {r['state']:<11} {what}: {r['why']}")
    out += ["", "A project install can be approved only for a harness that carries every component."]
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Scaffold a werkrbee initiative.")
    ap.add_argument("scaffold", nargs="?", default="werkrbee-initiative",
                    help="Scaffold under scaffolds/ (default: werkrbee-initiative)")
    ap.add_argument("--name", required=True, help="Project name")
    ap.add_argument("--description", default="", help="Override the project description")
    ap.add_argument("--dir", default="", help="Where to create the project (default: ~/Projects/<slug>)")
    ap.add_argument("--hives-dir", default="", help="Where the *-hive repos live (default: ./hives or siblings)")
    ap.add_argument("--force", action="store_true",
                    help="Override the guardrail that blocks scaffolding inside a hive repo")
    ap.add_argument("--dry-run", action="store_true")
    approval = ap.add_argument_group("approval", "the approval the pack's project install names (plugins-hive's "
                                     "package_approval.py); without all three the pack isn't installed")
    approval.add_argument("--harness", help="The one harness the approval names, e.g. claude-code")
    approval.add_argument("--use", help="The use the approval covers, as it was requested")
    approval.add_argument("--audience", help="The audience the approval names, as an opaque ID")
    args = ap.parse_args(argv)
    named = [args.harness, args.use, args.audience]
    if any(named) and not all(named):
        ap.error("--harness, --use and --audience name one approval: pass all three, or none to install later")

    sc_dir = REPO_ROOT / "scaffolds" / args.scaffold
    manifest = sc_dir / "scaffold.json"
    if not manifest.is_file():
        print(f"scaffold not found: {manifest}", file=sys.stderr)
        sys.exit(1)
    sc = json.loads(manifest.read_text())

    slug = slugify(args.name)
    # Default outside the repos, in ~/Projects — never the current directory,
    # which is often *inside* a hive when you're running this script.
    target = (Path(args.dir).expanduser() if args.dir else (Path.home() / "Projects" / slug)).resolve()
    desc = args.description or sc.get("description", "")
    subs = {"{{PROJECT_NAME}}": args.name, "{{PROJECT_SLUG}}": slug, "{{DESCRIPTION}}": desc}

    # Guardrail: refuse to scaffold inside a hive repo or the hives/ tree — an
    # initiative dropped in there mixes project files into a hive (that's the ai-hive/ai-hive
    # nesting trap). Ancestors named "*-hive" or "hives" are off-limits.
    if not args.force:
        for p in [target, *target.parents]:
            if p.name == "hives" or p.name.endswith("-hive"):
                print(f"refusing to scaffold inside a hive repo: {p}", file=sys.stderr)
                print("Initiatives should live outside the *-hive repos. Use "
                      "--dir ~/Projects/<name> (or --force to override).", file=sys.stderr)
                sys.exit(1)

    print(f"Scaffolding '{args.name}' from '{sc['name']}' -> {target}\n")
    if target.exists() and any(target.iterdir()):
        print(f"target exists and is not empty: {target}", file=sys.stderr)
        sys.exit(1)

    # 1) copy the template with placeholder substitution. A dry run copies it to a temporary
    # stand-in for the project instead, so the pack's plan is judged against exactly the project
    # this would create while nothing is written at the target; its output names the target.
    stage = Path(tempfile.mkdtemp(prefix="init-dry-run-")).resolve() if args.dry_run else target
    try:
        tpl = sc_dir / "template"
        for src in sorted(tpl.rglob("*")):
            rel = src.relative_to(tpl)
            if src.is_dir():
                (stage / rel).mkdir(parents=True, exist_ok=True)
                continue
            text = src.read_text()
            for k, v in subs.items():
                text = text.replace(k, v)
            (stage / rel).parent.mkdir(parents=True, exist_ok=True)
            (stage / rel).write_text(text)
            print(f"[dry-run] write {target / rel}" if args.dry_run else f"wrote: {target / rel}")
        install(args, sc, named, target, stage)
    finally:
        if args.dry_run:
            shutil.rmtree(stage, ignore_errors=True)
            if stage.exists():
                print(f"warning: couldn't remove the dry run's temporary copy at {stage}", file=sys.stderr)


def install(args, sc, named, target, stage):
    """2) install the pack via plugins-hive, into stage (the target itself, but for a dry run)."""
    def shown(text):
        return text.replace(str(stage), str(target))

    def command(args_):  # the target in place of the stand-in, before quoting
        return shlex.join([str(target) if a == str(stage) else a for a in args_])

    hives_dir = resolve_hives_dir(args.hives_dir)
    plugins = hives_dir / "plugins-hive"
    cmd = ["python3", str(plugins / "scripts/install.py"), sc["pack"], "--scope", "project", "--dir", str(stage)]
    if args.hives_dir:
        cmd += ["--hives-dir", str(hives_dir)]
    if not all(named):
        if args.dry_run and (plugins / "scripts/install_plan.py").is_file():
            print(shown(show_plan(plugins, sc["pack"], stage, hives_dir)))
        print(f"\n{sc['pack']} wasn't installed: a project install writes only a package a person approved for "
              "that use and audience. Once a person has approved it (plugins-hive's README, \"Approving a package\"), "
              "install it with:")
        print("  " + command(cmd + ["--harness", "HARNESS", "--use", "USE", "--audience", "AUDIENCE"]))
        print(f"\nInitiative '{args.name}' {'would be ' if args.dry_run else ''}created at {target}, without its pack")
        return
    cmd += ["--harness", args.harness, "--use", args.use, "--audience", args.audience]
    if args.dry_run:
        cmd += ["--dry-run"]

    if not (plugins / "scripts/install.py").is_file():
        msg = f"plugins-hive not found at {plugins}"
        if args.dry_run:
            print(f"\n[dry-run] would run: {command(cmd)}  ({msg})")
        else:
            print(f"WARNING: {msg}; scaffold created but pack not installed.", file=sys.stderr)
            print("Clone ai-hive and run this from its hives/projects-hive, or pass --hives-dir.", file=sys.stderr)
            sys.exit(2)
    else:
        print("\n$ " + command(cmd), flush=True)
        if args.dry_run:
            done = subprocess.run(cmd, capture_output=True, text=True)
            sys.stdout.write(shown(done.stdout))
            sys.stdout.flush()
            sys.stderr.write(shown(done.stderr))
        else:
            done = subprocess.run(cmd)
        if done.returncode:  # install.py has said why: held, refused or a conflict
            sys.stdout.flush()
            made = "wouldn't be installed" if args.dry_run else f"wasn't installed; the project is at {target}"
            print(f"\nInitiative '{args.name}': its pack {made}.", file=sys.stderr)
            sys.exit(done.returncode)

    print(f"\nInitiative '{args.name}' {'would be ready' if args.dry_run else 'ready'} at {target}")


if __name__ == "__main__":
    main()
