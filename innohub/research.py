"""Validate completed direct classifications and generate research artifacts."""

import csv
import hashlib
import io
import sqlite3
from contextlib import closing, redirect_stdout

from .direct_labels import SENTIMENTS, TOPICS
from .evaluate import main as evaluate
from .ingest import comment_text, timestamp
from .paths import DATA, OUTPUT, default_database
from .report import cell, publish, table

CSV_QUERY = """
SELECT c.comment_id, c.comment_text, c.source_post_id, c.post_id,
       ca.campaign_id, ca.campaign_name, pr.product_id, pr.product_name, p.platform,
       c.author_handle, c.created_at, c.edited_at, c.likes,
       a.topic, a.sentiment,
       CASE a.side_effect_flag WHEN 1 THEN 'true' ELSE 'false' END AS side_effect_flag,
       a.reason
FROM classifications a JOIN comments c USING (comment_id)
LEFT JOIN posts p USING (post_id) LEFT JOIN campaigns ca USING (campaign_id)
LEFT JOIN products pr USING (product_id)
ORDER BY c.comment_id
"""


def validate(db):
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("SQLite integrity check failed.")
    if db.execute("PRAGMA foreign_key_check").fetchall():
        raise ValueError("Broken database relationship.")
    rows = db.execute("""
        SELECT c.comment_id, c.comment_text, a.input_hash, a.topic,
               a.sentiment, a.side_effect_flag, a.reason
        FROM comments c LEFT JOIN classifications a USING (comment_id)
        WHERE c.comment_text IS NOT NULL OR a.comment_id IS NOT NULL
    """).fetchall()
    for comment_id, text, digest, topic, sentiment, flag, reason in rows:
        if (
            not text or hashlib.sha256(text.encode("utf-8")).hexdigest() != digest
            or topic not in TOPICS or sentiment not in SENTIMENTS
            or type(flag) is not int or flag not in (0, 1)
            or bool(flag) != (topic == "side_effect")
            or not reason or not 0 < len(reason.strip()) <= 180
        ):
            raise ValueError(f"Missing, invalid or stale classification for {comment_id}")
    if len(rows) != len({row[0] for row in rows}):
        raise ValueError("Duplicate comments or classifications.")
    if not rows:
        raise ValueError("No classifications to report.")
    return len(rows)


def bars(title, rows):
    maximum = max((count for _, count in rows), default=1) or 1
    items = "".join(
        f'<li><span>{cell(label)}</span><meter min="0" max="{maximum}" value="{count}">'
        f'{count}</meter><strong>{count:,}</strong></li>' for label, count in rows
    )
    return f'<section><h2>{cell(title)}</h2><ul>{items}</ul></section>'


def original_texts():
    originals = {}
    for source in sorted(DATA.glob("*/comments.csv")):
        with source.open(encoding="utf-8-sig", newline="") as target:
            for row in csv.DictReader(target):
                text = row["comment_text"]
                key = (row["comment_id"].strip(), comment_text(text), timestamp(row["edited_at"].strip()))
                originals[key] = text
    return originals


def generate(db, directory):
    total = validate(db)
    publish(db, directory)
    with (directory / "classified_comments_full.csv").open("w", encoding="utf-8-sig", newline="") as target:
        cursor = db.execute(CSV_QUERY)
        writer = csv.writer(target)
        fields = [column[0] for column in cursor.description]
        writer.writerow(fields[:2] + ["original_comment_text"] + fields[2:])
        originals = original_texts()
        edit_column = fields.index("edited_at")
        for row in cursor:
            key = (row[0], row[1], row[edit_column])
            writer.writerow(row[:2] + (originals.get(key),) + row[2:])

    topics = db.execute("SELECT topic, count(*) FROM classifications GROUP BY topic ORDER BY 2 DESC").fetchall()
    sentiment = db.execute("SELECT sentiment, count(*) FROM classifications GROUP BY sentiment ORDER BY 2 DESC").fetchall()
    campaigns = db.execute("""
        SELECT coalesce(ca.campaign_name, 'Unlinked post'),
               sum(a.sentiment='positive'), sum(a.sentiment='neutral'),
               sum(a.sentiment='negative'), sum(a.side_effect_flag), count(*)
        FROM classifications a JOIN comments c USING (comment_id)
        LEFT JOIN posts p USING (post_id) LEFT JOIN campaigns ca USING (campaign_id)
        GROUP BY ca.campaign_id ORDER BY ca.campaign_id IS NULL, ca.campaign_id
    """).fetchall()
    products = db.execute("""
        SELECT coalesce(pr.product_name, 'Unlinked post'), sum(a.side_effect_flag), count(*)
        FROM classifications a JOIN comments c USING (comment_id)
        LEFT JOIN posts p USING (post_id) LEFT JOIN campaigns ca USING (campaign_id)
        LEFT JOIN products pr USING (product_id)
        GROUP BY pr.product_id ORDER BY pr.product_id IS NULL, pr.product_name
    """).fetchall()
    flagged = sum(row[1] for row in products)
    if any(sum(row[-1] for row in distribution) != total for distribution in (topics, sentiment, campaigns, products)):
        raise ValueError("A distribution does not reconcile to the classified total.")
    if flagged != dict(topics).get("side_effect", 0) or flagged != sum(row[-2] for row in campaigns):
        raise ValueError("Side-effect distributions do not reconcile.")

    with io.StringIO() as evaluation, redirect_stdout(evaluation):
        evaluate()
        scores = evaluation.getvalue()
    (directory / "evaluation.txt").write_text(scores, encoding="utf-8")

    product_rows = [(name, count, base, f"{count / base:.1%}") for name, count, base in products]
    overview = f"{flagged:,} of {total:,} classified comments ({flagged / total:.1%}) describe a possible side effect."
    css = """
body{max-width:1050px;margin:2rem auto;padding:0 1rem;font:16px/1.55 system-ui;color:#182a33}
h1,h2{line-height:1.2} ul{list-style:none;padding:0} li{display:grid;grid-template-columns:
minmax(9rem,15rem) 1fr 4rem;gap:.8rem;align-items:center} meter{width:100%;height:1.3rem}
.scroll{overflow:auto} table{border-collapse:collapse;width:100%} td,th{padding:.45rem;text-align:left;
border-bottom:1px solid #c7d8dc} pre{white-space:pre-wrap;background:#f0f5f5;padding:1rem}
"""
    charts = "".join([
        bars("Topic distribution", topics),
        bars("Overall sentiment", sentiment),
        bars("Flags by product", [(name, count) for name, count, _ in products]),
    ])
    campaign_chart = "".join(
        f'<li><span>{cell(name)}</span><span role="img" aria-label="Positive {pos}, neutral {neu}, negative {neg}"'
        f' style="display:flex;height:1rem;background:#edf3f3">'
        f'<i style="flex:{pos};background:#278779"></i><i style="flex:{neu};background:#aab9c3"></i>'
        f'<i style="flex:{neg};background:#bb5645"></i></span><strong>{base:,}</strong></li>'
        for name, pos, neu, neg, _, base in campaigns
    )
    html = f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Campaign comment research results</title><style>{css}</style>
<h1>Campaign comment research results</h1>
<p>{overview} <a href="index.html">Open the review queue and ingredient comparisons</a>.</p>
{charts}
{table(("Product", "Flags", "Classified", "Flag rate"), product_rows)}
<h2>Campaign sentiment and safety flags</h2>
<p>Green represents positive sentiment, grey neutral and red negative. Totals are at right.</p>
<ul>{campaign_chart}</ul>
{table(("Campaign", "Positive", "Neutral", "Negative", "Flags", "Classified"), campaigns)}
<h2>Reference sample evaluation</h2><pre>{cell(scores)}</pre>
<p>Flags represent possible signals in fictional comments. Product and campaign labels come from
the associated post. Unlinked rows are shown separately.</p></html>
"""
    (directory / "research_results.html").write_text(html, encoding="utf-8")

    report = f"""# Campaign comment research report

Codex directly reviewed the German and English comments in the two supplied fictional exports. The
analysis prioritized new or worsening symptoms, including indirect reports, plausible temporal links,
and symptoms added in edits. Existing symptoms returning as relief wore off were treated as efficacy
complaints. Identical normalized texts shared a decision. Near-identical variants were shown with their
individual framing and endings before a decision was recorded. Python handled retrieval, exact-text
verification, persistence and aggregation.

## Findings

- {overview}
- Topic counts were {", ".join(f"{label.replace('_', ' ')} {count:,}" for label, count in topics)}.
- Sentiment counts were {", ".join(f"{label} {count:,} ({count / total:.1%})" for label, count in sentiment)}.
- Flag counts by source-post product were {", ".join(f"{name} {count} of {base} ({count / base:.1%})" for name, count, base in products)}.

Efficacy was the most common topic and positive was the largest sentiment group. Typical safety
signals included morning grogginess, constipation and skin burning. Some praise and usage questions
contained a safety report in an appended edit. Product flag percentages use classified comments
associated with each product and do not measure clinical incidence.

## Evaluation

```text
{scores.rstrip()}
```

The sample is small and the reference labels were present in the supplied workspace. The result is
a descriptive agreement check with no claim of blinded evaluation or guaranteed recall. The case
report includes 47 missing-text records in the human review queue. Their CSV placeholders are outside
these statistics. OpenFDA reports and comment flags describe different populations and have different
denominators.

See [browser report](research_results.html) for charts and campaign-level counts and the
[review page](index.html) for individual flags and ingredient reaction counts.
"""
    (directory / "research_report.md").write_text(report, encoding="utf-8")
    return total, flagged


if __name__ == "__main__":
    with closing(sqlite3.connect(default_database())) as database:
        total, flags = generate(database, OUTPUT)
        print(f"Verified {total} classifications and {flags} safety flags.")
