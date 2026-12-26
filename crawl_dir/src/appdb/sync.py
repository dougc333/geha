"""Load raw/, runs/ and reviewed/ into the database. Only reads those folders."""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import pymupdf

from ..pipeline.artifact_io import sha256_file
from .database import Database
from .hidden import hidden_patterns, is_hidden
from .pii import RULES_VERSION, mask

_PAGE = re.compile(r"page-(\d+)$")


def _load(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _source_urls(crawl_root: Path) -> dict[str, str]:
    urls: dict[str, str] = {}
    analysis = _load(crawl_root / "reports" / "raw-analysis" / "corpus_analysis.json", {}) or {}
    for item in analysis.get("files", []):
        if item.get("download_url"):
            urls[item["rel_path"]] = item["download_url"]
    for item in (_load(crawl_root / "src" / "documents.json", {}) or {}).get("documents", []):
        if item.get("url") and item.get("relative_path"):
            urls[item["relative_path"]] = item["url"]
    return urls


def _approved_pages(folder: Path) -> dict[int, str]:
    """Page text from either layout: pages/page-001.md or pages/page-001/page.md."""
    pages: dict[int, str] = {}
    for path in sorted((folder / "pages").glob("page-*")):
        text_path = path / "page.md" if path.is_dir() else path
        match = _PAGE.search(path.stem)
        if match and text_path.suffix == ".md" and text_path.is_file():
            pages[int(match.group(1))] = text_path.read_text(encoding="utf-8", errors="replace")
    return pages


def _chunk_texts(run_dir: Path) -> list[str]:
    path = run_dir / "candidate" / "chunks.jsonl"
    if not path.is_file():
        return []
    texts = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            texts.append(str(json.loads(line).get("text", "")))
    return texts


def _scan_pdf(path: Path) -> tuple[bool, Counter[str]]:
    """Count PII in the PDF's own text. A scanned PDF has none, so it can't be checked here."""
    counts: Counter[str] = Counter()
    has_text = False
    try:
        with pymupdf.open(path) as pdf:
            for page in pdf:
                text = page.get_text()
                has_text = has_text or bool(text.strip())
                counts.update(mask(text)[1])
    except (RuntimeError, ValueError):  # damaged or locked file
        return False, Counter()
    return has_text, counts


def sync(db: Database, crawl_root: Path, runs_root: Path, reviewed_root: Path) -> dict[str, int]:
    raw_root = crawl_root / "raw"
    known = {row["rel_path"]: row for row in db.rows("SELECT * FROM raw_files")}
    urls = _source_urls(crawl_root)

    documents: dict[str, dict[str, str]] = {}
    raw_files = []
    # A document takes its name from its first copy, so copies that the dashboard hides come last.
    patterns = hidden_patterns(crawl_root)
    found = sorted(raw_root.rglob("*"), key=lambda path: (is_hidden(path.relative_to(raw_root).as_posix(), patterns), path))
    for path in found:
        if path.suffix.lower() != ".pdf" or not path.is_file():
            continue
        rel, stat = path.relative_to(raw_root).as_posix(), path.stat()
        old = known.get(rel)
        unchanged = old and old["byte_size"] == stat.st_size and old["mtime_ns"] == stat.st_mtime_ns
        digest = old["sha256"] if unchanged else sha256_file(path)
        raw_files.append((rel, digest, stat.st_size, stat.st_mtime_ns))
        entry = documents.setdefault(digest, {"title": path.stem, "family": rel.split("/")[0], "url": ""})
        entry["url"] = entry["url"] or urls.get(rel, "")

    scans = {row["sha256"]: row for row in db.rows("SELECT * FROM raw_scans") if row["rules"] == RULES_VERSION}
    new_scans = []
    for rel, digest, _, _ in raw_files:
        if digest not in scans:
            has_text, counts = _scan_pdf(raw_root / rel)
            scans[digest] = {"has_text": has_text, "counts": json.dumps(counts)}
            new_scans.append((digest, RULES_VERSION, has_text, scans[digest]["counts"]))

    runs = []
    newest: dict[str, tuple[str, Path]] = {}
    run_dirs = {p.parent for p in runs_root.glob("*/*/*/run-manifest.json")}
    run_dirs |= {p.parents[1] for p in runs_root.glob("*/*/*/candidate/chunks.jsonl")}
    for run_dir in sorted(run_dirs):
        manifest = _load(run_dir / "run-manifest.json", {}) or {}
        family, document_id, run_id = run_dir.relative_to(runs_root).parts
        digest = manifest.get("source_sha256") or None
        created = str(manifest.get("created_at", ""))
        qc = _load(run_dir / "qc-report.json", {}) or {}
        if digest:
            documents.setdefault(digest, {"title": document_id, "family": family, "url": ""})
            if (run_dir / "candidate" / "chunks.jsonl").is_file() and created >= newest.get(digest, ("",))[0]:
                newest[digest] = (created, run_dir)
        runs.append((f"{family}/{document_id}/{run_id}", digest, family, document_id, run_id, created, qc.get("status")))

    findings: dict[str, Counter[str]] = defaultdict(Counter)
    for digest, (_, run_dir) in newest.items():
        for text in _chunk_texts(run_dir):
            findings[digest].update(mask(text)[1])
    for digest in {digest for _, digest, _, _ in raw_files}:
        for kind, hits in json.loads(scans[digest]["counts"]).items():
            findings[digest][kind] = max(findings[digest][kind], hits)

    approved, pages, search = [], [], []
    for manifest_path in sorted(reviewed_root.glob("*/*/*/manifest.json")):
        manifest = _load(manifest_path, {}) or {}
        digest = manifest.get("source_sha256")
        if not digest:
            continue
        folder = manifest_path.parent
        family, document_id, version = folder.relative_to(reviewed_root).parts
        approved_id = f"{family}/{document_id}/{version}"
        documents.setdefault(digest, {"title": document_id, "family": family, "url": ""})
        texts = _approved_pages(folder)
        approved.append((approved_id, digest, family, document_id, version,
                         str(manifest.get("promotion_status", "unknown")), len(texts)))
        page_counts: Counter[str] = Counter()
        for number, text in texts.items():
            masked, counts = mask(text)
            page_counts.update(counts)
            pages.append((approved_id, number, text))
            search.append((approved_id, number, masked))
        for kind, hits in page_counts.items():
            findings[digest][kind] = max(findings[digest][kind], hits)

    with db.connect() as conn:
        conn.executemany(
            "INSERT INTO documents (sha256, title, family, source_url) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(sha256) DO UPDATE SET title = excluded.title, family = excluded.family, "
            "source_url = CASE WHEN excluded.source_url != '' THEN excluded.source_url ELSE source_url END",
            [(digest, d["title"], d["family"], d["url"]) for digest, d in documents.items()],
        )
        conn.executemany("INSERT OR REPLACE INTO raw_scans VALUES (?, ?, ?, ?)", new_scans)
        conn.execute("DELETE FROM raw_files")
        conn.executemany("INSERT INTO raw_files VALUES (?, ?, ?, ?)", raw_files)
        conn.executemany(
            "INSERT INTO runs (id, sha256, family, document_id, run_id, created_at, qc_status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET sha256 = excluded.sha256, "
            "created_at = excluded.created_at, qc_status = excluded.qc_status",
            runs,
        )
        for table in ("page_search", "approved_pages", "approved_documents", "pii_findings"):
            conn.execute(f"DELETE FROM {table}")
        conn.executemany("INSERT INTO approved_documents VALUES (?, ?, ?, ?, ?, ?, ?)", approved)
        conn.executemany("INSERT INTO approved_pages VALUES (?, ?, ?)", pages)
        conn.executemany("INSERT INTO page_search VALUES (?, ?, ?)", search)
        conn.executemany(
            "INSERT INTO pii_findings VALUES (?, ?, ?)",
            [(digest, kind, hits) for digest, kinds in findings.items() for kind, hits in kinds.items() if hits],
        )
    return {"documents": len(documents), "raw_files": len(raw_files), "runs": len(runs),
            "approved_documents": len(approved), "approved_pages": len(pages)}
