"""Process one delivery and publish the latest local report."""

import argparse
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from classify import analyse
from fda import refresh
from ingest import load
from report import publish

ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("delivery", type=Path)
    parser.add_argument("--db", type=Path, default=ROOT / "campaigns.sqlite3")
    parser.add_argument("--output", type=Path, default=ROOT / "output")
    parser.add_argument("--ingest-only", action="store_true", help="Publish a preview with pending labels")
    parser.add_argument("--skip-fda", action="store_true", help="Use cached FDA results only")
    parser.add_argument("--refresh-fda", action="store_true", help="Refresh cached FDA results")
    args = parser.parse_args()
    if args.skip_fda and args.refresh_fda:
        parser.error("--skip-fda and --refresh-fda are mutually exclusive")
    try:
        with closing(sqlite3.connect(args.db, timeout=30)) as db:
            db.executescript((ROOT / "schema.sql").read_text(encoding="utf-8"))
            counts = load(db, args.delivery)
            print(f"Read unique delivery records {counts}", flush=True)
            warnings = []
            try:
                if not args.skip_fda:
                    warnings = refresh(db, args.refresh_fda)
                    for warning in warnings:
                        print(warning, file=sys.stderr)
                if not args.ingest_only:
                    print(f"New model labels {analyse(db, ROOT)}")
            finally:
                publish(db, args.output)
            print(f"Report written to {args.output / 'index.html'}")
            return int(bool(warnings))
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        print(f"Pipeline error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
