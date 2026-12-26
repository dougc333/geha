"""A brochure's reviewed tables.

Reads dental_procedures.json and qualifying_life_events.json as the reviewer app extracted them, and the premium tables made
from its rate charts. Nothing is loaded if a file is missing, empty, or from another brochure.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

TABLES = {
    "dental_procedures": ["source_page", "class", "class_name", "category", "code", "entry", "description", "limits",
                          "alternate_benefit", "shared_rule", "shared_rule_basis"],
    "qualifying_life_events": ["source_page", "event", "not_enrolled_to_enrolled", "increase_enrollment", "decrease_enrollment",
                               "cancel", "change_plan", "condition", "condition_applies_to", "footnote"],
    "premium_rating_areas": ["source_page", "state", "zip3", "printed_as", "rating_area"],
    "premium_rates": ["source_page", "option", "rating_area", "enrollment_type", "pay_frequency", "premium"],
}
FOLDERS = {"premium_rating_areas": "premiums", "premium_rates": "premiums"}


def load(folder: Path, db_path: Path) -> dict[str, int]:
    data = {name: json.loads((folder / FOLDERS.get(name, "") / f"{name}.json").read_text(encoding="utf-8")) for name in TABLES}
    sources = {(r["document"], str(r["plan_year"]), r["plan"]) for rows in data.values() for r in rows}
    if not all(data.values()) or len(sources) != 1:
        raise ValueError(f"Expected rows from one brochure in every table, found {sources or 'none'}")
    document, year, plan = sources.pop()
    conn = sqlite3.connect(str(db_path))
    try:
        with conn:
            for name, columns in TABLES.items():
                conn.execute(f"CREATE TABLE IF NOT EXISTS {name} (filename TEXT NOT NULL, year TEXT NOT NULL, plan TEXT NOT NULL, {', '.join(columns)})")
                conn.execute(f"DELETE FROM {name} WHERE filename = ?", (document,))
                values = [
                    [document, year, plan, *(json.dumps(r[c]) if isinstance(r[c], list) else r[c] for c in columns)] for r in data[name]
                ]
                conn.executemany(f"INSERT INTO {name} VALUES ({', '.join('?' * (len(columns) + 3))})", values)
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS one_procedure ON dental_procedures(filename, code, entry)")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS one_event ON qualifying_life_events(filename, event)")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS one_area ON premium_rating_areas(filename, state, IFNULL(zip3, ''))")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS one_rate ON premium_rates(filename, option, rating_area, enrollment_type, pay_frequency)")
    finally:
        conn.close()
    return {name: len(rows) for name, rows in data.items()}

