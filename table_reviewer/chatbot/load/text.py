"""A brochure's text for searching: every section of chunks.md, and its procedure lists in readable form."""

from __future__ import annotations

import json
import re
import sqlite3
from itertools import groupby
from pathlib import Path

WORDS = Path(__file__).parents[1] / "words" / "everyday_words.json"  # {"C: Implant services": "dental implant"}, for matching searches
_CHUNK = re.compile(r"\s*## (?P<title>.+?)\n\n(?P<about>(?:- .*\n|  - .*\n)+)(?:\n(?P<body>[\s\S]*))?$")


def _sections(md: str) -> list[tuple[int, str]]:
    rows = []
    parts = md.split("\n---\n")[1:]
    for part in parts:
        if not (m := _CHUNK.match(part)):
            raise ValueError(f"chunks.md: a section can't be read: {part.strip()[:80]!r}")
        about = dict(re.findall(r"^- (\w+): (.+)$", m["about"], re.M))
        year = about["plan"].rsplit(", ", 1)[1]
        questions = re.findall(r"^  - (.+)$", m["about"], re.M)
        pages = [int(p) for p in about["pages"].split(", ")]
        page = pages[-1] if about["section"] == "Rating Information" else pages[0]  # the page with the chart itself
        asked = f"Questions answered here: {' '.join(questions)}\n" if questions else ""
        rows.append((page, f"{m['title']}\nGEHA Connection Dental Federal, {year}. {about['section']}\n{asked}\n{(m['body'] or '').strip()}"))
    if (said := re.search(r"(\d+) chunks, one per heading", md)) is None or int(said[1]) != len(rows):
        raise ValueError(f"chunks.md says it has {said and said[1]} sections, but {len(rows)} were read")
    return rows


def _procedures(procedures: list[dict]) -> list[tuple[int, str]]:
    words, rows = json.loads(WORDS.read_text(encoding="utf-8")), []
    first = {}
    for r in procedures:
        first.setdefault(r["shared_rule"], r["source_page"])
    for (page, letter, name, category), group in groupby(procedures, key=lambda r: (r["source_page"], r["class"], r["class_name"], r["category"])):
        group, year = list(group), procedures[0]["plan_year"]
        if not (everyday := words.get(f"{letter}: {category}")):
            raise ValueError(f"{WORDS.name} has no everyday words for \"{letter}: {category}\"")
        lines = [f"Class {letter} {name}: {category}, procedure codes ({year})", f"GEHA Connection Dental Federal, {year}. Section 5 Dental Services and Supplies", f"Everyday words: {everyday}"]
        if any(r["alternate_benefit"] for r in group):
            lines.append("(* a lower cost alternative benefit may apply)")
        lines += [f"{'*' if r['alternate_benefit'] else ''}{r['code']} {r['description']}" + (f". Limit: {r['limits']}" if r["limits"] else "") for r in group]
        # A page's own rules are in its "rules and limits" section. One printed on an earlier page is repeated here.
        lines += [f"Rule for these codes: {rule}" for rule in dict.fromkeys(r["shared_rule"] for r in group) if rule and first[rule] < page]
        rows.append((int(page), "\n".join(lines)))
    return rows



def load(folder: Path, db_path: Path) -> dict[str, int]:
    procedures = json.loads((folder / "dental_procedures.json").read_text(encoding="utf-8"))
    document, year = procedures[0]["document"], str(procedures[0]["plan_year"])
    sections, lists = _sections((folder / "chunks.md").read_text(encoding="utf-8")), _procedures(procedures)
    rows = sorted([*sections, *lists], key=lambda r: r[0])  # stable: a page's sections come before its procedure lists
    conn = sqlite3.connect(str(db_path))
    try:
        with conn:
            conn.execute("CREATE TABLE IF NOT EXISTS pages (id INTEGER PRIMARY KEY, filename TEXT NOT NULL, year TEXT NOT NULL, page INTEGER NOT NULL, text TEXT NOT NULL)")
            conn.execute("CREATE INDEX IF NOT EXISTS by_page ON pages(year, page)")
            conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS pages_fts USING fts5(id UNINDEXED, filename, year, text, content='pages', content_rowid='id', tokenize='porter unicode61')")
            conn.executemany("INSERT INTO pages (filename, year, page, text) VALUES (?, ?, ?, ?)", [(document, year, page, body) for page, body in rows])
            conn.execute("INSERT INTO pages_fts(pages_fts) VALUES('rebuild')")
    finally:
        conn.close()
    return {"sections of text": len(sections), "procedure lists": len(lists)}
