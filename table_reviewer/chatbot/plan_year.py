"""Which plan years a member has asked about. Brochure answers are only given for a year the member stated."""

from __future__ import annotations

import re
from datetime import date

_RELATIVE = (
    (r"\b(this|current)\s+(plan\s+|calendar\s+)?year\b", 0),
    (r"\b(next|upcoming|coming)\s+(plan\s+|calendar\s+)?year\b", 1),
    (r"\b(last|previous|past)\s+(plan\s+|calendar\s+)?year\b", -1),
)


_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
_DATE = re.compile(rf"\b{_MONTH}\s+(?:\d{{1,2}}(?:st|nd|rd|th)?,?\s+)?20\d\d\b|\b\d{{1,2}}/\d{{1,2}}/20\d\d\b|\b20\d\d-\d\d-\d\d\b", re.I)


def years_in(message: str, today: date | None = None) -> list[str]:
    """Years a message states: "2025", "'25", "25" on its own or in a list of years. "Next year" counts only when `today` is given.
    The year in a date, such as "hired December 1, 2026", is not a plan year."""
    message = _DATE.sub(" ", message)
    found = re.findall(r"(?<![\d$.])(?<!\d,)(?<!\b\d{3}-)(20[2-4]\d)(?!,?\d)", message)
    found += [f"20{y}" for y in re.findall(r"(?<!\w)['\u2019](2\d)\b(?!\s*(?:year|yr))", message)]
    if re.fullmatch(r"\s*2\d(\s*(,|and|or|&|vs\.?|\s)\s*2\d)*\s*[.!?]?\s*", message):  # a bare reply such as "25" or "25, 26"
        found += [f"20{y}" for y in re.findall(r"2\d", message)]
    if today:
        found += [str(today.year + step) for pattern, step in _RELATIVE if re.search(pattern, message, re.I)]
    return list(dict.fromkeys(found))


def choose_year(asked: str, stated: list[str], available: list[str], kind: str = "", newest_if_unstated: bool = False) -> tuple[str, str]:
    """(year to search, message). With a message there is no year, and the model must act on the message."""
    asked = asked.strip()
    options = ", ".join(available) or "none"
    kind = f"{kind} " if kind else ""
    if not available:
        return "", f"NO DATA: there are no {kind}brochures in the system for any year. Tell the member that. Do not answer from another kind of plan."
    if not stated and newest_if_unstated:
        return max(available), ""
    if not stated:
        return "", f"PLAN YEAR NEEDED: the member has not said which plan year. Do not guess or answer from any brochure. Ask which year they mean ({options})."
    if not asked and len(stated) > 1:
        return "", f"PLAN YEAR NEEDED: the member mentioned {', '.join(stated)}. Search again once for each year, passing `year`."
    year = asked or stated[0]
    if year not in stated:
        return "", f"WRONG PLAN YEAR: the member asked about {', '.join(stated)}, not {year}. Search again with a year they asked about, or ask them."
    if year not in available:
        return "", (
            f"NO DATA FOR {year}: there is no {year} {kind}brochure in the system. Tell the member that. {kind.capitalize()}years available: {options}. "
            "Do not answer from another year or another kind of plan."
        )
    return year, ""
