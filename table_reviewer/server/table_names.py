"""A name for each table that says what it holds, read from the table's own title or the heading above it."""

from __future__ import annotations

import re
from typing import Any, Callable

try:
    from .text_lines import BULLETS, join
except ImportError:  # started from inside server/
    from text_lines import BULLETS, join

_PLACEHOLDER = re.compile(r"\s*((Manual )?Table \d*)?\s*", re.I)
_COLUMN_TITLES = re.compile(r"(Benefits? Description|You Pay|Note\b|State|Zip|(Description|Page)$)", re.I)


def is_placeholder(label: str | None) -> bool:
    """True for "Manual Table 3", "Table 1" or nothing: names that could belong to any document."""
    return bool(_PLACEHOLDER.fullmatch(label or ""))


def _short(text: str, limit: int = 90) -> str:
    text = " ".join(text.split()).strip(" *:-\u2013\u2022")
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0].rstrip(" ,;:-") + "\u2026"


def _own_title(table: dict[str, Any]) -> str:
    rows = [[c for c in row if c] for row in table["rows"]]
    rows = [row for row in rows if any(c["text"].strip() for c in row)]
    if not rows:
        return ""
    first = rows[0]
    if len(first) == 2 and first[0]["text"].strip().endswith(":") and first[1]["text"].strip():
        return f"{first[0]['text'].strip()} {first[1]['text'].strip()}"  # "Qualifying Life Event: Marriage"
    for row in rows[:4]:  # the first shaded band that isn't only column titles
        text = row[0]["text"].strip()
        if row[0].get("header") and text and len(text) <= 120 and not _COLUMN_TITLES.match(text):
            return text
    return ""


_VAGUE_START = re.compile(r"(not covered|important things|step\b)", re.I)


def _is_vague(text: str) -> bool:
    return bool(_VAGUE_START.match(text)) or len(re.findall(r"[A-Za-z]", text)) < 4


def _headings(segments: list[dict], others: list[list[dict]]) -> list[dict]:
    """Bold headings on a page, wrapped lines rejoined, without the ones printed on every page."""
    places = [{(s["text"], round(s["top"] / 6)) for s in page} for page in others]
    running = set.intersection(*places) if len(places) > 1 else set()
    is_bold = lambda s: s["bold"] or (s.get("mark") and all(len(w) > 7 and w[7] for w in s["words"][1:]))  # noqa: E731
    bold = [s for s in segments if is_bold(s) and (s["text"], round(s["top"] / 6)) not in running]
    out: list[dict] = []
    for s in bold:
        above = next((h for h in reversed(out) if 0 <= s["top"] - h["last"]["bottom"] + 4 < 8
                      and (abs(h["last"]["left"] - s["left"]) <= 3 or abs(h["last"]["left"] + h["last"]["right"] - s["left"] - s["right"]) <= 8)), None)
        if above and not s.get("mark"):
            above.update(text=join(above["text"], s["text"]), last=s, right=max(above["right"], s["right"]))
        else:
            out.append({"text": re.sub(rf"^[{BULLETS}]\s*", "", s["text"]), "top": s["top"], "left": s["left"], "right": s["right"], "last": s})
    return [h for h in out if re.search(r"[A-Za-z]{3}", h["text"]) and not _COLUMN_TITLES.match(h["text"])]


def suggest(table: dict[str, Any], pages: Callable[[int], list[dict]], size: tuple[float, float]) -> str:
    """`pages` gives a page's printed segments, or an empty list past either end."""
    n, (width, height) = table["page"], size
    title = _own_title(table)
    found = _headings(pages(n), [pages(n - 1), pages(n + 1)])
    top, left = table["y0"] * height, table["x0"] * width
    right, bottom = table["x1"] * width, table["y1"] * height
    # A heading in the table's first lines names it, unless it's just the first of several row headings.
    held = [h for h in found if left - 6 <= (h["left"] + h["right"]) / 2 <= right and top - 4 <= h["top"] <= bottom]
    beside = [
        h for h in held
        if table["method"] != "contents" and h["top"] <= top + 30 and sum(abs(o["left"] - h["left"]) <= 3 for o in held) == 1
        and not _is_vague(h["text"])
    ]
    first = next((c["text"].strip() for row in table["rows"] for c in row if c and c["text"].strip()), "")
    title = title or (first if _VAGUE_START.match(first) and len(first) <= 60 else "")
    above = sorted((h for h in found if h["last"]["bottom"] <= top + 4), key=lambda h: h["top"])
    clear = [h["text"] for h in above if not _is_vague(h["text"])]
    if title and not _is_vague(title):
        return _short(title)
    context = (beside or [{"text": ""}])[0]["text"] or (clear[-1] if clear else "")
    if not context:  # carried over from an earlier page: use that page's section title
        for back in range(n - 1, max(0, n - 12), -1):
            earlier = [h["text"] for h in _headings(pages(back), []) if re.match(r"(Section \d|Table of Contents|Index\b)", h["text"])]
            if earlier:
                context = earlier[-1] + " (cont.)"
                break
    if title and context and re.search(r"[A-Za-z]{4}", title) and title.lower() != "step":
        return _short(f"{context}: {title}")
    return _short(context or title) or f"Unnamed table, page {n}"


def make_unique(names: list[tuple[str, int]], taken: set[str]) -> list[str]:
    """Names with their page added where two tables would otherwise share one."""
    seen = [n.lower() for n, _ in names]
    used, out = {t.lower() for t in taken}, []
    for name, page in names:
        base = f"{name}, page {page}" if seen.count(name.lower()) > 1 or name.lower() in used else name
        unique, n = base, 2
        while unique.lower() in used:
            unique, n = f"{base} ({n})", n + 1
        used.add(unique.lower())
        out.append(unique)
    return out
