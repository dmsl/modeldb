#!/usr/bin/env python3
"""Run the automated catalogue: fetch -> checks -> parse -> rules -> build -> release.

  python run_pipeline.py                 pull every source that is due, build, release if all checks pass
  python run_pipeline.py --source bfcl   pull only bfcl (others keep their last good pull), then build
  python run_pipeline.py --dry-run       do everything in a temp dir; write nothing here
  python run_pipeline.py --no-fetch      rebuild from stored snapshots (e.g. after review decisions)
  python run_pipeline.py --force         pull every enabled source even if not due; publish even if unchanged

Exit code: 0 = released or nothing changed, 1 = blocking checks failed (previous release kept).
Paths: LLMMS_DATA_DIR moves snapshots/, build/, state/, cache/; LLMMS_REVIEW_DB moves review.sqlite.

NOTE THIS WORKS FROM A HIGH LEVEL CHECK THE RELATED CODE FILES
"""
import argparse
import os
import sys
from pathlib import Path

os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from llmcat.config import default_paths  # noqa: E402
from llmcat.pipeline import run  # noqa: E402

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", action="append", help="pull only this source (repeatable)")
    ap.add_argument("--dry-run", action="store_true", help="write nothing under automated/")
    ap.add_argument("--no-fetch", action="store_true", help="do not pull; rebuild from stored snapshots")
    ap.add_argument("--force", action="store_true", help="pull even if not due; publish even if unchanged")
    a = ap.parse_args(argv)
    paths = default_paths()
    print(f"automated catalogue: data in {paths.snapshots.parent}")
    s = run(paths, only=a.source, dry_run=a.dry_run, force=a.force, no_fetch=a.no_fetch)
    print("\nsource               outcome     rows     message")
    for p in s["pulls"]:
        print(f"{p['source']:<20} {p['outcome']:<10} {str(p.get('rows') or ''):>6}   {p.get('message', '')[:150]}")
    print("\ncounts:", ", ".join(f"{k}={v}" for k, v in s["counts"].items()))
    print("release:", s["release"]["release"] or "-", "|", s["release"]["reason"])
    return 1 if s["blocking_failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
