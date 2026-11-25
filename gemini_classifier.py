"""Gemini classification for pending comment versions and a separate pilot."""

import argparse
import hashlib
import json
import os
import re
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from direct import ROOT, SENTIMENTS, TOPICS
from ingest import comment_text

DEFAULT_MODEL = "gemini-3.1-flash-lite"
FIELDS = {
    "id": {"type": "string"},
    "topic": {"type": "string", "enum": sorted(TOPICS)},
    "sentiment": {"type": "string", "enum": sorted(SENTIMENTS)},
    "side_effect_flag": {"type": "boolean"},
    "reason": {"type": "string"},
}
SCHEMA = {
    "type": "object",
    "required": ["results"],
    "properties": {"results": {"type": "array", "items": {
        "type": "object", "properties": FIELDS, "required": list(FIELDS),
        "additionalProperties": False,
    }}},
}
IDENTIFIERS = re.compile(
    r"(?:https?://|www\.|(?:bit\.ly|t\.co)/)\S+"
    r"|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}"
    r"|(?<!\w)@[\w.-]+"
    r"|(?<!\w)\+\d[\d ()-]{7,}\d",
    re.IGNORECASE,
)
PENDING = """
SELECT c.comment_id, c.comment_text FROM comments c
LEFT JOIN classifications a USING (comment_id)
WHERE c.comment_text IS NOT NULL AND a.comment_id IS NULL
"""


@dataclass
class Stats:
    calls: int = 0
    succeeded: int = 0
    failed: int = 0
    remaining: int = 0


def settings():
    values = {}
    file = ROOT / ".env"
    if file.is_file():
        for line in file.read_text(encoding="utf-8-sig").splitlines():
            name, separator, value = line.partition("=")
            if separator and name.strip() in {"GEMINI_API_KEY", "GEMINI_MODEL"}:
                values[name.strip()] = value.strip().strip("\"'")
    key = values.get("GEMINI_API_KEY") or os.environ.get("GEMINI_API_KEY")
    if not key:
        raise RuntimeError("Set GEMINI_API_KEY in the project .env file for pending comments.")
    return key, values.get("GEMINI_MODEL") or os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL


def validate(payload, ids):
    if not isinstance(payload, dict) or set(payload) != {"results"}:
        raise ValueError("Gemini returned an invalid response envelope.")
    labels = payload["results"]
    if not isinstance(labels, list) or len(labels) != len(ids):
        raise ValueError("Gemini returned the wrong number of classifications.")
    remaining = set(ids)
    for item in labels:
        if not isinstance(item, dict) or set(item) != set(FIELDS):
            raise ValueError("Gemini returned unexpected fields.")
        cid = item["id"]
        topic, sentiment, reason = item["topic"], item["sentiment"], item["reason"]
        flag = item["side_effect_flag"]
        if (
            not isinstance(cid, str) or cid not in remaining
            or not isinstance(topic, str) or topic not in TOPICS
            or not isinstance(sentiment, str) or sentiment not in SENTIMENTS
            or type(flag) is not bool or flag != (topic == "side_effect")
            or not isinstance(reason, str) or not 0 < len(reason.strip()) <= 180
        ):
            raise ValueError("Gemini returned an invalid, duplicate or unexpected classification.")
        remaining.remove(cid)
    return labels


class Gemini:
    def __init__(self, rpm):
        from google import genai
        from google.genai import errors, types
        import httpx

        key, self.model = settings()
        self.client = genai.Client(
            api_key=key, vertexai=False,
            http_options=types.HttpOptions(timeout=60_000, retry_options=types.HttpRetryOptions(attempts=1)),
        )
        self.api_error = errors.APIError
        self.transport_error = httpx.TransportError
        self.prompt = (ROOT / "prompt.txt").read_text(encoding="utf-8")
        self.interval = 60 / rpm
        self.last_request = None

    def __enter__(self):
        return self

    def __exit__(self, *exception):
        self.client.close()

    def check_model(self):
        try:
            self.client.models.get(model=self.model)
        except self.api_error as exc:
            raise RuntimeError(f"Gemini model lookup failed (HTTP {exc.code}).") from None

    def classify(self, batch, stats):
        items = [{"id": str(i), "text": IDENTIFIERS.sub("[redacted]", text)}
                 for i, (_, text) in enumerate(batch, 1)]
        expected = {item["id"] for item in items}
        for attempt in range(4):
            if self.last_request is not None:
                time.sleep(max(0, self.interval - (time.monotonic() - self.last_request)))
            self.last_request = time.monotonic()
            stats.calls += 1
            delay = min(32, 2 ** (attempt + 1))
            try:
                response = self.client.models.generate_content(
                    model=self.model, contents=json.dumps(items, ensure_ascii=False),
                    config={"system_instruction": self.prompt, "temperature": 0,
                            "response_mime_type": "application/json", "response_json_schema": SCHEMA},
                )
                labels = validate(json.loads(response.text or ""), expected)
                return [(batch[int(item["id"]) - 1], item) for item in labels]
            except self.api_error as exc:
                code = exc.code
                # Inspect provider diagnostics without logging request content or credentials.
                detail = json.dumps(getattr(exc, "details", None), default=str).lower()
                if code == 429 and (
                    "perday" in detail or "per_day" in detail or "per day" in detail
                    or re.search(r"limit\s*:\s*0\b", detail)
                ):
                    raise RuntimeError("Gemini daily or unavailable quota reached. Progress saved.") from None
                if code not in {408, 429, 500, 502, 503, 504}:
                    raise RuntimeError(f"Gemini generation failed (HTTP {code}).") from None
                if code == 429:
                    delay = min(60, 15 * 2 ** attempt)
                    retry_after = re.search(r'"retrydelay"\s*:\s*"(\d+(?:\.\d+)?)s"', detail)
                    if retry_after:
                        requested_delay = float(retry_after.group(1))
                        if requested_delay > 60:
                            raise RuntimeError("Gemini requested a longer quota pause. Progress saved.") from None
                        delay = max(delay, requested_delay)
                failure = f"Gemini generation stopped after retries (HTTP {code}). Progress saved."
            except self.transport_error:
                failure = "Gemini transport failed after retries. Progress saved."
            except (ValueError, TypeError):
                failure = "Gemini returned invalid classifications after retries. Progress saved."
            if attempt < 3:
                time.sleep(delay)
        raise RuntimeError(failure)


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def classify_pending(db, stats, rpm=5):
    count = "SELECT count(*) FROM (" + PENDING + ")"
    stats.remaining = db.execute(count).fetchone()[0]
    if not stats.remaining:
        return
    with Gemini(rpm) as gemini:
        while batch := db.execute(PENDING + " ORDER BY c.comment_id LIMIT 20").fetchall():
            try:
                results = gemini.classify(batch, stats)
                with db:
                    for (comment_id, text), item in results:
                        cursor = db.execute("""
                            INSERT INTO classifications
                            SELECT comment_id, ?, ?, ?, ?, ? FROM comments
                            WHERE comment_id = ? AND comment_text = ?
                            ON CONFLICT(comment_id) DO NOTHING
                        """, (digest(text), item["topic"], item["sentiment"], int(item["side_effect_flag"]),
                              item["reason"].strip(), comment_id, text))
                        stats.succeeded += cursor.rowcount
            except RuntimeError:
                stats.failed += len(batch)
                raise
            finally:
                stats.remaining = db.execute(count).fetchone()[0]


def pilot_report(path):
    import csv

    with (ROOT / "labelled_sample.csv").open(encoding="utf-8-sig", newline="") as source:
        sample = {row["comment_id"]: row for row in csv.DictReader(source)}
    comparable = []
    for item in json.loads(path.read_text(encoding="utf-8")):
        reference = sample[item["id"]]
        if item["input_hash"] == digest(comment_text(reference["comment_text"])):
            comparable.append((reference, item))
    positives = [item for gold, item in comparable if gold["side_effect_flag"] == "true"]
    metrics = {
        "comparable": len(comparable), "sample": len(sample),
        "topic_matches": sum(gold["topic"] == item["topic"] for gold, item in comparable),
        "sentiment_matches": sum(gold["sentiment"] == item["sentiment"] for gold, item in comparable),
        "flag_matches": sum((gold["side_effect_flag"] == "true") == item["side_effect_flag"]
                            for gold, item in comparable),
        "safety_hits": sum(item["side_effect_flag"] for item in positives),
        "reference_safety_positives": len(positives),
    }
    metrics["false_negatives"] = len(positives) - metrics["safety_hits"]
    metrics["false_positives"] = sum(
        gold["side_effect_flag"] == "false" and item["side_effect_flag"] for gold, item in comparable
    )
    fields = ("topic", "sentiment", "side_effect_flag")
    metrics["disagreements"] = [
        {"comment_id": item["id"], "field": field, "reference": gold[field],
         "prediction": item[field], "reason": item["reason"]}
        for gold, item in comparable for field in fields
        if gold[field] != (str(item[field]).lower() if field == "side_effect_flag" else item[field])
    ]
    path.with_name(path.stem + "_evaluation.json").write_text(
        json.dumps(metrics, indent=2), encoding="utf-8"
    )
    print(f"Gemini pilot evaluation: {metrics}")


def main():
    import csv

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("check", "pilot", "pilot-report", "benchmark", "benchmark-report"))
    args = parser.parse_args()
    stats = Stats()
    name = "gemini_benchmark" if args.mode.startswith("benchmark") else "gemini_pilot"
    path = ROOT / "output" / f"{name}.json"
    if args.mode.endswith("-report"):
        pilot_report(path)
        return 0
    try:
        with Gemini(5) as gemini:
            if args.mode == "check":
                gemini.check_model()
                print(f"Gemini model lookup succeeded for {gemini.model} (1 metadata API call).")
                return 0
            with (ROOT / "labelled_sample.csv").open(encoding="utf-8-sig", newline="") as source:
                sample = list(csv.DictReader(source))
            if args.mode == "benchmark":
                batch = [(row["comment_id"], comment_text(row["comment_text"])) for row in sample]
            else:
                with closing(sqlite3.connect(ROOT / "campaigns.sqlite3")) as db:
                    batch = [(row["comment_id"], db.execute(
                        "SELECT comment_text FROM comments WHERE comment_id=?", (row["comment_id"],)
                    ).fetchone()[0]) for row in sample]
            stats.remaining = len(batch)
            results = gemini.classify(batch, stats)
            payload = [{**item, "id": comment_id, "input_hash": digest(text)}
                       for (comment_id, text), item in results]
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
            stats.succeeded = len(results)
            stats.remaining = 0
            print(f"Gemini predictions saved to {path}. Existing labels preserved.")
            pilot_report(path)
    except RuntimeError as exc:
        stats.failed = stats.remaining
        print(str(exc))
        return 1
    finally:
        if args.mode in {"pilot", "benchmark"}:
            print(stats)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
