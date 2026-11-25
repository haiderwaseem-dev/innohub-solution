"""Publish an escaped, standalone HTML report and the required CSV."""

import csv
import os
import tempfile
from contextlib import contextmanager
from html import escape

from fda import ingredient_name

CSV_FIELDS = ("comment_id", "topic", "sentiment", "side_effect_flag", "reason")


@contextmanager
def output_file(path):
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="", dir=path.parent, delete=False
    ) as temporary:
        temp_path = temporary.name
        try:
            yield temporary
            temporary.close()
            os.replace(temp_path, path)
        finally:
            temporary.close()
            if os.path.exists(temp_path):
                os.unlink(temp_path)


def cell(value):
    return escape(str(value)) if value is not None else "—"


def table(headers, rows):
    head = "".join(f'<th scope="col">{cell(header)}</th>' for header in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{cell(value)}</td>" for value in row) + "</tr>"
        for row in rows
    )
    if not body:
        body = f'<tr><td colspan="{len(headers)}">No records</td></tr>'
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def publish(db, output):
    output.mkdir(parents=True, exist_ok=True)
    counts = db.execute("""
        SELECT count(*), count(a.comment_id), count(c.comment_text),
               coalesce(sum(a.side_effect_flag),0), count(*)-count(c.post_id)
        FROM comments c LEFT JOIN classifications a USING (comment_id)
    """).fetchone()
    total, labelled, text_count, flagged, orphans = counts
    pending, missing = text_count - labelled, total - text_count

    with output_file(output / "classified_comments.csv") as target:
        writer = csv.writer(target)
        writer.writerow(CSV_FIELDS)
        writer.writerows(db.execute("""
            SELECT c.comment_id,
                coalesce(a.topic, 'other'), coalesce(a.sentiment, 'neutral'),
                CASE WHEN a.side_effect_flag = 1 THEN 'true' ELSE 'false' END,
                coalesce(a.reason, 'Source text missing. Requires human review.')
            FROM comments c LEFT JOIN classifications a USING (comment_id)
            WHERE a.comment_id IS NOT NULL OR c.comment_text IS NULL
            ORDER BY c.comment_id
        """))

    sentiment = db.execute("""
        SELECT ca.campaign_name, count(c.comment_id),
               count(*) FILTER (WHERE a.sentiment = 'positive'),
               count(*) FILTER (WHERE a.sentiment = 'neutral'),
               count(*) FILTER (WHERE a.sentiment = 'negative'),
               count(c.comment_id)-count(a.comment_id)
        FROM campaigns ca LEFT JOIN posts p USING (campaign_id)
        LEFT JOIN comments c USING (post_id) LEFT JOIN classifications a USING (comment_id)
        GROUP BY ca.campaign_id ORDER BY ca.campaign_id
    """).fetchall()

    products = db.execute("""
        SELECT pr.product_name, pr.active_ingredient, coalesce(sum(a.side_effect_flag), 0),
               count(c.comment_id)-count(a.comment_id)
        FROM products pr LEFT JOIN campaigns ca USING (product_id)
        LEFT JOIN posts p USING (campaign_id) LEFT JOIN comments c USING (post_id)
        LEFT JOIN classifications a USING (comment_id)
        GROUP BY pr.product_id ORDER BY pr.product_id
    """).fetchall()
    product_rows = []
    for product, label, count, unclassified in products:
        ingredient = ingredient_name(label)
        query = db.execute("SELECT dataset_updated, retrieved_at FROM fda_queries WHERE ingredient = ?", (ingredient,)).fetchone()
        reactions = db.execute(
            "SELECT reaction, report_count FROM fda_reactions WHERE ingredient = ? ORDER BY rank", (ingredient,)
        ).fetchall()
        terms = "\n".join(f"{term.title()} ({reports:,})" for term, reports in reactions)
        if query:
            terms = (terms or "No matching reports") + f"\nSource date: {(query[0] or query[1])[:10]}"
        product_rows.append((product, label, count, unclassified, terms or "Unavailable"))

    review = db.execute("""
        SELECT c.comment_id,
               CASE WHEN a.side_effect_flag = 1 THEN 'Possible side effect'
                    WHEN c.comment_text IS NULL THEN 'Missing text'
                    ELSE 'Awaiting model' END,
               c.source_post_id || CASE WHEN c.post_id IS NULL THEN ' (unlinked)' ELSE '' END,
               p.platform, ca.campaign_name, pr.product_name, c.comment_text, a.reason
        FROM comments c LEFT JOIN classifications a USING (comment_id)
        LEFT JOIN posts p USING (post_id) LEFT JOIN campaigns ca USING (campaign_id)
        LEFT JOIN products pr USING (product_id)
        WHERE a.side_effect_flag = 1 OR a.comment_id IS NULL
        ORDER BY a.side_effect_flag DESC, (c.comment_text IS NULL) DESC, c.comment_id
    """).fetchall()
    cards = "".join(
        f'<div><strong>{value:,}</strong><span>{label}</span></div>'
        for label, value in [
            ("Comments", total), ("Model-labelled", labelled), ("Possible side effects", flagged),
            ("Awaiting model", pending), ("Missing text", missing), ("Unlinked posts", orphans),
        ]
    )
    status = (
        '<p class="notice">Classification in progress. Campaign sentiment and side-effect counts '
        'reflect the labels available so far. Awaiting-model rows are omitted from the CSV.</p>'
        if pending else ""
    )
    with output_file(output / "index.html") as target:
        target.write(f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Campaign Comment Insights</title>
<style>
* {{box-sizing:border-box}}
body {{margin:0;background:#f4f7f8;color:#172733;font:16px/1.5 system-ui,sans-serif}}
header {{background:#092d3a;color:white;padding:2.5rem max(1.25rem,calc((100% - 1300px)/2))}}
h1,h2 {{line-height:1.2;margin:0 0 1rem}}
nav {{display:flex;gap:1rem;flex-wrap:wrap}}
nav a {{color:#d0f3ed}}
main {{max-width:1340px;margin:auto;padding:1.4rem 1.25rem 3rem}}
section,.stats>div {{background:white;border:1px solid #d7e3e7;border-radius:.75rem;padding:1.25rem}}
section {{margin-top:1rem}}
.stats {{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:.65rem}}
.stats strong,.stats span {{display:block}}
.stats strong {{font-size:1.65rem;color:#0e665e}}
.notice {{padding:.85rem 1rem;background:#fff1cd;border-radius:.5rem}}
.scroll {{overflow-x:auto}}
table {{width:100%;border-collapse:collapse;font-size:.9rem}}
th,td {{text-align:left;vertical-align:top;padding:.6rem;border-bottom:1px solid #dbe4e7}}
th {{background:#e9f2f3}}
td {{white-space:pre-line;overflow-wrap:anywhere}}
a {{color:#08695e}}
</style></head><body>
<header><h1>Campaign Comment Insights</h1>
<nav aria-label="Report sections"><a href="#sentiment">Campaign sentiment</a>
<a href="#products">Product safety</a><a href="#review">Review queue</a>
<a href="classified_comments.csv" download>Download CSV</a></nav></header>
<main>{status}<div class="stats">{cards}</div>
<section id="sentiment"><h2>Sentiment by campaign</h2>
{table(("Campaign","Comments","Positive","Neutral","Negative","Unclassified"), sentiment)}</section>
<section id="products"><h2>Possible side effects by product</h2>
<p>OpenFDA counts reactions in reports that list the ingredient. The reports cannot establish causation or incidence.</p>
{table(("Product","Ingredient","Flagged comments","Unclassified","Top openFDA reactions"), product_rows)}</section>
<section id="review"><h2>Needs human review ({len(review):,})</h2>
<p>The queue includes model flags, missing text and comments awaiting classification. Unlinked comments retain their source post ID.</p>
{table(("Comment ID","Review status","Post ID","Platform","Campaign","Product","Comment","Model reason"), review)}
</section></main></body></html>""")
