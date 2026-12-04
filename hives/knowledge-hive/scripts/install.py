#!/usr/bin/env python3
"""Start a product's knowledge/ directory from this hive's template.

Copies templates/knowledge/ into the product as knowledge/: STATE.md, memory/, and the
results, ledger and audit logs. A product that already has a knowledge/ directory keeps
it untouched; nothing is merged or overwritten, since its state and logs are its own.
plugins-hive calls this when a pack names knowledge.

Standard library only.

Usage:
  python3 scripts/install.py --dir /path/to/product
  python3 scripts/install.py --dir /path/to/product --dry-run
"""
import argparse
import shutil
import sys
from pathlib import Path

HIVE = Path(__file__).resolve().parent.parent
TEMPLATE = HIVE / "templates" / "knowledge"


def install(product, dry_run=False, log=print):
    """Copy the template to product/knowledge unless it exists. Returns whether it copied."""
    target = Path(product) / "knowledge"
    if target.exists():
        log(f"skip: {target} exists; a product's knowledge/ is never overwritten")
        return False
    for src in sorted(TEMPLATE.rglob("*")):
        if src.is_file():
            log(f"{'[dry-run] ' if dry_run else ''}write {target / src.relative_to(TEMPLATE)}")
    if not dry_run:
        shutil.copytree(TEMPLATE, target)
    return True


def main(argv=None):
    ap = argparse.ArgumentParser(description="Start a product's knowledge/ directory from the template.")
    ap.add_argument("--dir", default=".", help="the product's directory (default: current)")
    ap.add_argument("--dry-run", action="store_true", help="print what would be written, write nothing")
    args = ap.parse_args(argv)
    product = Path(args.dir)
    if not product.is_dir() and not args.dry_run:
        ap.error(f"no such directory: {product}")
    if install(product, args.dry_run):
        print(f"Next: fill in {product / 'knowledge' / 'STATE.md'}, replace memory/example-decision.md, "
              f"and check it with {HIVE / 'scripts' / 'check_knowledge.py'} {product / 'knowledge'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
