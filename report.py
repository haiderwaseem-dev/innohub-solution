"""Publish an escaped, standalone HTML report and the required CSV."""

import csv
import os
import tempfile
from contextlib import contextmanager
from html import escape
from pathlib import Path
from string import Template

from fda import ingredient_name

CSV_FIELDS = ("comment_id", "topic", "sentiment", "side_effect_flag", "reason")
DASHBOARD = Template(Path(__file__).with_name("dashboard.html").read_text(encoding="utf-8"))


def sentiment_chart(rows):
    bars = []
    for name, total, positive, neutral, negative, unclassified in rows:
        segments = []
        for label, count in (("positive", positive), ("neutral", neutral),
                             ("negative", negative), ("unclassified", unclassified)):
            if count:
                segments.append(f'<span class="{label}" style="flex:{count}" title="{label.title()} · {count:,}"></span>')
        summary = f"{positive:,} positive, {neutral:,} neutral, {negative:,} negative, {unclassified:,} unclassified"
        bars.append(
            f'<div class="campaign"><span>{cell(name)}</span>'
            f'<div class="bar" role="img" aria-label="{summary}">{"".join(segments)}</div>'
            f'<strong>{total:,}</strong></div>'
        )
    return "".join(bars) or '<p class="muted">No campaigns imported.</p>'


def product_cards(rows):
    cards = []
    for product, ingredient, flagged, unclassified, reactions, source_date in rows:
        reaction_rows = "".join(
            f"<li><span>{cell(term.title())}</span><strong>{count:,}</strong></li>"
            for term, count in reactions
        )
        detail = (
            f'<details><summary>View {len(reactions)} openFDA reactions</summary>'
            f'<ul>{reaction_rows}</ul><small>Source date {cell(source_date)}</small></details>'
            if reactions else f'<small>{"No matching openFDA reports" if source_date else "openFDA data unavailable"}</small>'
        )
        cards.append(f"""
        <article class="product-card">
          <div class="product-header"><div><h3>{cell(product)}</h3><p>{cell(ingredient)}</p></div>
          <div class="flag-count"><strong>{flagged:,}</strong><span>Flagged</span></div></div>
          {f'<small>{unclassified:,} unclassified</small>' if unclassified else ''}
          {detail}
        </article>""")
    return "".join(cards) or '<p class="muted">No products imported.</p>'


def review_table(rows):
    badge_classes = {"Possible side effect": "flagged", "Missing text": "missing", "Awaiting model": "pending"}
    output = []
    for cid, status, post, platform, campaign, product, comment, reason in rows:
        output.append(f"""
          <tr data-review-row data-status="{cell(status)}" data-product="{cell(product)}">
            <td><span class="badge {badge_classes[status]}">{cell(status)}</span>
                <span class="subline">{cell(cid)}</span></td>
            <td>{cell(comment)}<span class="subline">{cell(reason) if reason else ''}</span></td>
            <td><strong>{cell(product)}</strong><span class="subline">{cell(campaign)}</span></td>
            <td>{cell(post)}<span class="subline">{cell(platform)}</span></td>
          </tr>""")
    return "".join(output)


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
        source_date = (query[0] or query[1])[:10] if query else None
        product_rows.append((product, label, count, unclassified, reactions, source_date))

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
        ORDER BY coalesce(a.side_effect_flag, 0) DESC, (c.comment_text IS NULL) DESC, c.comment_id
    """).fetchall()
    cards = "".join(
        f'<article class="metric {tone}"><span>{label}</span><strong>{value:,}</strong><small>{detail}</small></article>'
        for label, value, detail, tone in [
            ("Total comments", total, f"{missing:,} with missing text", ""),
            ("Model-labelled", labelled, f"{pending:,} awaiting classification", ""),
            ("Possible side effects", flagged, f"{flagged / labelled:.1%} of labelled comments" if labelled else "No labels yet", "highlight"),
            ("Needs human review", len(review), f"{orphans:,} unlinked posts across all comments", ""),
        ]
    )
    status = (
        '<p class="notice">Classification in progress. Campaign sentiment and side-effect counts '
        'reflect the labels available so far. Awaiting-model rows are omitted from the CSV.</p>'
        if pending else ""
    )
    with output_file(output / "index.html") as target:
        target.write(DASHBOARD.substitute(
            status=status, cards=cards, campaigns=sentiment_chart(sentiment),
            campaign_table=table(("Campaign", "Total", "Positive", "Neutral", "Negative", "Unclassified"), sentiment),
            products=product_cards(product_rows), review=review_table(review),
            review_count=f"{len(review):,}",
        ))
