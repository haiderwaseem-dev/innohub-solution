"""Process complete delivery folders as they arrive."""

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

from .database import connect
from .ingest import TABLE_COLUMNS
from .paths import CHECKPOINTS, DATA, OUTPUT, ROOT, default_database
from .report import publish


def fingerprint(folder):
    hasher = hashlib.sha256()
    for table in TABLE_COLUMNS:
        path = folder / f"{table}.csv"
        if path.is_file():
            hasher.update(table.encode())
            hasher.update(hashlib.sha256(path.read_bytes()).digest())
    return hasher.hexdigest()


def delivery_order(folder):
    return tuple((0, int(part)) if part.isdecimal() else (1, part.casefold())
                 for part in re.split(r"(\d+)", folder.name))


class Watcher:
    def __init__(self, args):
        self.args = args
        self.observed = {}
        self.retry_at = {}
        with closing(connect(args.db)) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS delivery_receipts (
                    folder TEXT PRIMARY KEY, fingerprint TEXT NOT NULL
                )
            """)

    def received(self, folder, digest):
        with closing(connect(self.args.db, initialize=False)) as db:
            return db.execute(
                "SELECT 1 FROM delivery_receipts WHERE folder = ? AND fingerprint = ?", (folder, digest)
            ).fetchone() is not None

    def record(self, folder, digest):
        with closing(connect(self.args.db, initialize=False)) as db, db:
            db.execute("""
                INSERT INTO delivery_receipts VALUES (?, ?)
                ON CONFLICT(folder) DO UPDATE SET fingerprint = excluded.fingerprint
            """, (folder, digest))

    def run_delivery(self, folder, *flags):
        print(f"Processing {folder.name}", flush=True)
        return subprocess.run([
            sys.executable, "-u", str(ROOT / "main.py"), str(folder),
            "--db", str(self.args.db), "--output", str(self.args.output), *map(str, flags),
        ], check=False).returncode == 0

    def bootstrap(self):
        if self.received("@case", "v1"):
            with closing(connect(self.args.db, initialize=False)) as db:
                publish(db, self.args.output)
            return
        snapshot = json.loads((CHECKPOINTS / "openfda_snapshot.json").read_text(encoding="utf-8"))
        with closing(connect(self.args.db, initialize=False)) as db, db:
            db.executemany("""
                INSERT INTO fda_queries VALUES (?, ?, ?, ?) ON CONFLICT(ingredient) DO NOTHING
            """, snapshot["queries"])
            db.executemany("""
                INSERT INTO fda_reactions VALUES (?, ?, ?, ?)
                ON CONFLICT(ingredient, rank) DO NOTHING
            """, snapshot["reactions"])
        flags = ("--ingest-only", "--skip-fda")
        if not self.run_delivery(DATA / "delivery_1", *flags) or not self.run_delivery(
            DATA / "delivery_2", *flags, "--seed-labels", CHECKPOINTS / "direct_labels.json"
        ):
            raise RuntimeError("Case bootstrap failed.")
        self.record("@case", "v1")

    def scan(self):
        folders = sorted(self.args.incoming.iterdir(), key=delivery_order)
        for folder in folders:
            if folder.name.startswith(".") or not folder.is_dir() or not (folder / "comments.csv").is_file():
                continue
            try:
                digest = fingerprint(folder)
            except OSError as exc:
                print(f"Waiting for {folder.name}: {exc}", file=sys.stderr)
                return
            previous = self.observed.get(folder)
            self.observed[folder] = digest
            if self.received(str(folder), digest):
                continue
            if previous != digest:
                self.retry_at.pop(folder, None)
                return
            if time.monotonic() < self.retry_at.get(folder, 0):
                return
            flags = ("--skip-fda",) if self.args.skip_fda else ()
            if not self.run_delivery(folder, *flags):
                self.retry_at[folder] = time.monotonic() + self.args.retry_seconds
                print(f"{folder.name} is pending; retrying after {self.args.retry_seconds}s.", file=sys.stderr)
                return
            self.record(str(folder), digest)
            print(f"Completed {folder.name}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("incoming", type=Path)
    parser.add_argument("--db", type=Path, default=default_database())
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--interval", type=float, default=5)
    parser.add_argument("--retry-seconds", type=float, default=300)
    parser.add_argument("--skip-fda", action="store_true")
    parser.add_argument("--bootstrap-case", action="store_true")
    args = parser.parse_args()
    if args.interval <= 0 or args.retry_seconds <= 0:
        parser.error("Intervals must be positive")
    args.incoming = args.incoming.resolve()
    args.incoming.mkdir(parents=True, exist_ok=True)
    watcher = Watcher(args)
    if args.bootstrap_case:
        watcher.bootstrap()
    print(f"Watching {args.incoming}", flush=True)
    while True:
        watcher.scan()
        time.sleep(args.interval)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
