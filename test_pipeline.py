import csv
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from classify import analyse, validate
from ingest import load
from report import publish

ROOT = Path(__file__).resolve().parent


class TestPipeline(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript((ROOT / "schema.sql").read_text())
        self.initial = ROOT / "data/delivery_1"
        self.update = ROOT / "data/delivery_2"

    def label(self, key, model, prompt, items):
        self.requested.update(items)
        return [
            {"id": comment_id, "side_effect_flag": comment_id == "CM000276",
             "topic": "effect", "sentiment": "neutral", "reason": "<test result>"}
            for comment_id in items
        ]

    def texts(self):
        return dict(self.db.execute("SELECT comment_id, comment_text FROM comments"))

    @patch("classify.configuration", return_value=("test", "test"))
    def test_incremental_classification_and_report(self, config):
        self.requested = {}
        with patch("classify.request_labels", side_effect=self.label):
            load(self.db, self.initial)
            first = self.texts()
            self.assertEqual(len(first), 3030)
            self.assertEqual(analyse(self.db, ROOT), sum(bool(text) for text in first.values()))
            self.assertEqual(self.db.execute(
                "SELECT topic FROM classifications WHERE comment_id='CM000276'"
            ).fetchone(), ("side_effect",))

            self.requested.clear()
            load(self.db, self.update)
            second = self.texts()
            expected = {
                key for key, text in second.items()
                if text is not None and first.get(key) != text
            }
            self.assertIn("EDIT: I was nauseous", second["CM000276"])
            self.assertEqual(analyse(self.db, ROOT), len(expected))
            self.assertEqual(set(self.requested), expected)

            self.requested.clear()
            load(self.db, self.update)
            load(self.db, self.initial)
            self.assertEqual(second, self.texts())
            self.assertEqual(analyse(self.db, ROOT), 0)
            self.assertFalse(self.requested)
            self.assertEqual(self.db.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(self.db.execute(
                "SELECT source_post_id, post_id FROM comments WHERE comment_id='CM000276'"
            ).fetchone(), ("PO9682", None))

        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            publish(self.db, output)
            html = (output / "index.html").read_text(encoding="utf-8")
            self.assertIn("PO9682 (unlinked)", html)
            self.assertIn("&lt;test result&gt;", html)
            with (output / "classified_comments.csv").open(encoding="utf-8", newline="") as source:
                rows = csv.DictReader(source)
                self.assertEqual(rows.fieldnames, [
                    "comment_id", "topic", "sentiment", "side_effect_flag", "reason"
                ])
                self.assertEqual(len(list(rows)), len(second))

    def test_malformed_model_response(self):
        with self.assertRaisesRegex(ValueError, "wrong number"):
            validate({"results": []}, {"CM1"})


if __name__ == "__main__":
    unittest.main()
