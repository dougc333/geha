"""Deterministic (no model) chart/figure region autodetection with reviewable overlays.

Boxes are proposals for a human to review, not ground truth. Output matches the
``regions.json`` shape written by ``pipeline.figure_segmentation`` (normalized 0..1000
canvas, plus ``box_pt`` in PDF points) so approved boxes can feed the same downstream steps.

Signals: embedded images, clustered vector drawings (PyMuPDF ``cluster_drawings``), then text
that belongs to the figure (axis labels, legends, a "Figure N" title above, "Source/Note" below).
Regions that mostly coincide with a detected table and hold no image are tagged ``table_like``.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any

import pymupdf
from PIL import Image, ImageDraw, ImageFont

DETECTOR = "pymupdf_cluster_drawings"
VERSION = "1"
CAPTION_RE = re.compile(r"^\s*(figure|fig\.|chart|graph|exhibit)\s*[\w.-]*\d", re.I)
NOTE_RE = re.compile(r"^\s*(source|sources|note|notes)\b[:.]?", re.I)
COLORS = {"chart": (34, 211, 238), "figure": (34, 211, 238),
          "photo": (217, 70, 239), "table_like": (249, 115, 22),
          "raster_exhibit": (234, 179, 8)}   # image whose content is NOT in the text layer


@dataclass(frozen=True)
class Params:
    gap: float = 10.0            # vector items closer than this (pt) are one visual
    min_area_frac: float = 0.015
    min_side: float = 40.0
    min_image_frac: float = 0.03
    max_image_frac: float = 0.5      # larger images are full-bleed backgrounds
    max_drawing_frac: float = 0.3    # filled panels/backgrounds would merge everything
    max_page_frac: float = 0.85      # larger result = page background, not a figure
    pad: float = 4.0
    caption_gap: float = 28.0
    raster_min_frac: float = 0.15    # image this large with almost no text inside = rasterized exhibit
    raster_max_words: int = 40
    span_slack: float = 0.2          # non-caption titles may overhang the figure by this fraction


def _inflate(r: pymupdf.Rect, d: float) -> pymupdf.Rect:
    return pymupdf.Rect(r.x0 - d, r.y0 - d, r.x1 + d, r.y1 + d)


def _overlap_frac(a: pymupdf.Rect, b: pymupdf.Rect) -> float:
    """Share of ``a`` covered by ``b``."""
    inter = pymupdf.Rect(a) & b
    return 0.0 if inter.is_empty or a.get_area() <= 0 else inter.get_area() / a.get_area()


def _merge(items: list[dict], gap: float) -> list[dict]:
    """Union items (dicts with rect/image/vector) whose gap-inflated rects touch."""
    parent = list(range(len(items)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(items)):
        grown = _inflate(items[i]["rect"], gap)
        for j in range(i + 1, len(items)):
            if grown.intersects(_inflate(items[j]["rect"], 0.5)):
                parent[find(j)] = find(i)
    groups: dict[int, dict] = {}
    for i, item in enumerate(items):
        g = groups.setdefault(find(i), {"rect": pymupdf.Rect(item["rect"]), "image": False, "vector": False})
        g["rect"] |= item["rect"]
        g["image"] |= item["image"]
        g["vector"] |= item["vector"]
    return list(groups.values())


def _text_blocks(page: pymupdf.Page) -> list[tuple[pymupdf.Rect, str]]:
    out = []
    for b in page.get_text("blocks"):
        if b[6] == 0 and b[4].strip():
            out.append((pymupdf.Rect(b[:4]), " ".join(b[4].split())))
    return out


def _grow_with_text(region: dict, blocks, p: Params, others=()) -> None:
    # Text inside another visual (e.g. table cells) is not ours to absorb.
    blocks = [(br, t) for br, t in blocks if not any(_overlap_frac(br, o) >= 0.5 for o in others)]
    rect = region["rect"]
    for _ in range(3):
        probe = _inflate(rect, p.pad)
        grown = pymupdf.Rect(rect)
        for br, _ in blocks:
            if br.get_area() > 0 and _overlap_frac(br, probe) >= 0.5:
                grown |= br
        if grown == rect:
            break
        rect = grown
    region["rect"] = rect
    texts = []
    # Title/caption chain directly above (up to 3 short blocks), source/note directly below.
    for _ in range(3):
        best = None
        for br, text in blocks:
            horiz = min(br.x1, rect.x1) - max(br.x0, rect.x0)
            above = rect.y0 - br.y1
            if (horiz >= 0.4 * min(br.width, rect.width) and -2 <= above <= p.caption_gap
                    and (CAPTION_RE.match(text) or (len(text) <= 160 and br.x0 >= rect.x0 - p.span_slack * rect.width
                                                    and br.x1 <= rect.x1 + p.span_slack * rect.width))
                    and (best is None or above < best[0])):
                best = (above, br, text)
        if best is None:
            break
        rect = rect | best[1]
        texts.append((best[1].y0, best[2]))
    for br, text in blocks:
        horiz = min(br.x1, rect.x1) - max(br.x0, rect.x0)
        below = br.y0 - rect.y1
        if horiz >= 0.4 * min(br.width, rect.width) and -2 <= below <= p.caption_gap and NOTE_RE.match(text):
            rect = rect | br
    region["rect"] = rect
    inside = [(br.y0, t) for br, t in blocks if _overlap_frac(br, _inflate(rect, 1)) >= 0.9]
    region["caption"] = any(CAPTION_RE.match(t) for _, t in texts)
    region["title"] = (sorted(texts or inside)[0][1] if (texts or inside) else "")[:90]


def _merge_overlapping(regions: list[dict]) -> list[dict]:
    regions = list(regions)
    merged = True
    while merged:
        merged = False
        for i in range(len(regions)):
            for j in range(i + 1, len(regions)):
                a, b = regions[i]["rect"], regions[j]["rect"]
                inter = a & b
                if not inter.is_empty and inter.get_area() > 0.5 * min(a.get_area(), b.get_area()):
                    a |= b
                    regions[i]["image"] |= regions[j]["image"]
                    regions[i]["vector"] |= regions[j]["vector"]
                    regions[i]["title"] = regions[i].get("title") or regions[j].get("title", "")
                    del regions[j]
                    merged = True
                    break
            if merged:
                break
    return regions


def _attach_to_captions(regions: list[dict], gap: float) -> list[dict]:
    """Fragments directly below a captioned region (no caption of their own) belong to it."""
    regions = sorted(regions, key=lambda g: (g["rect"].y0, g["rect"].x0))
    changed = True
    while changed:
        changed = False
        for a in regions:
            if not a.get("caption"):
                continue
            for b in regions:
                if b is a or b.get("caption"):
                    continue
                ra, rb = a["rect"], b["rect"]
                horiz = min(ra.x1, rb.x1) - max(ra.x0, rb.x0)
                if 0 <= rb.y0 - ra.y1 <= gap and horiz >= 0.5 * rb.width:
                    a["rect"] = ra | rb
                    a["image"] |= b["image"]
                    a["vector"] |= b["vector"]
                    regions.remove(b)
                    changed = True
                    break
            if changed:
                break
    return regions


def detect_regions(page: pymupdf.Page, params: Params = Params()) -> list[dict[str, Any]]:
    """Return region dicts for one page (see module docstring). Rotated pages are not handled."""
    if page.rotation:
        return []
    W, H = page.rect.width, page.rect.height
    area = W * H
    items: list[dict] = []
    for img in page.get_image_info():
        r = pymupdf.Rect(img["bbox"]) & page.rect
        if not r.is_empty and params.min_image_frac * area <= r.get_area() <= params.max_image_frac * area:
            items.append({"rect": r, "image": True, "vector": False})
    drawings = [d for d in page.get_drawings() if d["rect"].get_area() <= params.max_drawing_frac * area]
    for r in page.cluster_drawings(drawings=drawings, x_tolerance=params.gap, y_tolerance=params.gap):
        r = pymupdf.Rect(r) & page.rect
        if not r.is_empty and r.get_area() <= params.max_page_frac * area:
            items.append({"rect": r, "image": False, "vector": True})
    if not items:
        return []
    blocks = _text_blocks(page)
    regions = [g for g in _merge(items, params.gap) if g["rect"].get_area() <= params.max_page_frac * area]
    bases = [pymupdf.Rect(g["rect"]) for g in regions]
    for region, own in zip(regions, bases):
        _grow_with_text(region, blocks, params, [b for b in bases if b != own])
    regions = _attach_to_captions(_merge_overlapping(regions), params.caption_gap + 4)
    regions = _merge_overlapping(regions)
    tables = []
    try:  # a table needs mostly-filled cells; chart axes/bars give mostly-empty "tables"
        for t in page.find_tables().tables:
            rows = t.extract()
            cells = sum(len(r) for r in rows)
            filled = sum(bool(c and c.strip()) for r in rows for c in r)
            if len(rows) >= 3 and cells and filled / cells >= 0.5:
                tables.append(pymupdf.Rect(t.bbox))
    except Exception:  # noqa: BLE001 - table finder is advisory
        pass
    out = []
    for region in sorted(regions, key=lambda g: (round(g["rect"].y0 / 20), g["rect"].x0)):
        r = region["rect"] & page.rect
        if (r.get_area() < params.min_area_frac * area or r.get_area() > 0.97 * area
                or min(r.width, r.height) < params.min_side):
            continue
        table_like = (not region["image"]) and any(_overlap_frac(r, t) >= 0.6 for t in tables)
        words_inside = sum(1 for w in page.get_text("words") if pymupdf.Rect(w[:4]).intersects(r))
        raster = (region["image"] and r.get_area() >= params.raster_min_frac * area
                  and words_inside <= params.raster_max_words)
        kind = ("table_like" if table_like else "raster_exhibit" if raster
                else "figure" if region["image"] and region["vector"]
                else "photo" if region["image"] else "chart")
        out.append({"kind": kind, "title": region.get("title") or "", "rect": r,
                    "signals": {"image": region["image"], "vector": region["vector"], "words_inside": words_inside}})
    # A region almost wholly inside a larger one is a fragment of it, not a separate figure.
    out = [a for a in out if not any(b is not a and b["rect"].get_area() > a["rect"].get_area()
                                     and _overlap_frac(a["rect"], b["rect"]) >= 0.85 for b in out)]
    result = []
    for n, region in enumerate(out, start=1):
        r = region["rect"]
        result.append({
            "id": f"p{page.number + 1:03d}-r{n:02d}",
            "kind": region["kind"],
            "title": region["title"] or "Untitled",
            "reading_order": n,
            "x1": max(0, math.floor(r.x0 * 1000 / W)), "y1": max(0, math.floor(r.y0 * 1000 / H)),
            "x2": min(1000, math.ceil(r.x1 * 1000 / W)), "y2": min(1000, math.ceil(r.y1 * 1000 / H)),
            "box_pt": [round(v, 1) for v in (r.x0, r.y0, r.x1, r.y1)],
            "signals": region["signals"],
            "source": "autodetect",
        })
    return result


def draw_overlay(page: pymupdf.Page, regions: list[dict], png_path: Path, source_png: Path | None = None,
                 dpi: int = 100) -> tuple[int, int]:
    """Write the clean page PNG (optional) and a copy with labeled boxes. Returns (width, height)."""
    pix = page.get_pixmap(dpi=dpi, alpha=False)
    if source_png:
        pix.save(source_png)
    image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default()
    scale = dpi / 72
    for r in regions:
        box = [v * scale for v in r["box_pt"]]
        color = COLORS[r["kind"]]
        draw.rectangle(box, outline=color, width=max(3, pix.width // 300))
        label = f"{r['reading_order']}: {r['title'][:50]} [{r['kind']}]".encode("ascii", "replace").decode()
        draw.text((box[0] + 5, box[1] + 5), label, fill=(8, 47, 73), font=font,
                  stroke_width=2, stroke_fill=(255, 255, 255))
    image.save(png_path)
    return pix.width, pix.height


def annotate_pdf(src: Path, regions_by_page: dict[int, list[dict]], out: Path) -> None:
    """Copy of the source PDF with the proposed boxes drawn on it (open in any PDF viewer)."""
    doc = pymupdf.open(src)
    try:
        for page_no, regions in regions_by_page.items():
            page = doc[page_no - 1]
            for r in regions:
                c = tuple(v / 255 for v in COLORS[r["kind"]])
                rect = pymupdf.Rect(r["box_pt"])
                page.draw_rect(rect, color=c, width=2)
                page.insert_text((rect.x0 + 3, rect.y0 + 11), f"{r['reading_order']} [{r['kind']}]",
                                 fontsize=9, color=c)
        out.parent.mkdir(parents=True, exist_ok=True)
        doc.save(out, garbage=3, deflate=True)
    finally:
        doc.close()


def params_dict(params: Params = Params()) -> dict[str, Any]:
    return asdict(params)
