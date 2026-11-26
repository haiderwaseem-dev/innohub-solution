"""Get and cache openFDA aggregate reaction counts."""

import json
import re
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen

ALIASES = {"diphenhydramine hcl": ("diphenhydramine", "diphenhydramine hydrochloride")}


def ingredient_name(label):
    return re.sub(r"\s*\d+(?:[.,]\d+)?\s*(?:mg|g|%)$", "", label.strip().casefold())


def refresh(db, force=False):
    warnings = []
    ingredients = {ingredient_name(label) for label, in db.execute("SELECT active_ingredient FROM products")}
    for ingredient in sorted(ingredients):
        if not force and db.execute("SELECT 1 FROM fda_queries WHERE ingredient = ?", (ingredient,)).fetchone():
            continue
        field = "patient.drug.openfda.substance_name.exact"
        terms = ALIASES.get(ingredient, (ingredient,))
        search = " OR ".join(f'{field}:{json.dumps(term.upper())}' for term in terms)
        url = "https://api.fda.gov/drug/event.json?" + urlencode({
            "search": search,
            "count": "patient.reaction.reactionmeddrapt.exact",
            "limit": 10,
        })
        try:
            with urlopen(url, timeout=30) as response:
                data = json.load(response)
            reactions = [(item["term"], int(item["count"])) for item in data["results"][:10]]
            updated = data["meta"].get("last_updated")
        except HTTPError as exc:
            if exc.code != 404 or json.load(exc).get("error", {}).get("code") != "NOT_FOUND":
                warnings.append(f"{ingredient}: openFDA HTTP {exc.code}")
                continue
            reactions, updated = [], None
        except (URLError, TimeoutError, KeyError, ValueError) as exc:
            warnings.append(f"{ingredient}: openFDA request failed ({exc})")
            continue
        with db:
            db.execute("""
                INSERT INTO fda_queries VALUES (?, ?, ?, ?)
                ON CONFLICT (ingredient) DO UPDATE SET search=excluded.search,
                retrieved_at=excluded.retrieved_at, dataset_updated=excluded.dataset_updated
            """, (ingredient, search, datetime.now(timezone.utc).isoformat(), updated))
            db.execute("DELETE FROM fda_reactions WHERE ingredient = ?", (ingredient,))
            db.executemany("INSERT INTO fda_reactions VALUES (?, ?, ?, ?)", [
                (ingredient, rank, term, count) for rank, (term, count) in enumerate(reactions, 1)
            ])
    return warnings
