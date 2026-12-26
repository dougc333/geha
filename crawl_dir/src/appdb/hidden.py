"""Documents the dashboard leaves out: listed in ``src/hidden_in_app.json``, or removed in the app. No file is deleted."""

from __future__ import annotations

import json
from fnmatch import fnmatchcase
from pathlib import Path

from .database import Database


def hidden_patterns(crawl_root: Path) -> tuple[str, ...]:
    path = crawl_root / "src" / "hidden_in_app.json"
    return tuple(json.loads(path.read_text(encoding="utf-8"))["hide"]) if path.is_file() else ()


def is_hidden(rel_path: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatchcase(rel_path, pattern) for pattern in patterns)


def removed_documents(db: Database) -> set[str]:
    return {row["sha256"] for row in db.rows("SELECT sha256 FROM removed_documents")}


def hidden_documents(db: Database, crawl_root: Path) -> set[str]:
    return removed_documents(db) | documents_hidden_by_path(db, crawl_root)


def documents_hidden_by_path(db: Database, crawl_root: Path) -> set[str]:
    """Documents whose every copy is hidden. One with a copy elsewhere in raw/ is still shown."""
    patterns = hidden_patterns(crawl_root)
    if not patterns:
        return set()
    paths: dict[str, list[str]] = {
        row["sha256"]: [f"{row['family']}/{row['title']}"] for row in db.rows("SELECT sha256, family, title FROM documents")
    }
    copies: dict[str, list[str]] = {}
    for row in db.rows("SELECT sha256, rel_path FROM raw_files"):
        copies.setdefault(row["sha256"], []).append(row["rel_path"])
    return {
        digest for digest, names in {**paths, **copies}.items() if all(is_hidden(name, patterns) for name in names)
    }
