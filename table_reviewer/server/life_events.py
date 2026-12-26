"""The brochure's "Qualifying Life Event" tables as rows of one database table."""

from __future__ import annotations

import re
from typing import Any

NAME = "qualifying_life_events"
_FIELDS = {
    "From Not Enrolled to Enrolled": "not_enrolled_to_enrolled",
    "Increase Enrollment Type": "increase_enrollment",
    "Decrease Enrollment Type": "decrease_enrollment",
    "Cancel": "cancel",
    "Change from One Plan to Another": "change_plan",
}
COLUMNS = [
    "document_id", "document", "program", "plan", "plan_year", "source_page", "printed_page", "event",
    *_FIELDS.values(), "condition", "condition_applies_to", "footnote",
]


def _pairs(rows: list[list[dict[str, Any] | None]]) -> dict[str, str]:
    """{"Cancel": "No", ...} from the table's label and value cells."""
    pairs = {}
    for row in rows:
        label, _, value = " ".join(c["text"] for c in row if c).partition(":")
        pairs[label.strip()] = " ".join(value.split())
    return pairs


def is_life_event(table: dict[str, Any]) -> bool:
    return "Qualifying Life Event" in _pairs(table["rows"])


def life_event_row(table: dict[str, Any], source: dict[str, Any], printed_page: int | None, footnote: str) -> dict[str, Any]:
    """One database row. Raises ValueError if a field is missing or isn't a plain Yes or No, with an optional condition."""
    pairs, where = _pairs(table["rows"]), f"{table['label']}, page {table['page']}"
    event = pairs["Qualifying Life Event"]
    row: dict[str, Any] = {**source, "source_page": table["page"], "printed_page": printed_page, "event": event.rstrip("*").strip()}
    if not row["event"]:
        raise ValueError(f"{where}: the event name is empty")
    conditions: dict[str, list[str]] = {}
    for label, column in _FIELDS.items():
        answer = re.fullmatch(r"(Yes|No)(?: \((.+)\))?", pairs.get(label, ""))
        if not answer:
            raise ValueError(f'{where}: "{label}" is {pairs.get(label) or "missing"!r}. Check that the box covers the whole table.')
        row[column] = answer[1]
        if answer[2]:
            conditions.setdefault(answer[2], []).append(column)
    if len(conditions) > 1:
        raise ValueError(f"{where}: more than one condition")
    row["condition"] = next(iter(conditions), None)
    row["condition_applies_to"] = next(iter(conditions.values()), None)
    if event.endswith("*") and not footnote:
        raise ValueError(f"{where}: its footnote (*) was not found on the page")
    row["footnote"] = footnote if event.endswith("*") else None
    return {c: row[c] for c in COLUMNS}
