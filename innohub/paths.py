"""Locations shared by the pipeline, reports, and command-line tools."""

from pathlib import Path

PACKAGE = Path(__file__).resolve().parent
ROOT = PACKAGE.parent
DATA = ROOT / "data"
CHECKPOINTS = DATA / "checkpoints"
SAMPLE = DATA / "reference" / "labelled_sample.csv"
OUTPUT = ROOT / "output"
SQL = PACKAGE / "sql"
PROMPT = PACKAGE / "prompts" / "classification.txt"
DASHBOARD_TEMPLATE = PACKAGE / "templates" / "dashboard.html"


def default_database():
    current = ROOT / "storage" / "campaigns.sqlite3"
    legacy = ROOT / "campaigns.sqlite3"
    if legacy.exists() and not current.exists():
        return legacy
    return current
