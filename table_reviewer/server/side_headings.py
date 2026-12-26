"""Pages laid out as a bold heading on the left with its text on the right: one box per heading, named after it."""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

try:
    from .text_lines import join
except ImportError:  # started from inside server/
    from text_lines import join


def snake(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def _labels(segments: list[dict], bottom: float) -> list[dict]:
    """Bold headings with text starting level with them on the right, wrapped lines rejoined."""
    out: list[dict] = []
    for s in segments:
        if not s["bold"] or s["top"] > bottom or not re.search(r"[A-Za-z]", s["text"]):
            continue
        last = out[-1] if out else None
        if last and abs(last["left"] - s["left"]) <= 2 and -2 <= s["top"] - last["bottom"] <= 5 and not _beside(s, segments, last["column"]):
            last.update(text=join(last["text"], s["text"]), bottom=s["bottom"])
        elif text := _beside(s, segments):
            out.append({"text": s["text"], "left": s["left"], "top": min(s["top"], text["top"]), "bottom": s["bottom"], "column": text["left"]})
    return out


def _beside(s: dict, segments: list[dict], column: float | None = None) -> dict | None:
    """The first line of plain text printed level with a heading, to its right. A paragraph gap must come before it
    if a column is given, so a wrapped heading isn't split at every line of its text."""
    level = [
        o for o in segments
        if o["left"] > s["right"] + 3 and abs((o["top"] + o["bottom"]) - (s["top"] + s["bottom"])) <= 8 and not (o["bold"] and o["text"] == s["text"])
        and (column is None or abs(o["left"] - column) <= 3)
    ]
    if not level:
        return None
    found = min(level, key=lambda o: o["left"])
    if column is not None:
        over = [o for o in segments if abs(o["left"] - found["left"]) <= 3 and o["top"] < found["top"] - 2]
        if over and found["top"] - max(o["bottom"] for o in over) < 5:
            return None
    return found


def side_heading_boxes(pages: list[tuple[int, list[dict], tuple[float, float], list[list[float]]]]) -> list[dict[str, Any]]:
    """Boxes for [(page number, segments, (width, height), areas of drawn tables)], in page order."""
    read = []
    for n, segments, (width, height), drawn in pages:
        free = [s for s in segments if not any(a[0] <= s["left"] <= a[2] and a[1] <= (s["top"] + s["bottom"]) / 2 <= a[3] for a in drawn)]
        read.append((n, free, width, height, _labels(free, 0.93 * height)))
    layout = Counter((round(h["left"]), round(h["column"])) for *_, found in read for h in found).most_common(1)
    if not layout or layout[0][1] < 3:
        return []
    left, column = layout[0][0]

    boxes: list[dict[str, Any]] = []
    section, previous = "", None
    for n, free, width, height, found in read:
        found = [h for h in found if abs(h["left"] - left) <= 3 and abs(h["column"] - column) <= 3]
        titles = [s["text"] for s in free if s["bold"] and re.match(r"Section \d", s["text"])]
        section = titles[0] if titles else section
        body = [s for s in free if s["left"] >= column - 3 and s["bottom"] < 0.94 * height]
        if not found:
            alone = body and not any(s["left"] < column - 3 and s["top"] < 0.93 * height for s in free)
            if previous and alone:  # the last heading's text fills the whole page
                previous = previous.removesuffix("_continued") + "_continued"
                boxes.append({
                    "page": n, "x0": round((left - 6) / width, 4), "x1": round(min(width - 20, max(s["right"] for s in body) + 6) / width, 4),
                    "y0": round((min(s["top"] for s in body) - 2) / height, 4), "y1": round((max(s["bottom"] for s in body) + 2) / height, 4),
                    "label": previous,
                })
            else:
                previous = None
            continue
        right = min(width - 20, max(s["right"] for s in body) + 6)
        # Anything across the full width, such as a section title, ends the block above it.
        across = [s["top"] for s in free if s["left"] < column - 3 and s["right"] > column + 3 and s["top"] < 0.93 * height]
        starts = [h["top"] for h in found]
        spans = [(snake(h["text"]) + ("_definition" if "Definition" in section else ""), h["top"], h["bottom"]) for h in found]
        lead = [s for s in body if s["top"] < starts[0] - 3 and not any(s["top"] - 1 <= y for y in across)]
        if previous and lead:  # text carried over from the page before
            spans.insert(0, (previous.removesuffix("_continued") + "_continued", min(s["top"] for s in lead), 0.0))
            starts.insert(0, spans[0][1])
        for i, (name, top, bottom) in enumerate(spans):
            stop = min([*starts[i + 1 : i + 2], *(y for y in across if y > top + 3), 0.94 * height])
            end = max([bottom, *(s["bottom"] for s in body if top - 3 <= (s["top"] + s["bottom"]) / 2 < stop)])
            boxes.append({
                "page": n, "x0": round((left - 6) / width, 4), "x1": round(right / width, 4),
                "y0": round((top - 2) / height, 4), "y1": round((end + 2) / height, 4), "label": name,
            })
        previous = spans[-1][0]
    names = Counter(b["label"] for b in boxes)
    for b in boxes:
        if names[b["label"]] > 1:
            b["label"] += f"_page_{b['page']}"
    return boxes
