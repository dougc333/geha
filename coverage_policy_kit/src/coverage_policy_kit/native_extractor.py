"""Self-contained $0 PyMuPDF table and full-page block extractor for coverage-policy PDFs.

Zero outside imports — consolidates and refactors the deterministic table cleanup,
heading detection, page-break continuation merging, and full-page block assembly
without global mutable state.
"""

from __future__ import annotations

import re
import statistics
from collections import Counter
from pathlib import Path
from typing import Any

import pymupdf

from .preflight import norm_bbox_from_rect

EXCLUDE_HEADERS = {("date", "updates"): "revision_history"}
HEADING_SCALE = 1.3
FOOTER_ZONE = 60
# A table continues on the next page if it ended within this many points of the page bottom (was 140;
# page 24 of infertility-services ends 145 pt above the bottom and its table continues on page 25).
CONTINUATION_ZONE = 160
BULLETS = ("\u2022", "\u25e6", "\u25aa", "\u2023", "-")
MARKER_FONTS = ("symbol", "courier", "wingding")
NUMBER_MARKER = re.compile(r"^(\d+|[a-zA-Z])[.)]$")
LABEL = re.compile(r"^[A-Z][\w()/ ,-]{1,40}:(\s|$)")
REPAIRS = [
    (re.compile(r"oi n(s?)\b"), r"ion\1", "ligature oi n -> ion"),
]


def clean_text(cell: Any) -> str:
    return re.sub(r"\s+", " ", str(cell or "").replace("\u00a0", " ")).strip()


def normalize_quotes(text: str) -> str:
    text = text.replace("\u2013", "-").replace("\u2014", "-")
    text = re.sub(r"\s+([)\]])", r"\1", re.sub(r"([(\[])\s+", r"\1", text))
    return text.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')


def is_bullet(text: str) -> bool:
    return text.startswith(BULLETS) or (bool(text) and "\uf000" <= text[0] <= "\uf8ff")


def repair_text(text: str, log: set[str]) -> str:
    for rx, rep, why in REPAIRS:
        new = rx.sub(rep, text)
        if new != text:
            log.add(why)
            text = new
    return text


def _nonempty(row: list[str]) -> list[tuple[int, str]]:
    return [(i, c) for i, c in enumerate(row) if c]


def grid_to_table(raw: list[list[Any]], forced_headers: list[str] | None = None) -> dict[str, Any]:
    """Convert raw PyMuPDF table grid into structured headers, rows, and repair log."""
    grid = [[clean_text(c) for c in row] for row in raw]
    grid = [r for r in grid if any(r)]
    if not grid:
        return {"headers": [], "rows": [], "dropped_rows": [], "repairs": [], "repeated_header": False}

    counts = [len(_nonempty(r)) for r in grid]
    multi = [k for k in counts if k >= 2] or counts
    n = len(forced_headers) if forced_headers else max(set(multi), key=lambda k: (multi.count(k), k))
    first = next((i for i, k in enumerate(counts) if k == n), None)
    if first is None or n < 2:
        return {
            "headers": [],
            "rows": [],
            "dropped_rows": [" | ".join(c for c in r if c) for r in grid],
            "repairs": [],
            "repeated_header": False,
        }

    if forced_headers:
        headers = list(forced_headers)
        repeated = [c for _, c in _nonempty(grid[0])] == forced_headers
        body = 1 if repeated else 0
    else:
        head_idx = [i for i, _ in _nonempty(grid[first])]
        stacked: dict[int, list[str]] = {i: [] for i in head_idx}

        def stack(row: list[str]) -> None:
            for i, c in _nonempty(row):
                stacked[min(head_idx, key=lambda h: abs(h - i))].append(c)

        for r in grid[: first + 1]:
            stack(r)
        body = first + 1
        while body < len(grid) and len(_nonempty(grid[body])) < n:
            stack(grid[body])
            body += 1
        headers = [" ".join(stacked[i]) for i in head_idx]

    log: set[str] = set()
    rows: list[list[str]] = []
    idxs: list[list[int]] = []
    dropped: list[str] = []

    # Merged first column (e.g. "Service Type" spanning several rows): most body rows have the first cell
    # blank and so only n-1 filled cells. Detect it and fill the blank cell down from the row above.
    col0 = _nonempty(grid[first])[0][0]
    body_cells = [_nonempty(r) for r in grid[body:]]
    blank_first = sum(1 for c in body_cells if len(c) == n - 1 and c and c[0][0] != col0)
    full_rows = sum(1 for c in body_cells if len(c) == n)
    fill_first = n >= 3 and blank_first >= 2 and blank_first > full_rows

    leading: list[tuple[int, str]] = []
    labels: set[int] = set()
    for r in grid[body:]:
        cells = _nonempty(r)
        if len(cells) > n:
            cells = [x for k, x in enumerate(cells) if k == 0 or x[1] != cells[k - 1][1]]
        if dropped or (cells and is_bullet(cells[0][1])):
            dropped.append(" | ".join(c for _, c in cells))
            continue
        if forced_headers and not rows and not dropped and len(cells) == 1 and not leading:
            # Top of a continuation page: the tail of the previous page's last row wrapped onto this page.
            leading.append(cells[0])
            continue
        if fill_first and rows and len(cells) == 1 and cells[0][0] == col0:
            # Section label row (only the first column filled, e.g. "Unproven/ not medically necessary"):
            # keep it as its own row instead of gluing it onto the row above.
            rows.append([cells[0][1]] + [""] * (n - 1))
            idxs.append([col0] + [-1] * (n - 1))
            labels.add(len(rows) - 1)
            continue
        if fill_first and len(cells) == n - 1 and cells[0][0] != col0:
            src = next((rows[k][0] for k in range(len(rows) - 1, -1, -1) if k not in labels), "")
            rows.append([src] + [c for _, c in cells])
            idxs.append([col0] + [i for i, _ in cells])
            log.add("merged first column filled down")
            continue
        if len(cells) == n:
            rows.append([c for _, c in cells])
            idxs.append([i for i, _ in cells])
        elif rows and cells and all(i in idxs[-1] for i, _ in cells):
            for i, c in cells:
                k = idxs[-1].index(i)
                rows[-1][k] = f"{rows[-1][k]} {c}"
        else:
            dropped.append(" | ".join(c for _, c in cells))

    out = [{h: repair_text(v, log) for h, v in zip(headers, r)} for r in rows]
    return {
        "headers": headers,
        "rows": out,
        "dropped_rows": dropped,
        "repairs": sorted(log),
        "repeated_header": bool(forced_headers) and body == 1,
        "leading_fragment": leading[0] if leading else None,
    }


def heading_groups(page: pymupdf.Page) -> list[tuple[float, str]]:
    """Return [(y_bottom, text)] for runs of large-font heading lines."""
    lines: list[tuple[float, float, float, str]] = []
    for b in page.get_text("dict")["blocks"]:
        for l in b.get("lines", []):
            text = clean_text("".join(s["text"] for s in l["spans"]))
            if text:
                main = max(l["spans"], key=lambda s: len(s["text"].strip()))
                lines.append((l["bbox"][1], l["bbox"][3], main["size"], text))
    if not lines:
        return []
    body = statistics.median(sz for _, _, sz, _ in lines)
    big = sorted(x for x in lines if x[2] >= max(body * HEADING_SCALE, 14))
    groups: list[tuple[float, str]] = []
    for y0, y1, _, text in big:
        if groups and y0 - groups[-1][0] < 45:
            groups[-1] = (y1, groups[-1][1] + " " + text)
        else:
            groups.append((y1, text))
    return groups


def extract_native_tables(pdf_path: Path, skip_pages: set[int] | None = None) -> dict[str, Any]:
    """Extract all native-text tables from a PDF, skipping pages routed to OCR specs."""
    skip = skip_pages or set()
    tables: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    carried = ""
    prev: list[Any] | None = None

    with pymupdf.open(pdf_path) as pdf:
        for pno, page in enumerate(pdf, 1):
            if pno in skip:
                prev = None
                continue
            groups = heading_groups(page)
            for t in page.find_tables().tables:
                above = [g for g in groups if g[0] <= t.bbox[1] + 1]
                section = above[-1][1] if above else carried
                raw = t.extract()
                cont = bool(
                    prev
                    and not above
                    and t.bbox[1] < 120
                    and prev[1] > prev[2] - CONTINUATION_ZONE
                    and prev[3] == pno - 1
                )
                tbl = grid_to_table(raw, prev[0]["headers"] if cont else None)
                if cont and tbl["rows"]:
                    frag = tbl.get("leading_fragment")
                    if frag and prev[0]["rows"]:
                        # Re-attach the wrapped tail to the last row of the previous page (last column when the
                        # fragment sits in the rightmost filled column, else by column position).
                        col = len(prev[0]["headers"]) - 1
                        last = prev[0]["rows"][-1]
                        key = prev[0]["headers"][col]
                        last[key] = f"{last[key]} {frag[1]}".strip()
                    prev[0]["rows"].extend(tbl["rows"])
                    prev[0]["pages"].append(pno)
                    prev[0]["page_bboxes"][pno] = [round(v, 1) for v in t.bbox]
                    prev[0]["page_norm_bboxes"][pno] = norm_bbox_from_rect(pymupdf.Rect(t.bbox), page.rect)
                    prev[0]["page_rows"][pno] = list(tbl["rows"])
                    prev[0].setdefault("page_repeated", {})[pno] = tbl["repeated_header"]
                    prev[0]["dropped_rows"] += tbl["dropped_rows"]
                    prev[1] = t.bbox[3]
                    prev[3] = pno
                    continue
                if len(tbl["headers"]) < 2 or is_bullet(tbl["headers"][0]):
                    continue
                key = tuple(h.lower() for h in tbl["headers"])
                if key in EXCLUDE_HEADERS:
                    excluded.append(
                        {
                            "page": pno,
                            "reason": EXCLUDE_HEADERS[key],
                            "bbox": [round(v, 1) for v in t.bbox],
                            "bbox_norm": norm_bbox_from_rect(pymupdf.Rect(t.bbox), page.rect),
                            "headers": tbl["headers"],
                            "rows": tbl["rows"],
                        }
                    )
                    continue
                norm_box = norm_bbox_from_rect(pymupdf.Rect(t.bbox), page.rect)
                rec = {
                    "table_id": f"table-{len(tables) + 1:03d}",
                    "page": pno,
                    "pages": [pno],
                    "section": section,
                    "bbox": [round(v, 1) for v in t.bbox],
                    "bbox_norm": norm_box,
                    "extraction_method": "native",
                    **tbl,
                    "page_bboxes": {pno: [round(v, 1) for v in t.bbox]},
                    "page_norm_bboxes": {pno: norm_box},
                    "page_rows": {pno: list(tbl["rows"])},
                }
                tables.append(rec)
                prev = [rec, t.bbox[3], page.rect.height, pno]
            if groups:
                carried = groups[-1][1]

    return {"source": pdf_path.name, "tables": tables, "excluded": excluded}


# --------------------------------------------------------------------------- full-page blocks


def _runs(spans: list[dict[str, Any]]) -> list[tuple[str, bool, bool]]:
    runs: list[tuple[str, bool, bool]] = []
    for s in spans:
        text = s["text"]
        if not text:
            continue
        bold = bool(s["flags"] & 16) or "bold" in s["font"].lower()
        italic = bool(s["flags"] & 2) or any(k in s["font"].lower() for k in ("italic", "oblique"))
        if runs and runs[-1][1:] == (bold, italic):
            runs[-1] = (runs[-1][0] + text, bold, italic)
        else:
            runs.append((text, bold, italic))
    return runs


def _read_lines(page: pymupdf.Page) -> list[dict[str, Any]]:
    lines: list[dict[str, Any]] = []
    for b in page.get_text("dict")["blocks"]:
        for l in b.get("lines", []):
            text = clean_text("".join(s["text"] for s in l["spans"]))
            if not text:
                continue
            main = max(l["spans"], key=lambda s: len(s["text"].strip()))
            x0, y0, x1, y1 = l["bbox"]
            r = _runs(l["spans"])
            lines.append(
                {
                    "x0": x0,
                    "y0": y0,
                    "x1": x1,
                    "y1": y1,
                    "text": text,
                    "size": main["size"],
                    "font": main["font"],
                    "runs": r,
                    "bold": all(x[1] for x in r if x[0].strip()),
                }
            )
    return sorted(lines, key=lambda l: (round(l["y0"]), l["x0"]))


def _is_marker(line: dict[str, Any]) -> bool:
    t = line["text"]
    if NUMBER_MARKER.match(t):
        return True
    return len(t) == 1 and (
        t in "•◦▪‣-"
        or "\uf000" <= t <= "\uf8ff"
        or (t == "o" and any(k in line["font"].lower() for k in MARKER_FONTS))
    )


def _join_markers(lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    pair: dict[int, int] = {}
    used: set[int] = set()
    for i, l in enumerate(lines):
        if not _is_marker(l):
            continue
        mate = next(
            (
                j
                for j, m in enumerate(lines)
                if j != i
                and j not in used
                and not _is_marker(m)
                and abs(m["y0"] - l["y0"]) < 4
                and m["x0"] > l["x1"] - 1
                and m["x0"] - l["x1"] < 40
            ),
            None,
        )
        if mate is not None:
            pair[i] = mate
            used.add(mate)
    out: list[dict[str, Any]] = []
    for i, l in enumerate(lines):
        if i in used:
            continue
        if i in pair:
            m = lines[pair[i]]
            out.append({**m, "marker": l["text"], "marker_x": l["x0"], "y0": min(l["y0"], m["y0"])})
        else:
            out.append(l)
    return sorted(out, key=lambda l: (round(l["y0"]), l["x0"]))


def _glue(prev_runs: list[tuple[str, bool, bool]], new_runs: list[tuple[str, bool, bool]], links: list[str]):
    from urllib.parse import unquote

    tail = re.search(r"https?://\S*$", "".join(r[0] for r in prev_runs))
    if tail and any(
        unquote(u).startswith(unquote(tail.group(0))) and len(unquote(u)) > len(unquote(tail.group(0)))
        for u in links
    ):
        return prev_runs + new_runs
    return prev_runs + [(" ", False, False)] + new_runs


def _plain(runs: list[tuple[str, bool, bool]]) -> str:
    return clean_text("".join(r[0] for r in runs))


def extract_native_page_blocks(
    page: pymupdf.Page,
    pno: int,
    tables: list[dict[str, Any]],
    excluded_on_page: list[dict[str, Any]],
) -> dict[str, Any]:
    """Assemble ordered semantic blocks (headings, paragraphs, lists, tables, images) for a native page."""
    H = page.rect.height
    links = sorted({l["uri"] for l in page.get_links() if l.get("uri")})
    lines = _join_markers(_read_lines(page))
    furniture = [l["text"] for l in lines if l["y0"] >= H - FOOTER_ZONE]
    lines = [l for l in lines if l["y0"] < H - FOOTER_ZONE]
    body = statistics.median(l["size"] for l in lines) if lines else 11.0
    log: set[str] = set()

    placed: list[dict[str, Any]] = []
    for t in tables:
        if pno in t.get("page_bboxes", {}):
            placed.append(
                {
                    "type": "table",
                    "bbox": t["page_bboxes"][pno],
                    "bbox_norm": t.get("page_norm_bboxes", {}).get(pno, t.get("bbox_norm", [])),
                    "headers": t["headers"],
                    "rows": t["page_rows"][pno],
                    "section": t.get("section", ""),
                    "continued": pno != t["pages"][0],
                    "kind": "data",
                    "repeated": t.get("page_repeated", {}).get(pno, False),
                }
            )
    for e in excluded_on_page:
        placed.append(
            {
                "type": "table",
                "bbox": e["bbox"],
                "bbox_norm": e.get("bbox_norm", []),
                "headers": e["headers"],
                "rows": e["rows"],
                "section": "",
                "continued": False,
                "kind": e["reason"],
                "repeated": False,
            }
        )

    consumed: set[int] = set()
    blocks: list[dict[str, Any]] = []
    for tb in placed:
        x0, y0, x1, y1 = tb["bbox"]
        vocab = Counter(w.lower() for h in tb["headers"] for w in h.split())
        for r in tb["rows"]:
            vocab.update(w.lower() for v in r.values() for w in v.split())
        first = None
        for i, l in enumerate(lines):
            if l["x0"] >= x0 - 2 and l["x1"] <= x1 + 2 and y0 - 2 <= l["y0"] and l["y1"] <= y1 + 2:
                words = [w.lower() for w in l["text"].split()]
                if words and sum(w in vocab for w in words) / len(words) >= 0.7 and "marker" not in l:
                    consumed.add(i)
                    first = l["y0"] if first is None else min(first, l["y0"])
        tb["y"] = first if first is not None else y0
        blocks.append(tb)

    heading_min = max(body * HEADING_SCALE, 14)
    prev = None
    for i, l in enumerate(lines):
        if i in consumed:
            prev = None
            continue
        blk: dict[str, Any] | None = None
        if l["size"] >= heading_min:
            if (
                prev
                and prev["type"] == "heading"
                and abs(prev["size"] - l["size"]) < 0.5
                and l["y0"] - prev["y1"] < 20
            ):
                prev["runs"] = _glue(prev["runs"], l["runs"], links)
                prev["y1"] = l["y1"]
                continue
            blk = {"type": "heading", "level": 1 if l["size"] >= 24 else 2, "size": l["size"]}
        elif "marker" in l:
            blk = {
                "type": "item",
                "ordered": bool(NUMBER_MARKER.match(l["marker"])),
                "marker": l["marker"],
                "marker_x": l["marker_x"],
            }
        elif (
            prev
            and prev["type"] in ("paragraph", "item")
            and abs(prev["x0"] - l["x0"]) < 3
            and -5 <= l["y0"] - prev["y1"] < 0.6 * l["size"]
            and not _is_marker(l)
            and prev.get("bold") == l["bold"]
            and not LABEL.match(l["text"])
        ):
            prev["runs"] = _glue(prev["runs"], l["runs"], links)
            prev["y1"] = l["y1"]
            continue
        elif (
            prev
            and prev["type"] == "item"
            and l["x0"] > prev["marker_x"] + 3
            and -5 <= l["y0"] - prev["y1"] < 0.6 * l["size"]
        ):
            prev["runs"] = _glue(prev["runs"], l["runs"], links)
            prev["y1"] = l["y1"]
            continue
        else:
            blk = {"type": "paragraph"}
        blk.update({"x0": l["x0"], "y": l["y0"], "y1": l["y1"], "runs": list(l["runs"]), "bold": l["bold"]})
        blocks.append(blk)
        prev = blk

    for b in blocks:
        if "runs" in b:
            b["runs"] = [(repair_text(t, log), bo, it) for t, bo, it in b["runs"]]
            b["text"] = _plain(b["runs"])
            if b["type"] == "paragraph" and b["bold"] and b["text"].endswith(":") and len(b["text"].split()) <= 8:
                b["type"] = "heading"
                b["level"] = 3

    for info in page.get_image_info():
        r = pymupdf.Rect(info["bbox"]) & page.rect
        if r.width > 8 and r.height > 8:
            blocks.append({"type": "image", "bbox": [round(v, 1) for v in r], "y": r.y0})

    blocks.sort(key=lambda b: (round(b["y"]), b.get("x0", b.get("bbox", [0])[0])))
    xs = sorted({round(b["marker_x"]) for b in blocks if b["type"] == "item"})
    for b in blocks:
        if b["type"] == "item":
            b["level"] = 1 + min(range(len(xs)), key=lambda k: abs(xs[k] - b["marker_x"]))

    return {"blocks": blocks, "furniture": furniture, "links": links, "repairs": sorted(log)}
