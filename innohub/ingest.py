"""Normalize a delivery and merge it into SQLite in one transaction."""

import csv
import html
import re
import unicodedata
from datetime import datetime, timezone

PLATFORMS = {
    "fb": "Facebook", "facebook": "Facebook", "ig": "Instagram",
    "insta": "Instagram", "instagram": "Instagram", "tiktok": "TikTok",
    "yt": "YouTube", "youtube": "YouTube",
}


def date(value):
    return datetime.strptime(value, "%d.%m.%Y" if "." in value else "%Y-%m-%d").date().isoformat()


def timestamp(value):
    if not value:
        return None
    if re.fullmatch(r"\d{10}", value):
        parsed = datetime.fromtimestamp(int(value), timezone.utc)
    elif re.match(r"^\d{2}\.\d{2}\.\d{4} ", value):
        parsed = datetime.strptime(value, "%d.%m.%Y %H:%M")
    elif "/" in value:
        parsed = datetime.strptime(value, "%m/%d/%Y %I:%M %p")
    else:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed.isoformat(timespec="seconds")


def number(value):
    if not value:
        return None
    if not re.fullmatch(r"(?:\d+|\d{1,3}(?:\.\d{3})+)", value):
        raise ValueError(f"Unexpected integer format {value!r}")
    return int(value.replace(".", ""))


def comment_text(value):
    value = unicodedata.normalize("NFC", html.unescape(value))
    value = " ".join(value.split())
    return None if value.casefold() in {"", "null", "n/a"} else value


CONVERTERS = {
    "launch_date": date, "start_date": date, "end_date": date,
    "published_at": timestamp, "created_at": timestamp, "edited_at": timestamp,
    "budget_eur": number, "impressions": number, "likes": number,
    "platform": lambda value: PLATFORMS.get(value.casefold(), value),
    "product_id": lambda value: re.sub(r"^P(\d)$", r"P0\1", value),
    "comment_text": comment_text,
}
TABLE_COLUMNS = {
    "products": "product_id product_name category form active_ingredient launch_date",
    "campaigns": "campaign_id product_id campaign_name start_date end_date budget_eur target_age",
    "posts": "post_id campaign_id platform published_at impressions likes",
    "comments": "comment_id post_id author_handle created_at edited_at comment_text likes",
}


def rows(path, columns):
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source, strict=True)
        if set(reader.fieldnames or []) != set(columns):
            raise ValueError(f"{path}: expected columns {', '.join(columns)}")
        for raw in reader:
            try:
                if None in raw or any(raw[key] is None for key in columns):
                    raise ValueError("wrong number of fields")
                row = {}
                for key in columns:
                    value = raw[key].strip()
                    row[key] = CONVERTERS[key](value) if key in CONVERTERS else value
                if any(not row[key] for key in columns if key.endswith("_id")):
                    raise ValueError("blank ID")
                yield row
            except ValueError as exc:
                raise ValueError(f"{path}:{reader.line_num}: {exc}") from exc


def load(db, directory):
    if not (directory / "comments.csv").is_file():
        raise ValueError(f"{directory}: comments.csv is required")
    counts = {}
    with db:
        for table, column_list in TABLE_COLUMNS.items():
            path = directory / f"{table}.csv"
            if not path.is_file():
                continue
            columns = column_list.split()
            unique = {}
            for row in rows(path, columns):
                key = row[columns[0]]
                previous = unique.get(key)
                if previous is not None and previous != row:
                    old_edit = previous.get("edited_at") or ""
                    new_edit = row.get("edited_at") or ""
                    if old_edit > new_edit:
                        continue
                    if old_edit == new_edit:
                        raise ValueError(f"{path}: conflicting rows for {key} with equal precedence")
                unique[key] = row
            counts[table] = len(unique)
            for row in unique.values():
                condition = ""
                if table == "comments":
                    row["source_post_id"] = row["post_id"]
                    parent = db.execute("SELECT post_id FROM posts WHERE post_id = ?", (row["post_id"],))
                    row["post_id"] = row["post_id"] if parent.fetchone() else None
                    condition = (
                        " WHERE coalesce(excluded.edited_at, '') >= coalesce(comments.edited_at, '')"
                        " AND (coalesce(excluded.edited_at, '') > coalesce(comments.edited_at, '')"
                        " OR excluded.comment_text IS NOT DISTINCT FROM comments.comment_text"
                        " OR excluded.edited_at IS NULL)"
                    )
                fields = ", ".join(row)
                placeholders = ", ".join("?" for _ in row)
                updates = ", ".join(f"{key}=excluded.{key}" for key in row if key != columns[0])
                db.execute(
                    f"INSERT INTO {table} ({fields}) VALUES ({placeholders}) "
                    f"ON CONFLICT ({columns[0]}) DO UPDATE SET {updates}{condition}",
                    tuple(row.values()),
                )
        db.execute(
            "UPDATE comments SET post_id = source_post_id WHERE post_id IS NULL "
            "AND source_post_id IN (SELECT post_id FROM posts)"
        )
    return counts
