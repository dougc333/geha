"""PyMuPDF table and figure region detector."""
from __future__ import annotations

import re
from pathlib import Path

import pymupdf


def availability() -> tuple[bool, str]:
    return True, "Local PyMuPDF detector is available"


def rect(value):
    return pymupdf.Rect(value)


def coordinates(value):
    return [round(float(number), 2) for number in value]


def overlap(first, second):
    return (first & second).get_area() / max(1, min(first.get_area(), second.get_area()))


def tables_on(page, clip=None):
    results = []
    for strategy in ("lines", "text"):
        for table in page.find_tables(clip=clip, strategy=strategy).tables:
            rows = [[(cell or "").strip() for cell in row] for row in table.extract()]
            if len(rows) < 2 or table.col_count < 2:
                continue
            populated = sum(bool(cell) for row in rows for cell in row)
            if populated / (table.col_count * table.row_count) < (0.64 if strategy == "text" else 0.24):
                continue
            if strategy == "text":
                numeric = sum(bool(re.fullmatch(r"[\s$€%,.()+−-]*\d[\d\s$€%,.()+−-]*", cell))
                              for row in rows for cell in row)
                short = sum(0 < len(cell) <= 20 for row in rows for cell in row)
                if table.row_count < 3 or (not numeric and (table.col_count < 3 or short / populated < 0.5)):
                    continue
            box = rect(table.bbox)
            if box.width < 65 or box.height < 20 or any(overlap(box, previous[0]) > .62 for previous in results):
                continue
            results.append((box, rows, strategy, table.cells))
        if results:
            break
    return results


def figure_boxes(page, table_rects):
    page_area = page.rect.get_area()
    images = [(rect(item["bbox"]) & page.rect, "image") for item in page.get_image_info()]
    drawings = []
    paths = page.get_drawings()
    for bounds in page.cluster_drawings(x_tolerance=10, y_tolerance=10):
        if bounds.width < 65 or bounds.height < 35:
            continue
        has_caption = bool(re.search(r"\b(?:figure|chart|graph|exhibit)\s*\d", page.get_text(clip=bounds), re.I))
        count = sum(1 for path in paths if bounds.contains(path["rect"]))
        words = page.get_text("words", clip=bounds)
        if has_caption or (count >= 4 and len(words) >= 3):
            drawings.append((bounds, "vector cluster"))
    boxes = []
    for bounds, evidence in sorted([*images, *drawings], key=lambda item: -item[0].get_area()):
        area = bounds.get_area() / page_area
        if not .027 <= area <= .86 or bounds.width < 65 or bounds.height < 42:
            continue
        if any(overlap(bounds, other) > .66 for other in [*table_rects, *(item[0] for item in boxes)]):
            continue
        boxes.append((bounds, evidence))
    return boxes


def detect(document: Path, output: Path) -> tuple[list[dict], dict]:
    pages = []
    with pymupdf.open(document) as pdf:
        for number, page in enumerate(pdf, 1):
            found = tables_on(page)
            tables = [(bounds, method) for bounds, _, method, _ in found]
            figures = figure_boxes(page, [bounds for bounds, _ in tables])
            boxes = []
            for kind, group in (("table", tables), ("figure", figures)):
                for index, (bounds, evidence) in enumerate(group, 1):
                    boxes.append({"id": f"p{number:04}-{kind}-{index:03}", "kind": kind,
                                  "bbox": coordinates(bounds), "evidence": evidence})
            pages.append({"page": number, "width": float(page.rect.width),
                          "height": float(page.rect.height), "boxes": boxes})
    return pages, {"message": "Detected directly from PDF text, rules, drawings and images"}

