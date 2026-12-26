"""Turn the reviewed rate charts (PDF pages 55 and 56) into two database tables.

python premiums.py EXTRACTED_JSON OUT_FOLDER
premium_rating_areas: one row per state and ZIP prefix. premium_rates: one row per price.
"""

from __future__ import annotations

import html
import json
import re
import sys
from pathlib import Path
from typing import Any

TIERS = ("Self Only", "Self Plus One", "Self and Family")


def _grid(table: dict[str, Any]) -> list[list[str]]:
    return [[" ".join(c["text"].split()) if c else "" for c in row] for row in table["rows"]]


def prefixes(text: str) -> list[str]:
    """"010-011, 055" as 010, 011, 055."""
    out = []
    for part in re.split(r",\s*", text):
        first, _, last = part.partition("-")
        out += [f"{n:03d}" for n in range(int(first), int(last or first) + 1)]
    return out


def rating_areas(rows: list[list[str]], base: dict[str, Any], page: int) -> list[dict[str, Any]]:
    out = []
    for row in rows:
        for i in range(0, len(row) - 2, 3):
            state, area, region = row[i : i + 3]
            if not region.isdigit():
                continue
            state = "INTL" if state.lower().startswith(("interna", "intl")) else state
            listed = prefixes(area) if re.match(r"\d", area) else [None]
            out += [{**base, "state": state, "zip3": z, "printed_as": area, "rating_area": int(region), "source_page": page} for z in listed]
    return out


def rates(rows: list[list[str]], option: str, base: dict[str, Any], page: int) -> list[dict[str, Any]]:
    out = []
    assert rows[1][1:] == [*TIERS, *TIERS] and f"{option} - Bi-Weekly" in rows[0] and f"{option} - Monthly" in rows[0], rows[:2]
    for row in rows[2:]:
        for i, amount in enumerate(row[1:]):
            out.append({**base, "option": option, "rating_area": int(row[0]), "enrollment_type": TIERS[i % 3],
                        "pay_frequency": ("bi-weekly", "monthly")[i // 3], "premium": float(amount.strip("$").replace(",", "")), "source_page": page})
    return out


def page_html(name: str, rows: list[dict[str, Any]]) -> str:
    columns = [c for c in rows[0] if c not in ("document", "plan")]
    body = "\n".join("<tr>" + "".join(f"<td>{html.escape('' if r[c] is None else f'${r[c]:.2f}' if c == 'premium' else str(r[c]))}</td>" for c in columns) + "</tr>" for r in rows)
    return (f'<!doctype html>\n<html lang="en"><head><meta charset="utf-8"><title>{name}</title><style>body {{ font: 15px/1.5 system-ui, sans-serif; color: #1e293b; '
            f"background: #fff; padding: 24px; }} table {{ border-collapse: collapse; }} th, td {{ border: 1px solid #cbd5e1; padding: 5px 9px; text-align: left; }} th {{ background: #e2e8f0; }}"
            f"</style></head><body><h1>{name}</h1><p>{rows[0]['document']}, {len(rows)} rows</p><table><tr>{''.join(f'<th>{c}</th>' for c in columns)}</tr>\n{body}\n</table></body></html>\n")


if __name__ == "__main__":
    data, target = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")), Path(sys.argv[2])
    source = data["source"]
    base = {"document": source["document"], "plan": source["plan"], "plan_year": source["plan_year"]}
    tables = {"premium_rating_areas": [], "premium_rates": []}
    for t in data["tables"]:
        rows = _grid(t)
        if "Rating Region" in [c for r in rows[:2] for c in r]:
            tables["premium_rating_areas"] += rating_areas(rows, base, t["page"])
        elif rows and rows[0][0] == "Rating Area":
            tables["premium_rates"] += rates(rows, rows[0][1].split(" - ")[0], base, t["page"])
    assert len(tables["premium_rates"]) == 60 and len({r["rating_area"] for r in tables["premium_rates"]}) == 5
    target.mkdir(parents=True, exist_ok=True)
    for name, rows in tables.items():
        (target / f"{name}.json").write_text(json.dumps(rows, indent=2, ensure_ascii=False), encoding="utf-8")
        (target / f"{name}.html").write_text(page_html(name, rows), encoding="utf-8")
        print(name, len(rows))
