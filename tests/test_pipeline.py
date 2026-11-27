import csv
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from innohub.direct_labels import pending, save
from innohub.paths import CHECKPOINTS, DATA, SQL
from innohub.gemini_classifier import Stats, classify_pending, validate as validate_response
from innohub.ingest import load
from innohub.report import publish
from innohub.research import validate


class TestPipeline(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript((SQL / "sqlite.sql").read_text(encoding="utf-8"))
        self.first = DATA / "delivery_1"
        self.second = DATA / "delivery_2"
        self.labels = CHECKPOINTS / "direct_labels.json"

    def test_gemini_checkpoint_and_replay(self):
        load(self.db, self.first)
        load(self.db, self.second)
        save(self.db, self.labels)
        with self.db:
            self.db.execute("UPDATE comments SET comment_text = ? WHERE comment_id = 'CM000276'",
                            ("My mouth felt parched after the dose.",))
        label = {"id": "1", "topic": "side_effect", "sentiment": "negative",
                 "side_effect_flag": True, "reason": "Reports dry mouth after taking the dose."}
        with patch("innohub.gemini_classifier.Gemini") as client:
            service = client.return_value.__enter__.return_value

            def response(batch, stats):
                self.assertEqual(batch, [("CM000276", "My mouth felt parched after the dose.")])
                stats.calls += 1
                return [(batch[0], label)]

            service.classify.side_effect = response
            stats = Stats()
            classify_pending(self.db, stats)
            self.assertEqual(stats, Stats(calls=1, succeeded=1))
            service.classify.assert_called_once()
            replay = Stats()
            classify_pending(self.db, replay)
            self.assertEqual(replay, Stats())
            client.assert_called_once()
        self.assertEqual(validate(self.db), 3417)

    def test_gemini_rejects_duplicate_comment_ids(self):
        label = {
            "id": "1",
            "topic": "effect",
            "sentiment": "positive",
            "side_effect_flag": False,
            "reason": "Reports that the product worked.",
        }

        with self.assertRaises(ValueError):
            validate_response({"results": [label, label.copy()]}, {"1", "2"})    

    def test_gemini_response_validation(self):
        label = {"id": "1", "topic": "side_effect", "sentiment": "negative",
                 "side_effect_flag": True, "reason": "Reports nausea after use."}
        self.assertEqual(validate_response({"results": [label]}, {"1"}), [label])
        for field, value in [("id", "2"), ("side_effect_flag", 1), ("topic", "other"), ("reason", "")]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_response({"results": [{**label, field: value}]}, {"1"})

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
