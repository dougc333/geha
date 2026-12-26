"""Clean up two things Docling gets wrong in benefit brochures: side headings and tables of contents.

Side headings
-------------
Benefit brochures put bold labels in a narrow left column, level with the text they belong to:

    Federal Employees     If you are a Federal or U.S. Postal Service employee...
    Temporary / Seasonal  Certain temporary, intermittent, and seasonal...

Docling treats that as two columns, so the labels come out stacked together, or glued into the
paragraph beside them. Pages that don't clearly have this layout are left exactly as they are.

Tables of contents
------------------
Docling's box often stops just short of the page numbers, so they come out as loose lines after the
heading, and some rows get merged. The rows are rebuilt from the PDF's own text lines.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

# Bump when the rules change; cached extracts are then rebuilt from Docling's saved raw output.
ORDER_VERSION = 13

ROW_TOLERANCE = 6.0  # points a label may sit above or below the first line of its text
Rect = tuple[float, float, float, float]  # left, top, right, bottom from the page's top-left


def _rect(dl_doc: Any, item: Any, page_no: int, height: float) -> Rect | None:
    """The item's area on this page; for a group, the area of everything in it."""
    rects = [
        (b.l, b.t, b.r, b.b)
        for p in getattr(item, "prov", None) or []
        if p.page_no == page_no
        for b in [p.bbox.to_top_left_origin(height)]
    ]
    if not getattr(item, "prov", None):
        rects += [r for c in item.children if (r := _rect(dl_doc, c.resolve(dl_doc), page_no, height))]
    if not rects:
        return None
    return min(r[0] for r in rects), min(r[1] for r in rects), max(r[2] for r in rects), max(r[3] for r in rects)


def _entries(dl_doc: Any, page_no: int, height: float) -> list[tuple[int, Any, Rect]]:
    """Top-level items on the page as (position in the document body, item, area)."""
    out = []
    for i, ref in enumerate(dl_doc.body.children):
        item = ref.resolve(dl_doc)
        rect = _rect(dl_doc, item, page_no, height)
        if rect and item.content_layer.value == "body":
            out.append((i, item, rect))
    return out


def _leaves(dl_doc: Any, page_no: int, height: float) -> list[tuple[Any, Rect]]:
    """Every piece of body text on the page, including the ones inside lists."""
    kinds = ("text", "paragraph", "section_header", "list_item")
    return [
        (item, rect)
        for item, _ in dl_doc.iterate_items()
        if item.label.value in kinds
        and item.content_layer.value == "body"
        and (rect := _rect(dl_doc, item, page_no, height))
    ]


def _is_label(rect: Rect, text: str, column: float) -> bool:
    return rect[2] < column - 3 and rect[0] < column - 30 and len(text) <= 160


def _bold_share(page: Any, rect: Rect) -> float:
    """Share of the letters in an area that are set in bold."""
    import ctypes

    import pypdfium2.raw as raw

    height = page.get_height()
    textpage = page.get_textpage()
    bold = total = 0
    buffer = ctypes.create_string_buffer(256)
    for i in range(textpage.count_chars()):
        left, bottom, right, top = textpage.get_charbox(i)
        x, y = (left + right) / 2, height - (top + bottom) / 2
        if right > left and rect[0] - 1 <= x <= rect[2] + 1 and rect[1] - 1 <= y <= rect[3] + 1:
            raw.FPDFText_GetFontInfo(textpage, i, buffer, 256, ctypes.c_int())
            total += 1
            bold += b"bold" in buffer.value.lower() or raw.FPDFText_GetFontWeight(textpage, i) >= 600
    textpage.close()
    return bold / total if total else 0.0


def _text_column(leaves: list[tuple[Any, Rect]], width: float) -> float | None:
    """Left edge of the main text if it is indented to leave room for side headings, else None."""
    lefts = Counter(
        round(r[0]) for it, r in leaves if it.label.value != "list_item" and 0.18 * width < r[0] < 0.42 * width
    )
    if not lefts:
        return None
    column, _ = lefts.most_common(1)[0]
    body = [r for _, r in leaves if r[0] >= column - 2]
    if max(r[2] - r[0] for r in body) < 0.45 * width:  # narrow text means ordinary columns or a form
        return None
    labels = [r for it, r in leaves if _is_label(r, it.text, column) and any(c.isalnum() for c in it.text)]
    aligned = [l for l in labels if any(abs(l[1] - b[1]) <= ROW_TOLERANCE for b in body)]
    # Most labels must sit level with a paragraph, or this is some other kind of page.
    return float(column) if len(aligned) * 2 >= len(labels) else None


def _prov(page_no: int, rect: Rect, text: str, height: float) -> Any:
    from docling_core.types.doc.base import BoundingBox, CoordOrigin
    from docling_core.types.doc.document import ProvenanceItem

    box = BoundingBox(l=rect[0], t=rect[1], r=rect[2], b=rect[3], coord_origin=CoordOrigin.TOPLEFT)
    return ProvenanceItem(page_no=page_no, bbox=box.to_bottom_left_origin(height), charspan=(0, len(text)))


def _promote_label(dl_doc: Any, leaves: list, column: float, page_no: int, height: float) -> bool:
    """Turn one side heading that Docling tagged as a bullet or plain text into a heading of its own."""
    tops = [r[1] for _, r in leaves if r[0] >= column - 2]
    for item, rect in leaves:
        if not _is_label(rect, item.text, column):
            continue
        text = item.text.strip(" \u00b7\u2022")
        if not text:  # a bullet mark on its own
            dl_doc.delete_items(node_items=[item])
            return True
        top_level = item.parent.cref == "#/body"
        if item.label.value == "section_header" and top_level:
            item.text = text
            continue
        if not any(abs(rect[1] - t) <= ROW_TOLERANCE for t in tops):
            continue
        anchor = item
        while anchor.parent.cref != "#/body":
            anchor = anchor.parent.resolve(dl_doc)
            if anchor.label.value in ("picture", "table"):
                break
        else:
            dl_doc.insert_heading(anchor, text, prov=_prov(page_no, rect, text, height), after=False)
            dl_doc.delete_items(node_items=[item])
            return True
    return False


def _split_merged(dl_doc: Any, leaves: list, column: float, page_no: int, page: Any) -> bool:
    """Separate one item where Docling glued a bold side heading to the paragraph beside it."""
    from docling_core.types.doc.labels import DocItemLabel

    height = page.get_height()
    for item, (left, top, right, bottom) in leaves:
        if item.parent.cref != "#/body" or left >= column - 30 or right <= column + 20:
            continue
        if any(p.page_no != page_no for p in item.prov):
            continue
        textpage = page.get_textpage()

        def text_in(x0: float, x1: float) -> str:
            raw = textpage.get_text_bounded(left=x0, right=x1, bottom=height - bottom - 1, top=height - top + 1)
            return " ".join(raw.split())

        label, body = text_in(left - 2, column - 3), text_in(column - 3, right + 2)
        textpage.close()
        # Both halves must account for all of Docling's text, so nothing is lost or repeated.
        letters = lambda s: sorted(c for c in s if c.isalnum())  # noqa: E731
        if not label or not body or len(label) > 160 or letters(label + body) != letters(item.text):
            continue
        # Ordinary full-width text also crosses the gutter; only a bold label beside regular text is a side heading.
        label_rect, body_rect = (left, top, column - 3, bottom), (column, top, right, bottom)
        if _bold_share(page, label_rect) < 0.8 or _bold_share(page, body_rect) > 0.5:
            continue
        words = lambda s: sorted(re.findall(r"\w+", s))  # noqa: E731
        if words(f"{label} {body}") != words(item.text):  # the gutter would cut a word in two
            continue
        # Prefer Docling's own cleaned-up wording for the paragraph.
        if item.text.startswith(label):
            body = item.text[len(label) :].strip()
        elif item.text.endswith(label):
            body = item.text[: -len(label)].strip()
        label = label.strip(" \u00b7\u2022")
        dl_doc.insert_heading(item, label, prov=_prov(page_no, label_rect, label, height), after=False)
        dl_doc.insert_text(item, DocItemLabel.TEXT, body, prov=_prov(page_no, body_rect, body, height), after=True)
        dl_doc.delete_items(node_items=[item])
        return True
    return False


def fix_side_headings(dl_doc: Any, page_no: int, page: Any) -> bool:
    """Put each side heading directly before its text. `page` is the pypdfium2 page. Returns True if changed."""
    width, height = page.get_size()
    column = _text_column(_leaves(dl_doc, page_no, height), width)
    if column is None:
        return False
    # Text side by side in the main area means a layout this rule doesn't understand.
    main = [r for it, r in _leaves(dl_doc, page_no, height) if not _is_label(r, it.text, column)]
    for i, a in enumerate(main):
        for b in main[i + 1 :]:
            overlap = min(a[3], b[3]) - max(a[1], b[1])
            if overlap > 0.5 * min(a[3] - a[1], b[3] - b[1]) and (a[2] <= b[0] or b[2] <= a[0]):
                return False

    # Each step changes one item and renumbers the document, so look again after every change.
    changed = False
    while _promote_label(dl_doc, _leaves(dl_doc, page_no, height), column, page_no, height) or _split_merged(
        dl_doc, _leaves(dl_doc, page_no, height), column, page_no, page
    ):
        changed = True

    def is_side_heading(entry: tuple[int, Any, Rect]) -> bool:
        return entry[1].label.value == "section_header" and _is_label(entry[2], entry[1].text, column)

    entries = _entries(dl_doc, page_no, height)
    if not any(map(is_side_heading, entries)):
        return changed  # nothing to pair up, so keep Docling's order
    ordered = sorted(entries, key=lambda e: e[2][1] - (ROW_TOLERANCE if is_side_heading(e) else 0))
    if ordered != entries:
        slots = [i for i, _, _ in entries]
        refs = [dl_doc.body.children[i] for i, _, _ in ordered]
        for slot, ref in zip(slots, refs):
            dl_doc.body.children[slot] = ref
        changed = True
    return changed


# "Title ........ 12", or "Title 12 ........" when the PDF stores the number before the dots.
_DOTS_THEN_PAGE = re.compile(r"^(.*?)\s*\.{4,}\s*(\d{1,3})$")
_PAGE_THEN_DOTS = re.compile(r"^(.*\S)\s+(\d{1,3})\s*\.{4,}$")


def _contents_rows(lines: list[str]) -> list[tuple[str, str]] | None:
    """(title, page number) per entry, or None unless this is plainly a table of contents."""
    rows: list[tuple[str, str]] = []
    pending = ""  # first line of a title that wraps
    for line in lines:
        m = _DOTS_THEN_PAGE.match(line) or _PAGE_THEN_DOTS.match(line)
        if m:
            title = f"{pending} {m[1]}".strip()
            if not title or "...." in title:
                return None
            rows.append((title, m[2]))
            pending = ""
        elif pending or not re.search(r"[^\W\d]", line):
            return None
        elif line.endswith("."):  # a sentence, not the start of a title
            rows.append((line, ""))
        else:
            pending = line
    pages = [int(n) for _, n in rows if n]
    return rows if not pending and len(pages) >= 5 and pages == sorted(pages) else None


def fix_contents(dl_doc: Any, page_no: int, page: Any) -> bool:
    """Rebuild a table of contents as title and page-number columns. Returns True if changed."""
    from docling_core.types.doc.document import TableCell, TableData

    width, height = page.get_size()
    changed = False
    for table in dl_doc.tables:
        if table.label.value != "document_index" or len(table.prov) != 1 or table.prov[0].page_no != page_no:
            continue
        box = table.prov[0].bbox.to_top_left_origin(height)
        if box.r - box.l < 0.6 * width:  # narrow columns are an alphabetical index
            continue
        top, bottom = box.t - 3, box.b + 4
        textpage = page.get_textpage()
        text = textpage.get_text_bounded(left=box.l - 5, right=width, top=height - top, bottom=height - bottom)
        textpage.close()
        # Headings just above the table can fall inside the area; they already exist as their own text.
        own = {" ".join(i.text.split()) for i in dl_doc.texts if i.prov and i.prov[0].page_no == page_no}
        lines = [" ".join(l.split()) for l in text.splitlines() if l.strip()]
        rows = _contents_rows([l for l in lines if l not in own])
        if rows is None:
            continue

        # Remove the loose page numbers now that they are back in their rows.
        available = Counter(n for _, n in rows if n)
        loose = []
        for item in dl_doc.texts:
            rect = _rect(dl_doc, item, page_no, height) if item.prov else None
            if rect and rect[1] >= top and rect[3] <= bottom and item.text.strip().isdigit():
                loose.append(item)
        if Counter(i.text.strip() for i in loose) - available:
            continue
        table.data = TableData(
            num_rows=len(rows),
            num_cols=2,
            table_cells=[
                TableCell(
                    text=value,
                    start_row_offset_idx=i, end_row_offset_idx=i + 1,
                    start_col_offset_idx=j, end_col_offset_idx=j + 1,
                )
                for i, row in enumerate(rows)
                for j, value in enumerate(row)
            ],
        )
        if loose:
            dl_doc.delete_items(node_items=loose)
        changed = True
        break  # deleting items renumbers the document; a page has one table of contents
    return changed


def split_around(dl_doc: Any, page_no: int, page: Any, boxes: list[Rect]) -> None:
    """Cut text items where a table area starts or ends, so replacing the table never drops or repeats text.

    Docling can merge a whole page of short lines into one paragraph that several tables sit inside.
    """
    from docling_core.types.doc.labels import DocItemLabel

    width, height = page.get_size()
    areas = [(b[0] * width, b[1] * height, b[2] * width, b[3] * height) for b in boxes]
    kinds = ("text", "paragraph", "section_header", "code")
    entries = [(i, rect) for _, i, rect in _entries(dl_doc, page_no, height) if i.label.value in kinds]
    done = []
    for item, (left, top, right, bottom) in entries:
        cuts = sorted(
            (max(top, a[1]), min(bottom, a[3])) for a in areas
            if a[0] < right and left < a[2] and min(bottom, a[3]) - max(top, a[1]) > 3
        )
        if not cuts or (cuts[0][0] <= top + 3 and cuts[0][1] >= bottom - 3):
            continue  # untouched, or wholly inside one table
        edges = [top, *(edge for cut in cuts for edge in cut), bottom]
        textpage = page.get_textpage()
        for y0, y1 in zip(edges[::2], edges[1::2]):
            if y1 - y0 < 5:
                continue
            raw = textpage.get_text_bounded(left=left - 1, right=right + 1, bottom=height - y1, top=height - y0)
            text = " ".join(raw.split())
            if text:
                dl_doc.insert_text(
                    item, DocItemLabel.TEXT, text, prov=_prov(page_no, (left, y0, right, y1), text, height), after=False
                )
        textpage.close()
        done.append(item)
    if done:
        dl_doc.delete_items(node_items=done)


def use_box_table(dl_doc: Any, page_no: int, page: Any, box: Rect, rows: list[list[str]]) -> None:
    """Put a table read from a reviewer's box in place of whatever Docling made of that area.

    `box` is 0-1 from the page's top-left. Docling can read a ruled table as a picture, code or loose text.
    """
    from docling_core.types.doc.document import TableCell, TableData

    width, height = page.get_size()
    area = (box[0] * width, box[1] * height, box[2] * width, box[3] * height)

    def inside(rect: Rect) -> bool:
        x, y = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
        return area[0] <= x <= area[2] and area[1] <= y <= area[3]

    columns = max(len(row) for row in rows)
    data = TableData(
        num_rows=len(rows),
        num_cols=columns,
        table_cells=[
            TableCell(
                text=" ".join(value.split()),
                start_row_offset_idx=i, end_row_offset_idx=i + 1,
                start_col_offset_idx=j, end_col_offset_idx=j + 1,
            )
            for i, row in enumerate(rows)
            for j, value in enumerate(row)
        ],
    )
    prov = _prov(page_no, area, "", height)
    entries = _entries(dl_doc, page_no, height)
    replaced = [item for _, item, rect in entries if inside(rect)]
    below = [item for _, item, rect in entries if rect[1] >= area[1]]
    # Items inside a list or group that also has text outside the box.
    nested = [
        item for item, rect in _leaves(dl_doc, page_no, height)
        if inside(rect) and item.parent.cref != "#/body" and not inside(_top_rect(dl_doc, item, page_no, height))
    ]
    if replaced or below:
        dl_doc.insert_table((replaced or below)[0], data, prov=prov, after=False)
    else:
        dl_doc.add_table(data=data, prov=prov)
    if replaced or nested:
        dl_doc.delete_items(node_items=[*replaced, *nested])


def _top_rect(dl_doc: Any, item: Any, page_no: int, height: float) -> Rect:
    while item.parent.cref != "#/body":
        item = item.parent.resolve(dl_doc)
    return _rect(dl_doc, item, page_no, height)
