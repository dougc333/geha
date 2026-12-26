"""Hold every page to its PDF: take wording from the printed words, put back what Docling dropped, and check.

Docling decides structure (what is a heading, list or table, and in which order). It does not get to decide
wording: it joins words across line-end hyphens, runs separate lines together, and sometimes loses lines.
"""

from __future__ import annotations

import re
from collections import Counter
from difflib import SequenceMatcher
from typing import Any

try:
    from .reading_order import _entries, _prov, _rect
    from .text_lines import BULLETS, join, reading_key, runs_of, segments_of, text_of
except ImportError:  # started from inside server/
    from reading_order import _entries, _prov, _rect
    from text_lines import BULLETS, join, reading_key, runs_of, segments_of, text_of

BREAK = "  \n"  # Markdown's line break inside a paragraph

_WORDS = r"[^\W_]+"
_LETTERS = re.compile(r"[^\W_]")
_TOKEN = re.compile(r"\$?\d[\d,.]*\d%?|\$?\d%?|[^\W\d_]+")
_SAME = str.maketrans({"\u2019": "'", "\u2018": "'", "\u201c": '"', "\u201d": '"', "\u2013": "-", "\u2014": "-"})


def _letters(text: str) -> str:
    return "".join(_LETTERS.findall(text))


def tokens(text: str) -> Counter:
    return Counter(_TOKEN.findall(text.translate(_SAME)))


def _inside(word: Any, rect: tuple[float, float, float, float]) -> bool:
    x, y = (word[0] + word[2]) / 2, (word[1] + word[3]) / 2
    return rect[0] - 1 <= x <= rect[2] + 1 and rect[1] - 1 <= y <= rect[3] + 1


def _printed(segments: list[dict], rect: tuple[float, float, float, float], line_breaks: bool) -> str:
    """The PDF's text in an area, wrapped lines rejoined and, if asked, separate lines kept apart."""
    out, last_mid = "", None
    for s in segments:
        words = [w for w in s["words"] if _inside(w, rect)]
        if not words:
            continue
        text = " ".join(w[4] for w in words)
        mid = (s["top"] + s["bottom"]) / 2
        same_row = last_mid is not None and abs(mid - last_mid) < 0.4 * (s["bottom"] - s["top"])
        if line_breaks and out and s["hard"] and not same_row:
            out += BREAK + text
        else:
            out = f"{out} {text}" if same_row else join(out, text)
        last_mid = mid
    return out


def page_segments(words: list[Any]) -> list[dict]:
    segments = segments_of(words)
    runs_of(segments)
    return segments


def words_in(segments: list[dict], rect: Any) -> list[Any]:
    return [w for s in segments for w in s["words"] if _inside(w, rect)]


def list_mark(segments: list[dict], rect: Any) -> tuple[float, str] | None:
    """(left edge, mark) if the text in this area is printed as a list item."""
    first = next((s for s in segments if any(_inside(w, rect) for w in s["words"])), None)
    return (first["mark_left"], first["mark"]) if first and first.get("mark") else None


def _same_passage(a: str, b: str) -> bool:
    """True if two readings are the same passage, allowing for a few letters Docling lost or misplaced."""
    a, b = _letters(a), _letters(b)
    if a == b:
        return True
    return min(len(a), len(b)) >= 40 and SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.985


def use_printed_text(dl_doc: Any, segments: list[dict], height: float) -> None:
    """Replace each item's wording with the PDF's, wherever the two are plainly the same passage."""

    def printed(text: str, rect: Any, line_breaks: bool) -> str | None:
        found = _printed(segments, rect, line_breaks)
        # A list item's own marker ("1." or a bullet) is printed but not part of Docling's text.
        rest = re.sub(r"^\S+\s+", "", found)
        if rest and _letters(rest) == _letters(text):
            return rest
        return found if found and _same_passage(found, text) else None

    words = {w[4].strip() for s in segments for w in s["words"]}
    strays = [
        i for i in dl_doc.texts
        if i.content_layer.value == "body" and 0 < len(i.text.strip()) <= 2 and i.text.strip() not in words
    ]
    if strays:  # single letters torn out of a word, which the restored wording already has
        dl_doc.delete_items(node_items=strays)

    for item in dl_doc.texts:
        rect = _rect(dl_doc, item, 1, height) if item.prov else None
        if not rect:
            continue
        better = printed(item.text, rect, item.label.value in ("text", "paragraph", "code", "list_item"))
        if better and item.label.value == "list_item":  # show the mark the PDF prints, or none
            before = _printed(segments, rect, True)[: -len(better)].strip() if better else ""
            item.marker = before if len(before) <= 6 else ""
            if better[0] in BULLETS:
                item.marker = better[0]
        if better:
            marked = list_mark(segments, rect)
            item.text = re.sub(rf"^[{BULLETS}{'-' if marked else ''}]\s*", "", better)
    use_printed_cells(dl_doc, segments, height)


def use_printed_cells(dl_doc: Any, segments: list[dict], height: float) -> None:
    """The same for table cells, with each separate printed line kept on its own line."""
    for table in dl_doc.tables:
        found, right = [], {}
        for cell in table.data.table_cells:
            if not cell.bbox:
                continue
            b = cell.bbox.to_top_left_origin(height)
            words = [w for s in segments for w in s["words"] if _inside(w, (b.l, b.t, b.r, b.b))]
            if words:
                found.append((cell, words))
                column = (cell.start_col_offset_idx, cell.end_col_offset_idx)
                right[column] = max(right.get(column, 0), max(w[2] for w in words))
        for cell, words in found:
            text = text_of(words, right[cell.start_col_offset_idx, cell.end_col_offset_idx])
            if _letters(text) == _letters(cell.text) or _same_passage(text, cell.text):
                cell.text = text


def drop_repeats(dl_doc: Any, segments: list[dict], output: str) -> None:
    """Remove a text whose every word the page then shows more often than the PDF does."""
    spare = tokens(output) - tokens(" ".join(s["text"] for s in segments))
    repeats = []
    for item in dl_doc.texts:
        words = tokens(item.text)
        if words and item.content_layer.value == "body" and not words - spare and not item.children:
            spare -= words
            repeats.append(item)
    if repeats:
        dl_doc.delete_items(node_items=repeats)


def restore_missing(dl_doc: Any, segments: list[dict], height: float, output: str, table_areas: list[Any]) -> int:
    """Insert printed lines that `output`, the page's text so far, doesn't contain. Returns how many."""
    from docling_core.types.doc.labels import DocItemLabel

    have = _letters(output)
    lacking = tokens(" ".join(s["text"] for s in segments)) - tokens(output)
    added = 0
    groups: list[list[dict]] = []
    for s in segments:
        need = tokens(s["text"])
        absent = sum((need & lacking).values())
        # Finding the line's text elsewhere on the page doesn't excuse it if all its words are short in number.
        if not need or absent < 0.3 * sum(need.values()) or (absent < sum(need.values()) and _letters(s["text"]) in have):
            continue
        lacking -= need
        if groups and not s["hard"] and abs(groups[-1][-1]["left"] - s["left"]) <= 2:
            groups[-1].append(s)
        else:
            groups.append([s])
    for group in groups:
        text = ""
        for s in group:
            text = join(text, s["text"])
        rect = (group[0]["left"], group[0]["top"], max(s["right"] for s in group), group[-1]["bottom"])
        # A line printed within a table's area goes after the table, not into the middle of it.
        top = next((a[3] for a in table_areas if a[1] <= rect[1] < a[3] and a[0] < rect[2] and rect[0] < a[2]), rect[1])
        below = [item for _, item, r in _entries(dl_doc, 1, height) if r[1] >= top - 1]
        prov = _prov(1, rect, text, height)
        if below:
            dl_doc.insert_text(below[0], DocItemLabel.TEXT, text, prov=prov, after=False)
        else:
            dl_doc.add_text(DocItemLabel.TEXT, text, prov=prov)
        added += 1
    return added


def in_printed_order(segments: list[dict], tables: list[dict], width: float, height: float) -> Any:
    """The page rebuilt from its printed lines alone, for when Docling's structure can't be made to fit.

    `tables` have an "area" in points and "rows" of plain text; lines inside them are left to the table.
    """
    from docling_core.types.doc.base import Size
    from docling_core.types.doc.document import DoclingDocument, TableCell, TableData
    from docling_core.types.doc.labels import DocItemLabel

    dl_doc = DoclingDocument(name="page")
    dl_doc.add_page(page_no=1, size=Size(width=width, height=height))
    blocks: list[tuple[float, float, Any]] = [(t["area"][1], t["area"][0], t) for t in tables]
    for s in segments:
        x, y = (s["left"] + s["right"]) / 2, (s["top"] + s["bottom"]) / 2
        if any(t["area"][0] <= x <= t["area"][2] and t["area"][1] <= y <= t["area"][3] for t in tables):
            continue
        above = next((b for b in reversed(blocks) if isinstance(b[2], list) and abs(b[1] - s["left"]) <= 2), None)
        if above and not s["hard"]:
            above[2].append(s)
        else:
            blocks.append((s["top"], s["left"], [s]))
    outside = [s for _, _, b in blocks if isinstance(b, list) for s in b]
    column = reading_key(outside, width)
    order = []  # column, then printed row, then left to right
    for top, left, block in sorted(blocks, key=lambda b: b[0]):
        right = block["area"][2] if isinstance(block, dict) else max(s["right"] for s in block)
        low = block["area"][1] + 8 if isinstance(block, dict) else block[0]["bottom"]
        where = column(left, top, right)
        same = next((o for o in reversed(order) if o[0] == where), None)
        row = same[1] if same and (top + low) / 2 < same[4] else top
        order.append((where, row, left, block, low))
    bullets = None
    for *_, block, _ in sorted(order, key=lambda o: o[:3]):
        listed = isinstance(block, list) and block[0].get("mark") and len(block[0]["words"]) > 1
        bullets = (bullets or dl_doc.add_list_group()) if listed else None
        if isinstance(block, dict):
            rows = block["rows"]
            cells = [
                TableCell(
                    text=" ".join(value.split()),
                    start_row_offset_idx=i, end_row_offset_idx=i + 1,
                    start_col_offset_idx=j, end_col_offset_idx=j + 1,
                )
                for i, row in enumerate(rows)
                for j, value in enumerate(row)
            ]
            data = TableData(num_rows=len(rows), num_cols=max(map(len, rows)), table_cells=cells)
            dl_doc.add_table(data=data, prov=_prov(1, tuple(block["area"]), "", height))
            continue
        text = ""
        for s in block:
            text = join(text, s["text"])
        rect = (min(s["left"] for s in block), block[0]["top"], max(s["right"] for s in block), block[-1]["bottom"])
        prov = _prov(1, rect, text, height)
        if listed:
            dl_doc.add_list_item(text[1:].strip(), marker=text[0], parent=bullets, prov=prov)
        elif rect[1] > 0.92 * height:
            dl_doc.add_text(DocItemLabel.PAGE_FOOTER, text, prov=prov)
        elif all(s["bold"] for s in block):
            dl_doc.add_heading(text, prov=prov)
        else:
            dl_doc.add_text(DocItemLabel.TEXT, text, prov=prov)
    return dl_doc


def errors_on(lines: list[str], segments: list[dict], table_areas: list[Any], width: float) -> dict[str, list[str]]:
    """What a reader comparing the page with the PDF would notice. Every list is empty when nothing is wrong.

    `lines` is the generated page as separate lines of text, one per paragraph, list item, cell or line break.
    """
    output = "\n".join(lines)
    pdf, page = tokens(" ".join(s["text"] for s in segments)), tokens(output)
    spaced = [f" {' '.join(re.findall(_WORDS, line))} " for line in lines]

    def in_table(s: dict) -> bool:
        x, y = (s["left"] + s["right"]) / 2, (s["top"] + s["bottom"]) / 2
        return any(b[0] <= x <= b[2] and b[1] <= y <= b[3] for b in table_areas)

    run_together, misplaced = [], []
    # A bullet starts a line in the PDF, so one in the middle of a line means two lines were joined.
    if not any(re.search(rf"\S\s+[{BULLETS}]\s", s["text"]) for s in segments):
        run_together += [line[:80] for line in lines if re.search(rf"\S\s+[{BULLETS}]\s", line)]
    runs = runs_of(segments)
    for run in runs:
        for above, below in zip(run, run[1:]):
            worded = re.search(_WORDS, above["text"]) and re.search(_WORDS, below["text"])
            if below["hard"] and worded and not in_table(above) and not in_table(below):
                seam = " ".join([*re.findall(_WORDS, above["text"])[-3:], *re.findall(_WORDS, below["text"])[:3]])
                ends, starts = (" ".join(re.findall(_WORDS, x["text"])) for x in (above, below))
                kept_apart = any(
                    a.endswith(f" {ends[-40:].split(' ', 1)[-1]} ") and b.startswith(f" {starts[:40].rsplit(' ', 1)[0]}")
                    for a, b in zip(spaced, spaced[1:])
                )
                if not kept_apart and any(f" {seam} " in line for line in spaced):
                    run_together.append(f"{above['text'][-40:]} | {below['text'][:40]}")
    # A bold label level with a paragraph to its right belongs directly before that paragraph.
    free = [s for s in segments if not in_table(s)]
    column = reading_key(free, width)
    where = lambda s: column(s["left"], s["top"], s["right"])  # noqa: E731
    for run in runs:
        for k, s in enumerate(run):
            if not s["bold"] or not s["hard"] or in_table(s):
                continue
            beside = [o for o in segments if o["left"] > s["right"] + 3 and abs(o["top"] - s["top"]) <= 3 and not in_table(o) and where(o) == where(s)]
            if len(beside) != 1 or beside[0]["bold"]:
                continue
            label = s["text"]
            for wrapped in run[k + 1 :]:
                if wrapped["hard"]:
                    break
                label = join(label, wrapped["text"])
            words = lambda text: " ".join(re.findall(_WORDS, text))  # noqa: E731
            labels = [i for i, line in enumerate(spaced) if line.strip() == words(label)]
            bodies = [i for i, line in enumerate(spaced) if line.startswith(f" {words(beside[0]['text'])} ")]
            if labels and bodies and not any(b == a + 1 for a in labels for b in bodies):
                misplaced.append(label[:60])
    # Two columns of text must be read one after the other, not line by line across the page.
    page_text = " ".join(" ".join(line.split()) for line in spaced)
    placed = []
    for s in free:
        words = " ".join(re.findall(_WORDS, s["text"]))
        if len(words) > 20 and page_text.count(words) == 1:
            placed.append((page_text.index(words), where(s), s["text"][:60]))
    placed.sort(key=lambda p: p[0])
    misplaced += [b[2] for a, b in zip(placed, placed[1:]) if b[1] < a[1]]
    return {
        "not_in_pdf": sorted((page - pdf).elements()),
        "missing": sorted((pdf - page).elements()),
        "run_together": run_together,
        "misplaced": misplaced,
    }
