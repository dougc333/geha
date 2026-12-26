"""Which document a table came from: program, plan and plan year, so tables from different brochures never mix.

Read from the PDF's cover and file name. Anything they don't state stays None rather than being guessed.
"""

from __future__ import annotations

import re

_MEDICAL_PLANS = [  # first match wins
    ("elevate-plus-and-elevate", "GEHA Elevate Plus and Elevate"),
    ("elevate-plus", "GEHA Elevate Plus"),
    ("elevate", "GEHA Elevate"),
    ("hdhp", "GEHA HDHP"),
    ("high-and-standard", "GEHA High and Standard"),
    ("high-option", "GEHA High"),
    ("standard-option", "GEHA Standard"),
]


def source_of(filename: str, cover: str) -> dict[str, str | int | None]:
    """`cover` is the text of the PDF's first page."""
    name, cover = filename.lower(), " ".join(cover.split())
    program = plan = None
    # The folder isn't used: Connection Dental Plus is filed under fedvip but isn't a FEDVIP plan.
    if "Connection Dental Plus" in cover:
        program, plan = "Voluntary ERISA dental", "GEHA Connection Dental Plus"
    elif "Connection Dental Federal" in cover:
        program, plan = "FEDVIP", "GEHA Connection Dental Federal"
    elif "-pshb-" in name or "(PSHB)" in cover:
        program = "PSHB"
    elif "-fehb-" in name or "(FEHB)" in cover:
        program = "FEHB"
    elif "(FEDVIP)" in cover:
        program, plan = "FEDVIP", "GEHA Connection Dental Federal"
    if program in ("FEHB", "PSHB"):
        plan = next((title for key, title in _MEDICAL_PLANS if key in name), None)
    year = re.match(r"(20\d\d)-", name)
    return {"program": program, "plan": plan, "plan_year": int(year[1]) if year else None}
