"""Process one delivery and publish the latest local report."""

import argparse
import sys
from contextlib import closing
from pathlib import Path
from sqlite3 import Error as SQLiteError

from .database import connect
from .direct_labels import save
from .fda import refresh
from .gemini_classifier import Stats, classify_pending
from .ingest import load
from .paths import OUTPUT, default_database
from .report import publish


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("delivery", type=Path)
    parser.add_argument("--db", type=Path, default=default_database())
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--skip-fda", action="store_true", help="Use cached FDA results only")
    parser.add_argument("--refresh-fda", action="store_true", help="Refresh cached FDA results")
    parser.add_argument("--ingest-only", action="store_true", help="Import and report without Gemini")
    parser.add_argument("--gemini-rpm", type=int, default=5, help="Maximum Gemini requests per minute")
    parser.add_argument("--seed-labels", type=Path, help="Restore an existing label checkpoint after import")
    args = parser.parse_args()
    if args.skip_fda and args.refresh_fda:
        parser.error("--skip-fda and --refresh-fda are mutually exclusive")
    if args.gemini_rpm < 1:
        parser.error("--gemini-rpm must be positive")
    try:
        with closing(connect(args.db)) as db:
            counts = load(db, args.delivery)
            print(f"Read unique delivery records {counts}", flush=True)
            warnings = []
            try:
                if args.seed_labels:
                    print(f"Restored {save(db, args.seed_labels)} saved labels.", flush=True)
                if not args.skip_fda:
                    warnings = refresh(db, args.refresh_fda)
                    for warning in warnings:
                        print(warning, file=sys.stderr)
                if not args.ingest_only:
                    stats = Stats()
                    try:
                        classify_pending(db, stats, args.gemini_rpm)
                    finally:
                        print(f"Gemini generation calls: {stats.calls}; saved: {stats.succeeded}; "
                              f"failed: {stats.failed}; remaining: {stats.remaining}", flush=True)
            finally:
                publish(db, args.output)
            print(f"Report written to {args.output / 'index.html'}")
            return int(bool(warnings))
    except (OSError, ValueError, RuntimeError, SQLiteError) as exc:
        print(f"Pipeline error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
