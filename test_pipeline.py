import csv
import sqlite3
import tempfile
import unittest
from pathlib import Path

from direct import ROOT, pending, save
from ingest import load
from report import publish
from research import validate


class TestPipeline(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript((ROOT / "schema.sql").read_text(encoding="utf-8"))
        self.first = ROOT / "data/delivery_1"
        self.second = ROOT / "data/delivery_2"
        self.labels = ROOT / "data/direct_labels.json"

    def test_rebuild_and_replay(self):
        load(self.db, self.first)
        with self.assertRaisesRegex(ValueError, "changed source text"):
            save(self.db, self.labels)
        self.assertEqual(self.db.execute("SELECT count(*) FROM classifications").fetchone(), (0,))
        load(self.db, self.second)
        self.assertEqual(save(self.db, self.labels), 3417)
        self.assertEqual(validate(self.db), 3417)
        self.assertEqual(save(self.db, self.labels), 0)
        load(self.db, self.second)
        load(self.db, self.first)
        self.assertFalse(pending(self.db, 75))
        self.assertEqual(validate(self.db), 3417)
        self.assertEqual(self.db.execute(
            "SELECT source_post_id, post_id FROM comments WHERE comment_id='CM000276'"
        ).fetchone(), ("PO9682", None))
        self.assertEqual(self.db.execute(
            "SELECT topic, side_effect_flag FROM classifications WHERE comment_id='CM000276'"
        ).fetchone(), ("side_effect", 1))
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            publish(self.db, output)
            with (output / "classified_comments.csv").open(encoding="utf-8", newline="") as source:
                rows = csv.DictReader(source)
                self.assertEqual(rows.fieldnames, [
                    "comment_id", "topic", "sentiment", "side_effect_flag", "reason"
                ])
                self.assertEqual(len(list(rows)), 3464)


if __name__ == "__main__":
    unittest.main()
