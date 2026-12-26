"""Build the `enrollment` table from the brochure's Sections 1 and 2: one row per list item or paragraph.

python enrollment.py PAGES_FOLDER OUT_FOLDER YEAR
Every rule is the brochure's own wording. A list item keeps the sentence that introduces it, so it can be read alone.
The life event chart is left out; it is the qualifying_life_events table.
"""

from __future__ import annotations

import html
import json
import re
import sys
from pathlib import Path
from typing import Any

from brochure_chunks import read_chunks

COLUMNS = ["plan", "plan_year", "topic", "applies_to", "item", "rule", "introduced_by", "page"]
# Headings that are parts of one topic: heading -> (topic, who it applies to)
TOPICS = {
    "Federal Employees": ("Who is eligible", "Federal and Postal employees"),
    "Temporary / Seasonal Employees": ("Who is eligible", "Temporary and seasonal employees"),
    "Federal Annuitants": ("Who is eligible", "Federal annuitants"),
    "Survivor Annuitants": ("Who is eligible", "Survivor annuitants"),
    "Compensationers": ("Who is eligible", "Compensationers"),
    "TRICARE-eligible individual": ("Who is eligible", "TRICARE-eligible individuals"),
    "Family Members": ("Who is eligible", "Family members"),
    "Not Eligible": ("Who is not eligible", None),
    "When Coverage Stops": ("When coverage stops", "Enrollee"),
}


def rows(folder: Path, year: int) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for c in read_chunks(folder):
        if not c["section"].startswith(("Section 1 ", "Section 2 ")) or not c["lines"]:
            continue
        heading = c["title"].rstrip(":")
        topic, who = TOPICS.get(heading, (heading, None))
        lead = c["title"] if c["title"].endswith(":") else ""
        for page, line in c["lines"]:
            if line.startswith(("|", "*Position", "The following chart")):
                continue
            if line.startswith("Coverage for a family member ends when"):
                who = "Family member"
            listed = line.startswith("- ")
            if not listed:
                lead = line if line.endswith(":") else ""
                if lead:
                    continue
            text = re.sub(r";( or| and)?$", "", line.removeprefix("- ")) if listed else line
            number = sum(r["topic"] == topic and r["applies_to"] == who for r in out) + 1
            out.append({"plan": "GEHA Connection Dental Federal", "plan_year": year, "topic": topic, "applies_to": who, "item": number,
                        "rule": text, "introduced_by": lead if listed else None, "page": page})
    return out


def page_html(found: list[dict[str, Any]], year: int) -> str:
    e = lambda v: html.escape("" if v is None else str(v))  # noqa: E731
    shown = ["topic", "applies_to", "item", "introduced_by", "rule", "page"]
    body = "\n".join("<tr>" + "".join(f"<td>{e(r[c])}</td>" for c in shown) + "</tr>" for r in found)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>enrollment, {year}</title><style>
body {{ font: 15px/1.5 -apple-system, "Segoe UI", Roboto, sans-serif; color: #1e293b; background: #fff; max-width: 1200px; margin: 0 auto; padding: 24px; }}
h1 {{ font-size: 22px; margin: 0 0 4px; }} p {{ color: #64748b; font-size: 13px; margin: 0 0 14px; }} .wide {{ overflow-x: auto; }}
table {{ border-collapse: collapse; width: 100%; font-size: 14px; }} th, td {{ border: 1px solid #cbd5e1; padding: 6px 9px; text-align: left; vertical-align: top; }} th {{ background: #e2e8f0; }}
</style></head><body><h1>enrollment</h1>
<p>{year} GEHA dental plan brochure, Sections 1 and 2. {len(found)} rows. Page numbers are PDF pages. Draft for review.</p>
<div class="wide"><table><tr>{"".join(f"<th>{c}</th>" for c in shown)}</tr>
{body}
</table></div></body></html>
"""


if __name__ == "__main__":
    folder, target, year = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
    found = rows(folder, year)
    target.mkdir(parents=True, exist_ok=True)
    (target / "enrollment.json").write_text(json.dumps(found, indent=2, ensure_ascii=False), encoding="utf-8")
    (target / "enrollment.html").write_text(page_html(found, year), encoding="utf-8")
    print(f"{len(found)} rows written to {target}")
