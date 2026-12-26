"""The chatbot's data, made only from what the table reviewer has extracted from approved boxes.

There is nothing to refresh by hand. Before each lookup the extracted files are checked, and if any has changed the database is
made again from them. If that fails, lookups stop with an error; the earlier data is never used instead.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

from chatbot.load import rules, tables, text

REVIEWER = Path(__file__).resolve().parents[1]
EXTRACTED, PAGES, ANNOTATIONS = REVIEWER / "extracted", REVIEWER / "pages", REVIEWER / "annotations"
WORDS = Path(__file__).parent / "words"
DB_PATH = Path(__file__).parent / "build" / "data.sqlite3"
BROCHURE = re.compile(r"(20\d\d)-geha-dental-plan-brochure\.pdf$")
_LOCK = threading.Lock()


class DataError(RuntimeError):
    """The reviewed data is missing or incomplete, so the chatbot must not answer from it."""


def brochures() -> list[tuple[str, str, Path]]:
    """(plan year, name, extracted file) of every dental brochure the reviewer has extracted."""
    found = []
    for path in sorted(EXTRACTED.glob("*.json")):
        try:
            name = json.loads(path.read_text(encoding="utf-8")).get("filename", "")
        except ValueError as problem:
            raise DataError(f"{path} can't be read: {problem}. Press Extract again in the table reviewer.") from problem
        if m := BROCHURE.search(name):
            found.append((m[1], name.removesuffix(".pdf"), path))
    if not found:
        raise DataError(f"The table reviewer has no extracted dental brochure in {EXTRACTED}. Approve its boxes and press Extract.")
    return sorted(found)


def _signature() -> str:
    """Changes whenever anything the data is made from changes."""
    files = [*EXTRACTED.glob("*.json"), *EXTRACTED.glob("*-geha-dental-plan-brochure/*.json"), *PAGES.glob("*-geha-dental-plan-brochure/manifest.json"),
             *WORDS.glob("*.json"), *Path(__file__).parent.glob("load/*.py"), Path(__file__)]
    made = {"chunks.json"}  # written from the same pages for the reviewer to show
    return json.dumps(sorted((str(f.relative_to(REVIEWER)), f.stat().st_mtime_ns, f.stat().st_size) for f in files if f.name not in made))


def _run(script: str, *args: Path | str) -> None:
    done = subprocess.run([sys.executable, str(REVIEWER / "server" / script), *map(str, args)], capture_output=True, text=True)
    if done.returncode or "No chunk has these headings" in done.stderr:
        raise DataError(f"{script} failed: {done.stderr.strip()[-600:]}")


def _build(signature: str) -> None:
    DB_PATH.parent.mkdir(exist_ok=True)
    handle, name = tempfile.mkstemp(dir=DB_PATH.parent, suffix=".tmp")
    os.close(handle)
    new = Path(name)
    parts: list[tuple[str, str, int]] = []
    try:
        for year, brochure, extracted in brochures():
            counts = {"enrollment rules": rules.load([extracted], new)[f"{brochure}.pdf"]}
            folder = EXTRACTED / brochure
            if (folder / "dental_procedures.json").exists():  # reviewed in full, not only its enrollment pages
                with tempfile.TemporaryDirectory() as tmp:
                    work = Path(tmp)
                    for f in ("dental_procedures.json", "qualifying_life_events.json", "sample_questions.json"):
                        if not (folder / f).exists():
                            raise DataError(f"Missing: {folder / f}")
                        (work / f).write_bytes((folder / f).read_bytes())
                    _run("premiums.py", extracted, work / "premiums")
                    _run("brochure_chunks.py", PAGES / brochure, work / "chunks.md", year)
                    counts |= tables.load(work, new) | text.load(work, new)
            if empty := [k for k, n in counts.items() if not n]:
                raise DataError(f"{brochure}: nothing was read for {', '.join(empty)}")
            parts += [(year, what, n) for what, n in counts.items()]
        conn = sqlite3.connect(new)
        with conn:
            conn.execute("CREATE TABLE made_from (signature TEXT NOT NULL)")
            conn.execute("INSERT INTO made_from VALUES (?)", (signature,))
            conn.execute("CREATE TABLE holds (year TEXT NOT NULL, what TEXT NOT NULL, rows INTEGER NOT NULL)")
            conn.executemany("INSERT INTO holds VALUES (?, ?, ?)", parts)
        ok = conn.execute("PRAGMA integrity_check").fetchone()[0]
        conn.close()
        if ok != "ok":
            raise DataError(f"The new database is damaged: {ok}")
        os.replace(new, DB_PATH)
    except (ValueError, KeyError, IndexError, OSError, sqlite3.Error) as problem:
        raise DataError(f"The reviewed data can't be used: {problem}") from problem
    finally:
        new.unlink(missing_ok=True)


def _open() -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _current(signature: str) -> bool:
    if not DB_PATH.exists():
        return False
    try:
        conn = _open()
        try:
            return conn.execute("SELECT signature FROM made_from").fetchone()[0] == signature
        finally:
            conn.close()
    except (sqlite3.Error, TypeError):
        return False


def connect() -> sqlite3.Connection:
    """A read-only connection to data that matches the reviewer's extracted files as they are now."""
    with _LOCK:
        if not _current(signature := _signature()):
            _build(signature)
    return _open()


def years(table: str) -> list[str]:
    conn = connect()
    try:
        have = conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (table,)).fetchone()
        return [r[0] for r in conn.execute(f"SELECT DISTINCT year FROM {table} ORDER BY year")] if have else []
    finally:
        conn.close()


def not_extracted_yet() -> list[str]:
    """Saved box changes that the last extraction doesn't have, so the chatbot doesn't either."""
    out = []
    key = lambda b: tuple(b.get(k) for k in ("id", "page", "x0", "y0", "x1", "y1", "label", "group_id"))  # noqa: E731
    for year, _, extracted in brochures():
        done = json.loads(extracted.read_text(encoding="utf-8"))
        saved = ANNOTATIONS / f"{done['pdf_id']}.json"
        if not saved.exists():
            continue
        boxes = [b for page in json.loads(saved.read_text(encoding="utf-8"))["pages"].values() for b in page if b.get("source") != "error"]
        then, now = {key(b) for b in done["approved_boxes"]}, {key(b) for b in boxes if b.get("approved")}
        out += sorted({f"{year}, p. {k[1]}: {k[6]}" for k in then ^ now})
        out += [f"{year}, p. {b['page']}: {b['label']} (not approved)" for b in boxes if not b.get("approved")]
    return out


def status() -> dict[str, Any]:
    conn = connect()
    try:
        holds: dict[str, dict[str, int]] = {}
        for r in conn.execute("SELECT * FROM holds"):
            holds.setdefault(r["year"], {})[r["what"]] = r["rows"]
    finally:
        conn.close()
    return {"holds": holds, "not_extracted_yet": not_extracted_yet()}


# ---------------------------------------------------------------- brochure text

_STOP = set("a an and are as at be by can do does for from get have how i in is it me my of on or our share that the their this to what when where whether which who with you your".split())


def search(query: str, year: str, top_k: int = 5) -> list[dict[str, Any]]:
    words = re.findall(r"[A-Za-z0-9]+", query)
    words = ([w for w in words if w.lower() not in _STOP] or words)[:12]
    if not words:
        return []
    conn, found = connect(), {}
    try:
        for joiner in (" AND ", " OR "):  # every word first, then any
            for r in conn.execute(
                "SELECT p.id, p.filename, p.page, snippet(pages_fts, 3, '[', ']', ' ... ', 40) AS snippet FROM pages_fts JOIN pages p ON p.id = pages_fts.rowid "
                "WHERE pages_fts MATCH ? AND p.year = ? ORDER BY bm25(pages_fts) LIMIT ?", (joiner.join(f'"{w}"' for w in words), year, top_k)):
                found.setdefault(r["id"], dict(r))
    finally:
        conn.close()
    return list(found.values())[:top_k]


def read_page(year: str, page: int) -> str:
    conn = connect()
    try:
        rows = conn.execute("SELECT filename, text FROM pages WHERE year = ? AND page = ? ORDER BY id", (year, page)).fetchall()
    finally:
        conn.close()
    return f"[{rows[0]['filename']}, p. {page}]\n" + "\n\n".join(r["text"] for r in rows) if rows else f"The {year} brochure has no text that starts on page {page}. Try the page before."


if __name__ == "__main__":
    print(json.dumps(status(), indent=2))
