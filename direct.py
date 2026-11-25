"""Export pending texts and import classifications written by a reviewer."""

import argparse
import csv
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from report import publish

ROOT = Path(__file__).resolve().parent
TOPICS = {"effect", "side_effect", "price_availability", "usage_question", "other", "spam"}
SENTIMENTS = {"positive", "neutral", "negative"}


def pending(db, limit):
    return db.execute("""
        SELECT min(c.comment_id), c.comment_text, count(*)
        FROM comments c LEFT JOIN classifications a USING (comment_id)
        WHERE a.comment_id IS NULL AND c.comment_text IS NOT NULL
        GROUP BY c.comment_text ORDER BY lower(c.comment_text), min(c.comment_id) LIMIT ?
    """, (limit,)).fetchall()


def save(db, path):
    rows = json.loads(path.read_text(encoding="utf-8-sig"))
    seen = set()
    count = 0
    with db:
        for row in rows:
            comment_id, text, topic, sentiment, flag, reason = row
            if (
                comment_id in seen or topic not in TOPICS or sentiment not in SENTIMENTS
                or type(flag) is not bool or flag != (topic == "side_effect")
                or not isinstance(reason, str) or not 0 < len(reason.strip()) <= 180
            ):
                raise ValueError(f"Invalid or repeated label for {comment_id}")
            match = db.execute("SELECT comment_text FROM comments WHERE comment_id=?", (comment_id,)).fetchone()
            if match != (text,) or not text:
                raise ValueError(f"Missing or changed source text for {comment_id}")
            seen.add(comment_id)
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
            result = db.execute("""
                INSERT INTO classifications
                SELECT comment_id, ?, ?, ?, ?, ? FROM comments WHERE comment_text=?
                ON CONFLICT (comment_id) DO NOTHING
            """, (digest, topic, sentiment, int(flag), reason.strip(), text))
            count += result.rowcount
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    batch = modes.add_parser("batch")
    batch.add_argument("file", type=Path)
    batch.add_argument("--limit", type=int, default=75)
    ingest = modes.add_parser("save")
    ingest.add_argument("file", type=Path)
    args = parser.parse_args()
    with closing(sqlite3.connect(ROOT / "campaigns.sqlite3")) as db:
        db.execute("PRAGMA foreign_keys=ON")
        if args.mode == "batch":
            with args.file.open("w", encoding="utf-8", newline="") as target:
                writer = csv.writer(target)
                writer.writerow(("comment_id", "comment_text", "identical_count"))
                writer.writerows(pending(db, args.limit))
        else:
            print(f"Saved {save(db, args.file)} classifications.")
            publish(db, ROOT / "output")


if __name__ == "__main__":
    main()
