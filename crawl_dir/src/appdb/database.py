"""SQLite database for the dashboard: documents, runs, approved pages, accounts and the audit log.

The files under raw/, runs/ and reviewed/ stay the source of truth. ``sync`` rebuilds the
document tables from them. Labels, accounts and the audit log exist only here, so back this
file up.
"""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

LABELS = ("public", "internal", "contains_pii")

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
  sha256 TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  family TEXT NOT NULL,
  source_url TEXT NOT NULL DEFAULT '',
  -- NULL means nobody has labeled it. Unlabeled is handled as contains_pii everywhere.
  label TEXT CHECK (label IN ('public', 'internal', 'contains_pii')),
  labeled_by TEXT,
  labeled_at TEXT
);
CREATE TABLE IF NOT EXISTS raw_files (
  rel_path TEXT PRIMARY KEY,
  sha256 TEXT NOT NULL REFERENCES documents(sha256),
  byte_size INTEGER NOT NULL,
  mtime_ns INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY,
  sha256 TEXT REFERENCES documents(sha256),
  family TEXT NOT NULL,
  document_id TEXT NOT NULL,
  run_id TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT '',
  qc_status TEXT
);
-- Extractions started from the Pipeline tab. created_by is who started the run.
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY,
  sha256 TEXT NOT NULL REFERENCES documents(sha256),
  run_id TEXT NOT NULL UNIQUE,      -- family/document/run under runs/
  rel_path TEXT NOT NULL,
  version TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'done', 'failed')),
  error TEXT NOT NULL DEFAULT '',
  created_by TEXT NOT NULL,
  created_at TEXT NOT NULL,
  finished_at TEXT,
  started_at TEXT,
  pages INTEGER
);
CREATE TABLE IF NOT EXISTS removed_documents (  -- taken out of the app; no file is deleted
  sha256 TEXT PRIMARY KEY REFERENCES documents(sha256),
  removed_by TEXT NOT NULL,
  removed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chunk_reviews (
  run_id TEXT NOT NULL,
  chunk_id TEXT NOT NULL,
  verdict TEXT NOT NULL CHECK (verdict IN ('good', 'problem')),
  note TEXT NOT NULL DEFAULT '',
  reviewer TEXT NOT NULL,
  at TEXT NOT NULL,
  PRIMARY KEY (run_id, chunk_id)
);
CREATE TABLE IF NOT EXISTS approved_documents (
  id TEXT PRIMARY KEY,              -- family/document/version under reviewed/
  sha256 TEXT NOT NULL REFERENCES documents(sha256),
  family TEXT NOT NULL,
  document_id TEXT NOT NULL,
  version TEXT NOT NULL,
  status TEXT NOT NULL,             -- 'promoted' (whole run passed) or 'partial' (page approvals)
  page_count INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS approved_pages (
  approved_id TEXT NOT NULL REFERENCES approved_documents(id) ON DELETE CASCADE,
  page INTEGER NOT NULL,
  text TEXT NOT NULL,
  PRIMARY KEY (approved_id, page)
);
-- Holds masked text only, so a search can neither show nor confirm a masked value.
CREATE VIRTUAL TABLE IF NOT EXISTS page_search USING fts5(
  approved_id UNINDEXED, page UNINDEXED, body, tokenize = 'porter unicode61'
);
CREATE TABLE IF NOT EXISTS pii_findings (
  sha256 TEXT NOT NULL REFERENCES documents(sha256),
  kind TEXT NOT NULL,
  hits INTEGER NOT NULL,
  PRIMARY KEY (sha256, kind)
);
-- PII counts from each source PDF's own text. A PDF is read again only if the rules change.
CREATE TABLE IF NOT EXISTS raw_scans (
  sha256 TEXT PRIMARY KEY,
  rules TEXT NOT NULL,
  has_text INTEGER NOT NULL,
  counts TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS users (
  username TEXT PRIMARY KEY COLLATE NOCASE,
  password_hash TEXT NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('viewer', 'reviewer', 'operator', 'admin')),
  active INTEGER NOT NULL DEFAULT 1,
  must_change_password INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY,
  username TEXT NOT NULL COLLATE NOCASE REFERENCES users(username) ON DELETE CASCADE,
  expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS login_failures (
  username TEXT NOT NULL COLLATE NOCASE,
  address TEXT NOT NULL,
  at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY,
  at TEXT NOT NULL,
  username TEXT NOT NULL,
  action TEXT NOT NULL,
  target TEXT NOT NULL DEFAULT '',
  detail TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS runs_sha ON runs(sha256);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_log
  BEGIN SELECT RAISE(ABORT, 'the audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_log
  BEGIN SELECT RAISE(ABORT, 'the audit log is append-only'); END;
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Database:
    """Opens one short-lived connection per operation, so it is safe to use from worker threads."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not self.path.exists():
            os.close(os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600))
        ignore = self.path.parent / ".gitignore"
        if not ignore.exists():
            ignore.write_text("# Accounts, labels and document text. Never commit.\n*\n", encoding="utf-8")
        with self.connect() as conn:
            conn.executescript(SCHEMA)
            known = {row["name"] for row in conn.execute("PRAGMA table_info(jobs)")}
            for column in ("started_at TEXT", "pages INTEGER"):  # added after the first databases were made
                if column.split()[0] not in known:
                    conn.execute(f"ALTER TABLE jobs ADD COLUMN {column}")

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """Commit on success, roll back on error, always close."""
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def rows(self, sql: str, params: tuple | dict = ()) -> list[dict[str, Any]]:
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(sql, params)]

    def row(self, sql: str, params: tuple | dict = ()) -> dict[str, Any] | None:
        found = self.rows(sql, params)
        return found[0] if found else None

    def audit(self, username: str, action: str, target: str = "", **detail: Any) -> None:
        with self.connect() as conn:
            write_audit(conn, username, action, target, **detail)


def write_audit(conn: sqlite3.Connection, username: str, action: str, target: str = "", **detail: Any) -> None:
    conn.execute(
        "INSERT INTO audit_log (at, username, action, target, detail) VALUES (?, ?, ?, ?, ?)",
        (now_iso(), username, action, target, json.dumps(detail, sort_keys=True)),
    )
