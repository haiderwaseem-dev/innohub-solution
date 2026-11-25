"""Compare model results with the supplied 20-comment reference sample."""

import csv
import sqlite3
from contextlib import closing
from pathlib import Path

from ingest import comment_text

ROOT = Path(__file__).resolve().parent


def main():
    with (ROOT / "labelled_sample.csv").open(encoding="utf-8-sig", newline="") as source:
        sample = list(csv.DictReader(source))
    fields = ("topic", "sentiment", "side_effect_flag")
    scores = dict.fromkeys(fields, 0)
    comparable = 0
    true_positive = false_negative = false_positive = 0
    with closing(sqlite3.connect(ROOT / "campaigns.sqlite3")) as db:
        for label in sample:
            result = db.execute("""
                SELECT c.comment_text, a.topic, a.sentiment, a.side_effect_flag, a.reason
                FROM comments c LEFT JOIN classifications a USING (comment_id)
                WHERE c.comment_id = ?
            """, (label["comment_id"],)).fetchone()
            if not result or result[0] != comment_text(label["comment_text"]) or result[1] is None:
                print(f'{label["comment_id"]}: skipped (pending, absent or edited since labelling)')
                continue
            comparable += 1
            actual = dict(zip(fields, (result[1], result[2], str(bool(result[3])).lower())))
            for field in fields:
                scores[field] += actual[field] == label[field]
            expected_flag = label["side_effect_flag"] == "true"
            true_positive += expected_flag and bool(result[3])
            false_negative += expected_flag and not result[3]
            false_positive += not expected_flag and bool(result[3])
            differences = [
                f"{field} {label[field]} -> {actual[field]}"
                for field in fields if label[field] != actual[field]
            ]
            if differences:
                print(f'{label["comment_id"]}: {", ".join(differences)} | {result[4]}')
    print(f"Comparable sample rows: {comparable}/{len(sample)}")
    for field, matches in scores.items():
        print(f"{field} agreement: {matches}/{comparable}" if comparable else f"{field} agreement: unavailable")
    positives = true_positive + false_negative
    print(f"Safety recall: {true_positive}/{positives}" if positives else "Safety recall: unavailable")
    if comparable:
        print(f"False negatives: {false_negative}. False positives: {false_positive}.")


if __name__ == "__main__":
    main()
