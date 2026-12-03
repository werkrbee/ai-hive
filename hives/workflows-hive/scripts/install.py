#!/usr/bin/env python3
"""Place workflow plans in a product.

Copies each named plan, workflows/<name>/workflow.json, into the product's workflows/
directory, where run.py finds it with --workflows-dir. The engine itself isn't copied: a
product runs it from its pinned copy of ai-hive. A plan the product already has is kept
untouched. plugins-hive calls this when a pack names workflows.

Standard library only.

Usage:
  python3 scripts/install.py --dir /path/to/product --workflow word-count
  python3 scripts/install.py --dir /path/to/product --workflow word-count --dry-run
"""
import argparse
import shutil
import sys
from pathlib import Path

HIVE = Path(__file__).resolve().parent.parent
WORKFLOWS = HIVE / "workflows"


def install(product, names, dry_run=False, log=print):
    """Copy each named plan into product/workflows/<name>/ unless it's there. Returns the
    names copied."""
    copied = []
    for name in names:
        target = Path(product) / "workflows" / name / "workflow.json"
        if target.exists():
            log(f"skip: {target} exists; a product's plans are never overwritten")
            continue
        log(f"{'[dry-run] ' if dry_run else ''}write {target}")
        if not dry_run:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(WORKFLOWS / name / "workflow.json", target)
        copied.append(name)
    return copied


def main(argv=None):
    ap = argparse.ArgumentParser(description="Place workflow plans in a product.")
    ap.add_argument("--dir", default=".", help="the product's directory (default: current)")
    ap.add_argument("--workflow", action="append", default=[], metavar="NAME",
                    help="a plan under workflows/ to place; repeatable")
    ap.add_argument("--dry-run", action="store_true", help="print what would be written, write nothing")
    args = ap.parse_args(argv)
    product = Path(args.dir)
    if not product.is_dir() and not args.dry_run:
        ap.error(f"no such directory: {product}")
    if not args.workflow:
        ap.error("name at least one plan with --workflow")
    available = sorted(p.parent.name for p in WORKFLOWS.glob("*/workflow.json"))
    for name in args.workflow:
        if name not in available:
            ap.error(f"no workflow '{name}' under {WORKFLOWS}; there are {', '.join(available)}")
    install(product, args.workflow, args.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
