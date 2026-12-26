"""BM25 search over approved documents, stored as one SQLite FTS5 file.

Only documents labeled public or internal go in, and internal text is masked first. Documents
that contain PII or have no label stay out, because other programs can read this file directly.
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from ..appdb.pii import mask_json
from .masking import read_chunks

INDEXED_LABELS = ("public", "internal")
_PAGE = re.compile(r"page-(\d+)$")
_SCHEMA = """
CREATE TABLE documents (approved_id TEXT PRIMARY KEY, sha256 TEXT, label TEXT, document_id TEXT, chunk_count INTEGER);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
CREATE VIRTUAL TABLE chunks USING fts5(
  chunk_id UNINDEXED, approved_id UNINDEXED, pages UNINDEXED, section, body, tokenize = 'porter unicode61'
);
"""


def newest_approved(reviewed_root: Path) -> dict[str, dict[str, Any]]:
    """One version per document: a fully approved run first, then the latest."""
    best: dict[tuple[str, str], tuple[tuple[bool, str, str], dict[str, Any]]] = {}
    for path in reviewed_root.glob("*/*/*/manifest.json"):
        manifest = json.loads(path.read_text(encoding="utf-8"))
        family, document_id, version = path.parent.relative_to(reviewed_root).parts
        full = manifest.get("promotion_status") == "promoted"
        rank = (full, str(manifest.get("promoted_at", "")), version)
        entry = {
            "approved_id": f"{family}/{document_id}/{version}", "document_id": document_id, "folder": path.parent,
            "sha256": manifest.get("source_sha256"), "full": full, "run_id": manifest.get("run_id"),
        }
        if (family, document_id) not in best or rank > best[(family, document_id)][0]:
            best[(family, document_id)] = (rank, entry)
    return {entry["approved_id"]: entry for _, entry in best.values()}


def _chunks(entry: dict[str, Any]) -> list[dict[str, Any]]:
    folder: Path = entry["folder"]
    if (folder / "chunks.jsonl").is_file():
        return read_chunks(folder / "chunks.jsonl")
    # Documents approved page by page have no chunks, so each approved page is one entry.
    pages = []
    for path in sorted((folder / "pages").glob("page-*")):
        text_path = path / "page.md" if path.is_dir() else path
        match = _PAGE.search(path.stem)
        if match and text_path.suffix == ".md" and text_path.is_file():
            number = int(match.group(1))
            pages.append({
                "chunk_id": f"{entry['document_id']}-page-{number:03d}", "pages": [number], "section": "",
                "text": text_path.read_text(encoding="utf-8", errors="replace"),
            })
    return pages


def wanted(reviewed_root: Path, labels: dict[str, str | None]) -> dict[str, str]:
    """The approved documents that belong in the index now, with their labels."""
    return {
        approved_id: str(labels[entry["sha256"]])
        for approved_id, entry in newest_approved(reviewed_root).items()
        if labels.get(entry["sha256"]) in INDEXED_LABELS
    }


def build(index_path: Path, reviewed_root: Path, labels: dict[str, str | None], **meta: str) -> dict[str, int]:
    index_path.parent.mkdir(parents=True, exist_ok=True)
    ignore = index_path.parent / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n", encoding="utf-8")
    temporary = index_path.with_suffix(".building")
    temporary.unlink(missing_ok=True)
    approved, total = newest_approved(reviewed_root), 0
    chosen = wanted(reviewed_root, labels)
    connection = sqlite3.connect(temporary)
    try:
        with connection:
            connection.executescript(_SCHEMA)
            for approved_id, label in chosen.items():
                entry = approved[approved_id]
                chunks = [chunk if label == "public" else mask_json(chunk) for chunk in _chunks(entry)]
                connection.execute(
                    "INSERT INTO documents VALUES (?, ?, ?, ?, ?)",
                    (approved_id, entry["sha256"], label, entry["document_id"], len(chunks)),
                )
                connection.executemany("INSERT INTO chunks VALUES (?, ?, ?, ?, ?)", [
                    (chunk["chunk_id"], approved_id, ",".join(map(str, chunk.get("pages", []))),
                     chunk.get("section", ""), chunk.get("text", ""))
                    for chunk in chunks
                ])
                total += len(chunks)
            connection.executemany("INSERT INTO meta VALUES (?, ?)", meta.items())
    finally:
        connection.close()
    temporary.replace(index_path)
    return {"documents": len(chosen), "chunks": total}


def _open(index_path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"{index_path.resolve().as_uri()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def describe(index_path: Path) -> dict[str, Any] | None:
    if not index_path.is_file():
        return None
    connection = _open(index_path)
    try:
        documents = [dict(row) for row in connection.execute("SELECT * FROM documents")]
        meta = {row["key"]: row["value"] for row in connection.execute("SELECT * FROM meta")}
    finally:
        connection.close()
    return {**meta, "documents": {row["approved_id"]: row["label"] for row in documents},
            "chunks": sum(row["chunk_count"] for row in documents)}


def search(index_path: Path, query: str, labels: dict[str, str | None], limit: int = 20) -> list[dict[str, Any]]:
    """Best matches first. A document whose label changed since the build is left out."""
    words = " OR ".join('"' + word.replace('"', '""') + '"' for word in query.split()[:20])
    if not words:
        return []
    connection = _open(index_path)
    try:
        rows = connection.execute(
            "SELECT c.chunk_id, c.pages, c.section, d.approved_id, d.document_id, d.label, d.sha256, "
            "-bm25(chunks) AS score, snippet(chunks, 4, '', '', ' … ', 30) AS snippet "
            "FROM chunks c JOIN documents d USING (approved_id) WHERE chunks MATCH ? ORDER BY bm25(chunks) LIMIT 200",
            (words,),
        ).fetchall()
    finally:
        connection.close()
    return [
        {key: row[key] for key in row.keys() if key != "sha256"} for row in rows if labels.get(row["sha256"]) == row["label"]
    ][:limit]
