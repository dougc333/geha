"""Separate BM25 indexes for the plan documents: one SQLite FTS5 file per plan group and year.

The group and year come from the path, such as ``medical/pshb/2027-…``. A 2026 document and its
2027 revision therefore never share an index. The text is the Docling chunks of each document's
newest pipeline run, approved or not; ``bm25_index`` holds only approved documents. The label rules
are the same: public text as it is, internal text masked, everything else left out.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Any

from ..appdb.pii import mask_json
from .bm25_index import INDEXED_LABELS
from .masking import read_chunks

GROUPS = {"medical/fehb": "fehb", "medical/pshb": "pshb", "dental/fedvip": "fedvip"}
LONG_PDF_PAGES = 100
SOURCE = "docling"
_NAME = re.compile(r"(?P<folder>[^/]+/[^/]+)/(?P<year>20\d\d)-[^/]+\.pdf")
_DOTS = re.compile(r"\.{5,}")
_INDEX = re.compile(r"([a-z]+)-(20\d\d)")
_SCHEMA = """
CREATE TABLE documents (sha256 TEXT PRIMARY KEY, rel_path TEXT, label TEXT, pages INTEGER, pages_without_text INTEGER,
                        passage_count INTEGER, run TEXT);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
CREATE VIRTUAL TABLE passages USING fts5(
  sha256 UNINDEXED, page UNINDEXED, section, body, tokenize = 'porter unicode61'
);
"""


def index_key(rel_path: str) -> str | None:
    """``pshb-2027`` for ``medical/pshb/2027-….pdf``; None for a document that isn't for one plan year."""
    match = _NAME.fullmatch(rel_path)
    group = GROUPS.get(match["folder"]) if match else None
    return f"{group}-{match['year']}" if match and group else None


def plan(files: list[dict[str, Any]]) -> dict[str, dict[str, dict[str, Any]]]:
    """Which documents belong in each index now. ``files`` has rel_path, sha256, label and run."""
    indexes: dict[str, dict[str, dict[str, Any]]] = {}
    for file in sorted(files, key=lambda file: file["rel_path"]):
        key = index_key(file["rel_path"])
        if key and file["label"] in INDEXED_LABELS:
            indexes.setdefault(key, {}).setdefault(file["sha256"], file)
    return dict(sorted(indexes.items()))


def is_contents(text: str) -> bool:
    """A contents or index page: "Emergency services ......... 86" only points to another page."""
    return bool(_DOTS.search(text)) and "$" not in text


def _build_one(
    path: Path, runs_root: Path, documents: dict[str, dict[str, Any]], meta: dict[str, str]
) -> None:
    temporary = path.with_suffix(".building")
    temporary.unlink(missing_ok=True)
    connection = sqlite3.connect(temporary)
    try:
        with connection:
            connection.executescript(_SCHEMA)
            for digest, file in documents.items():
                chunks = read_chunks(runs_root / file["run"] / "candidate" / "chunks.jsonl")
                if file["label"] != "public":
                    chunks = [mask_json(chunk) for chunk in chunks]
                pages = sum(1 for _ in (runs_root / file["run"] / "pages").glob("page-*"))
                covered = {page for chunk in chunks for page in chunk["pages"]}
                rows = [
                    (digest, ",".join(map(str, chunk["pages"])), chunk["section"], chunk["text"])
                    for chunk in chunks if not is_contents(chunk["text"])
                ]
                connection.execute(
                    "INSERT INTO documents VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (digest, file["rel_path"], file["label"], pages, pages - len(covered), len(rows), file["run"]),
                )
                connection.executemany("INSERT INTO passages VALUES (?, ?, ?, ?)", rows)
            connection.executemany("INSERT INTO meta VALUES (?, ?)", {**meta, "source": SOURCE}.items())
    finally:
        connection.close()
    temporary.replace(path)


def _chunked(documents: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {digest: file for digest, file in documents.items() if file["run"]}


def build(index_root: Path, runs_root: Path, files: list[dict[str, Any]], **meta: str) -> dict[str, int]:
    """Build every index that has at least one chunked document. The others are left as they are."""
    index_root.mkdir(parents=True, exist_ok=True)
    (index_root / ".gitignore").write_text("*\n", encoding="utf-8")
    ready = {key: _chunked(documents) for key, documents in plan(files).items() if _chunked(documents)}
    for key, documents in ready.items():
        _build_one(index_root / f"{key}.sqlite", runs_root, documents, meta)
    return {"indexes": len(ready), "documents": sum(map(len, ready.values()))}


def _open(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def describe(index_root: Path, files: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every index that should exist: its documents, and whether the file is missing or out of date."""
    result = []
    for key, documents in plan(files).items():
        path, (group, year) = index_root / f"{key}.sqlite", key.split("-")
        item: dict[str, Any] = {"key": key, "group": group, "year": int(year), "built_at": None, "built_by": None, "source": None}
        now = {digest: (file["rel_path"], file["label"], file["run"]) for digest, file in _chunked(documents).items()}
        if path.is_file():
            connection = _open(path)
            try:
                rows = [dict(row) for row in connection.execute("SELECT * FROM documents ORDER BY rel_path")]
                item.update({row["key"]: row["value"] for row in connection.execute("SELECT * FROM meta")})
            finally:
                connection.close()
            stale = now != {row["sha256"]: (row["rel_path"], row["label"], row.get("run")) for row in rows}
        else:
            rows, stale = [], False
        result.append({
            **item, "stale": stale and bool(now), "total": len(documents),
            "not_chunked": [file["rel_path"] for file in documents.values() if not file["run"]], "passages": sum(row["passage_count"] for row in rows),
            "documents": [{**row, "long": row["pages"] >= LONG_PDF_PAGES} for row in rows],
        })
    return result


def search(
    index_root: Path, key: str, query: str, labels: dict[str, str | None], limit: int = 10
) -> list[dict[str, Any]] | None:
    """Best passages in one index, or None if it isn't built. BM25 scores compare only inside one index."""
    if not _INDEX.fullmatch(key) or not (index_root / f"{key}.sqlite").is_file():
        return None
    words = " OR ".join('"' + word.replace('"', '""') + '"' for word in query.split()[:20])
    if not words:
        return []
    connection = _open(index_root / f"{key}.sqlite")
    try:
        rows = connection.execute(
            "SELECT d.sha256, d.rel_path, d.label, d.pages, p.page, p.section, -bm25(passages, 0, 0, 1, 1) AS score, "
            "snippet(passages, 3, char(2), char(3), ' … ', 40) AS snippet "
            "FROM passages p JOIN documents d USING (sha256) WHERE passages MATCH ? "
            "ORDER BY bm25(passages, 0, 0, 1, 1) LIMIT 200", (words,),
        ).fetchall()
    finally:
        connection.close()
    # A label changed since the build takes effect at once.
    return [
        {**dict(row), "long": row["pages"] >= LONG_PDF_PAGES} for row in rows if labels.get(row["sha256"]) == row["label"]
    ][:limit]
