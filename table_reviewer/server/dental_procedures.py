"""The dental brochure's covered procedures (CDT codes) as rows of one database table.

Read from the ruled rows of the whole "Section 5" chapter, so a code keeps its class and category even when a
reviewer's box starts below the heading. Limits are printed in italics, which is what separates them from the
procedure's own description.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

NAME = "dental_procedures"
COLUMNS = [
    "document_id", "document", "program", "plan", "plan_year", "source_page", "printed_page", "class", "class_name",
    "category", "code", "entry", "description", "limits", "alternate_benefit", "shared_rule", "shared_rule_basis",
]
_CLASS = re.compile(r"Class ([A-D]) (\w+)")
_CODE = re.compile(r"(\*?)\s*(D\d{4})\s+")
_LIMIT_WORDS = re.compile(r"\b(limited (to|once|twice)|coverage determined|not covered)\b", re.I)


def _runs(cell: dict[str, Any]) -> list[tuple[str, bool]]:
    """(text, italic) parts of a cell, its separate lines joined with spaces."""
    parts: list[tuple[str, bool]] = []
    for i, (_, mark, runs) in enumerate(cell["entries"]):
        lead = (" " if i else "") + (f"{mark} " if mark else "")
        parts += [(lead, runs[0][2])] if lead else []
        parts += [(text, italic) for text, _, italic in runs]
    return parts


def _split(cell: dict[str, Any]) -> tuple[str, str]:
    """(description, limits): the limits start at the first italic words."""
    parts = _runs(cell)
    at = next((i for i, (text, italic) in enumerate(parts) if italic and re.search(r"[A-Za-z]{2}", text)), len(parts))
    clean = lambda ps: " ".join("".join(t for t, _ in ps).split())  # noqa: E731
    return re.sub(r"[\s\u2013-]+$", "", clean(parts[:at])), re.sub(r"^[\s\u2013-]+", "", clean(parts[at:]))


def read_procedures(pages: Iterable[tuple[int, list[dict[str, Any]]]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(procedures, shared rules) from [(page number, drawn tables)], each with its page and vertical position."""
    found: list[dict[str, Any]] = []
    rules: list[dict[str, Any]] = []
    group: list[str] = ["", "", ""]  # class, class name, category
    rule: dict[str, Any] | None = None
    heading_page, heading_top, skipping, after_rule = 0, 0.0, False, False
    for page, tables in pages:
        for table in tables:
            for row in table["table"]["rows"]:
                cells = [c for c in row if c and c["text"].strip()]
                if len(cells) != 1:
                    continue
                cell, text = cells[0], " ".join(cells[0]["text"].split())
                top, bottom = cell["band"]
                if named := (_CLASS.search(text) if cell["header"] else None):
                    group, rule, skipping = [named[1], named[2], ""], None, False
                    continue
                if text.startswith(("Current Dental Terminology", "Important things", "You Pay")):
                    continue
                if cell["header"] and not text.startswith(("Not covered", "Services Not Covered")):
                    category = re.sub(r"\s*\(cont\.?\)$", "", text)
                    if category != group[2]:
                        rule = None
                    group, heading_page, heading_top, skipping, after_rule = [*group[:2], category], page, top, False, False
                    continue
                if text.startswith(("Not covered", "Services Not Covered")):
                    rule, skipping = None, True
                    continue
                if not group[0] or skipping:
                    continue
                where = {"page": page, "top": top, "heading_page": heading_page, "bottom": bottom, "heading_top": heading_top}
                code = _CODE.match(text)
                if not code:  # a rule printed above the procedures it covers; several in a row belong together
                    if after_rule and rule:
                        rule["text"] += "\n" + text
                        rule["bottom"] = bottom
                    else:
                        rule = {**where, "group": tuple(group), "text": text}
                        rules.append(rule)
                    after_rule = True
                    continue
                after_rule = False
                description, limits = _split(cell)
                found.append({
                    **where, "group": tuple(group), "code": code[2], "alternate_benefit": bool(code[1]),
                    "description": _CODE.sub("", description, count=1).strip(), "limits": limits or None,
                    "above": rule, "text": text,
                })
    for r in rules:  # a rule that lists codes covers exactly those, within its own category
        listed = set(re.findall(r"D\d{4}", r["text"]))
        r["notes"] = bool(re.match(r"Class [A-D] .{0,60}Notes:", r["text"]))  # one block for the whole category
        r["codes"] = set() if r["notes"] else {p["code"] for p in found if p["group"] == r["group"] and p["code"] in listed}
    used = {p["group"] for p in found}
    return found, [r for r in rules if r["group"] in used]


def procedure_rows(
    found: list[dict[str, Any]], rules: list[dict[str, Any]], source: dict[str, Any], printed: dict[int, int | None],
) -> list[dict[str, Any]]:
    """Database rows for the given (approved) procedures and shared rules."""
    rows, seen = [], {}
    for p in found:
        named = [r for r in rules if p["code"] in r["codes"] and r["group"] == p["group"]]
        notes = [r for r in rules if r["notes"] and r["group"] == p["group"]]
        above = [r for r in rules if r is p["above"] and not r["codes"] and not r["notes"]]
        shared = named or notes or above
        # Only the first kind is certain: the PDF doesn't say where the reach of a printed-above rule ends.
        basis = "names this code" if named else "notes for the whole category" if notes else "printed above, may not apply"
        seen[p["code"]] = seen.get(p["code"], 0) + 1
        rows.append({
            **source, "source_page": p["page"], "printed_page": printed.get(p["page"]),
            "class": p["group"][0], "class_name": p["group"][1], "category": p["group"][2],
            "code": p["code"], "entry": seen[p["code"]], "description": p["description"], "limits": p["limits"],
            "alternate_benefit": p["alternate_benefit"],
            "shared_rule": "\n".join(r["text"] for r in shared) or None,
            "shared_rule_basis": basis if shared else None,
        })
    return [{c: r[c] for c in COLUMNS} for r in rows]


def doubtful(p: dict[str, Any]) -> bool:
    """True if the description may still hold a limit, or the split lost or added text."""
    letters = lambda s: re.sub(r"\W", "", s or "")  # noqa: E731
    return bool(
        not p["description"] or not p["group"][2] or _LIMIT_WORDS.search(p["description"])
        or letters(p["code"] + p["description"] + (p["limits"] or "")) != letters(p["text"])
    )
