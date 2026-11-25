"""OpenAI classifier with strict validation and per-batch checkpoints."""

import hashlib
import json
import os
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

TOPICS = ["effect", "side_effect", "price_availability", "usage_question", "other", "spam"]
SENTIMENTS = ["positive", "neutral", "negative"]
FIELDS = ["id", "topic", "sentiment", "side_effect_flag", "reason"]
SCHEMA = {
    "type": "object", "required": ["results"], "additionalProperties": False,
    "properties": {"results": {"type": "array", "items": {
        "type": "object", "required": FIELDS, "additionalProperties": False,
        "properties": {
            "id": {"type": "string"}, "topic": {"type": "string", "enum": TOPICS},
            "sentiment": {"type": "string", "enum": SENTIMENTS},
            "side_effect_flag": {"type": "boolean"}, "reason": {"type": "string"},
        },
    }}},
}


def configuration(root):
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    env_file = root / ".env"
    if not key and env_file.is_file():
        for line in env_file.read_text(encoding="utf-8-sig").splitlines():
            name, _, value = line.partition("=")
            if name.strip() == "OPENAI_API_KEY":
                key = value.strip().strip("\"'")
                break
    if not key:
        raise RuntimeError("Set OPENAI_API_KEY or use --ingest-only for a preview.")
    return key, os.environ.get("OPENAI_MODEL", "gpt-4o-mini-2024-07-18")


def request_labels(key, model, prompt, items):
    request = Request(
        "https://api.openai.com/v1/chat/completions",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        data=json.dumps({
            "model": model, "temperature": 0,
            "messages": [
                {"role": "system", "content": prompt},
                {"role": "user", "content": json.dumps(items, ensure_ascii=False)},
            ],
            "response_format": {"type": "json_schema", "json_schema": {
                "name": "comment_labels", "strict": True, "schema": SCHEMA,
            }},
        }).encode("utf-8"),
    )
    for attempt in range(4):
        try:
            with urlopen(request, timeout=90) as response:
                choice = json.load(response)["choices"][0]
            if choice["finish_reason"] != "stop" or not choice["message"].get("content"):
                raise ValueError("OpenAI returned an incomplete classification batch.")
            return validate(json.loads(choice["message"]["content"]), set(items))
        except HTTPError as exc:
            if exc.code == 429:
                error = json.load(exc).get("error", {})
                if error.get("code") == "credit_balance_exhausted":
                    raise RuntimeError("OpenAI API credits are exhausted.") from None
                if "insufficient_quota" in (error.get("type"), error.get("code")):
                    raise RuntimeError("OpenAI project has insufficient API quota.") from None
            if exc.code not in {429, 500, 502, 503, 504} or attempt == 3:
                raise RuntimeError(f"OpenAI request failed (HTTP {exc.code}).") from None
        except (TimeoutError, URLError) as exc:
            if attempt == 3:
                raise RuntimeError(f"OpenAI connection failed: {exc}") from None
        time.sleep(2 ** attempt)


def validate(payload, expected):
    results = payload.get("results")
    if not isinstance(results, list) or len(results) != len(expected):
        raise ValueError("Model returned the wrong number of results.")
    seen = set()
    for row in results:
        if (
            not isinstance(row, dict) or set(row) != set(FIELDS)
            or not isinstance(row["id"], str) or row["id"] in seen
            or row["id"] not in expected
            or row["topic"] not in TOPICS or row["sentiment"] not in SENTIMENTS
            or type(row["side_effect_flag"]) is not bool
            or not isinstance(row["reason"], str) or not row["reason"].strip()
        ):
            raise ValueError("Model returned an invalid classification.")
        seen.add(row["id"])
    return results


def analyse(db, root, batch_size=24):
    pending = db.execute("""
        SELECT c.comment_id, c.comment_text
        FROM comments c LEFT JOIN classifications a USING (comment_id)
        WHERE a.comment_id IS NULL AND c.comment_text IS NOT NULL
        ORDER BY c.comment_id
    """).fetchall()
    if not pending:
        return 0
    key, model = configuration(root)
    prompt = (root / "prompt.txt").read_text(encoding="utf-8")
    saved = 0
    for start in range(0, len(pending), batch_size):
        items = dict(pending[start:start + batch_size])
        labels = request_labels(key, model, prompt, items)
        with db:
            for label in labels:
                comment_id = label["id"]
                text = items[comment_id]
                digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
                flag = label["side_effect_flag"] or label["topic"] == "side_effect"
                result = db.execute("""
                    INSERT INTO classifications
                    (comment_id, input_hash, topic, sentiment, side_effect_flag, reason)
                    SELECT comment_id, ?, ?, ?, ?, ? FROM comments
                    WHERE comment_id = ? AND comment_text = ?
                    ON CONFLICT (comment_id) DO NOTHING
                """, (digest, "side_effect" if flag else label["topic"], label["sentiment"],
                      flag, label["reason"].strip(), comment_id, text))
                saved += result.rowcount
        if start == 0 or (start // batch_size + 1) % 10 == 0 or start + batch_size >= len(pending):
            print(f"Classified {saved}/{len(pending)} pending comments", flush=True)
    return saved
