"""Deterministic (no LLM) table extraction harness for GEHA coverage-policy PDFs.

PyMuPDF `find_tables()` finds table regions; rule-based cleanup turns the raw
grid into headers + rows; one HTML template renders them. A JSON spec states
which tables a document should yield, and `check` compares output to it.

    python harness.py extract  SOURCE.pdf OUT_DIR
    python harness.py spec-gold RUN_DIR   > specs/<doc>.json   # spec from a reviewed candidate/
    python harness.py spec-draft SOURCE.pdf > draft-spec.json  # spec from this extractor (review it!)
    python harness.py check    SOURCE.pdf SPEC.json
"""
from __future__ import annotations

import argparse
import html
import json
import re
import statistics
import sys
from pathlib import Path

import pymupdf

# Tables whose headers match one of these are page furniture, not policy data.
EXCLUDE_HEADERS = {("date", "updates"): "revision_history"}
HEADING_SCALE = 1.3  # heading = line at least this much larger than body text


def clean(cell) -> str:
    return re.sub(r"\s+", " ", (cell or "").replace(" ", " ")).strip()


def _quotes(text: str) -> str:
    text = text.replace("\u2013", "-").replace("\u2014", "-")
    text = re.sub(r"\s+([)\]])", r"\1", re.sub(r"([(\[])\s+", r"\1", text))
    return text.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')


# --------------------------------------------------------------------------- grid cleanup
BULLETS = ("\u2022", "\u25e6", "\u25aa", "\u2023", "-")


def is_bullet(text: str) -> bool:
    return text.startswith(BULLETS) or bool(text) and "\uf000" <= text[0] <= "\uf8ff"  # Symbol/Wingdings bullets
REPAIRS = [(re.compile(r"oi n(s?)\b"), r"ion\1", "ligature oi n -> ion")]  # garbled 'ti' ligature in text layer


def repair(text: str, log: set) -> str:
    for rx, rep, why in REPAIRS:
        new = rx.sub(rep, text)
        if new != text:
            log.add(why)
            text = new
    return text


def _nonempty(row):
    return [(i, c) for i, c in enumerate(row) if c]


def grid_to_table(raw: list[list], forced_headers: list[str] | None = None) -> dict:
    """Raw PyMuPDF grid -> {headers, rows, dropped_rows, repairs}.
    N = most common number of non-empty cells per row (the real column count).
    - Header block: rows above the first N-cell row, that row, and the sparse rows right after it;
      cells stack top-to-bottom by physical column ('Requires' / 'Prior Auth').
    - Data row: exactly N non-empty cells (a merged cell read twice is de-duplicated).
    - Wrapped row: sparse row sitting under cells of the previous data row; text is appended there.
    - Anything else (bullets, prose swallowed by the table box) ends the table."""
    grid = [[clean(c) for c in row] for row in raw]
    grid = [r for r in grid if any(r)]
    if not grid:
        return {"headers": [], "rows": [], "dropped_rows": [], "repairs": []}
    counts = [len(_nonempty(r)) for r in grid]
    multi = [k for k in counts if k >= 2] or counts
    n = len(forced_headers) if forced_headers else max(set(multi), key=lambda k: (multi.count(k), k))
    first = next((i for i, k in enumerate(counts) if k == n), None)
    if first is None or n < 2:
        return {"headers": [], "rows": [], "dropped_rows": [" | ".join(c for c in r if c) for r in grid], "repairs": []}

    if forced_headers:  # headerless continuation of a table from the previous page
        head_idx, headers, body = list(range(n)), forced_headers, 0
        repeated = [c for _, c in _nonempty(grid[0])] == forced_headers  # header row repeated on this page
        body = 1 if repeated else 0
    else:
        head_idx = [i for i, _ in _nonempty(grid[first])]
        stacked = {i: [] for i in head_idx}
        def stack(row):
            for i, c in _nonempty(row):
                stacked[min(head_idx, key=lambda h: abs(h - i))].append(c)
        for r in grid[:first + 1]:
            stack(r)
        body = first + 1
        while body < len(grid) and len(_nonempty(grid[body])) < n:
            stack(grid[body]); body += 1
        headers = [" ".join(stacked[i]) for i in head_idx]

    log: set = set()
    rows, idxs, dropped = [], [], []
    for r in grid[body:]:
        cells = _nonempty(r)
        if len(cells) > n:  # merged cell read twice by find_tables
            cells = [x for k, x in enumerate(cells) if k == 0 or x[1] != cells[k - 1][1]]
        if dropped or cells and is_bullet(cells[0][1]):
            dropped.append(" | ".join(c for _, c in cells)); continue
        if len(cells) == n:
            rows.append([c for _, c in cells]); idxs.append([i for i, _ in cells])
        elif rows and cells and all(i in idxs[-1] for i, _ in cells):  # wrapped continuation line
            for i, c in cells:
                k = idxs[-1].index(i)
                rows[-1][k] = f"{rows[-1][k]} {c}"
        else:
            dropped.append(" | ".join(c for _, c in cells))
    out = [{h: repair(v, log) for h, v in zip(headers, r)} for r in rows]
    return {"headers": headers, "rows": out, "dropped_rows": dropped, "repairs": sorted(log),
            "repeated_header": bool(forced_headers) and body == 1}


# --------------------------------------------------------------------------- headings
def heading_groups(page: pymupdf.Page) -> list[tuple[float, str]]:
    """[(y_bottom, text)] for each run of large-font lines (a title may wrap across font sizes)."""
    lines = []
    for b in page.get_text("dict")["blocks"]:
        for l in b.get("lines", []):
            text = clean("".join(s["text"] for s in l["spans"]))
            if text:
                lines.append((l["bbox"][1], l["bbox"][3], max(l["spans"], key=lambda s: len(s["text"].strip()))["size"], text))
    if not lines:
        return []
    body = statistics.median(sz for _, _, sz, _ in lines)
    big = sorted(x for x in lines if x[2] >= max(body * HEADING_SCALE, 14))
    groups = []
    for y0, y1, _, text in big:
        if groups and y0 - groups[-1][0] < 45:  # next line of the same heading
            groups[-1] = (y1, groups[-1][1] + " " + text)
        else:
            groups.append((y1, text))
    return groups


# --------------------------------------------------------------------------- extraction
def extract_tables(pdf_path: Path) -> dict:
    tables, excluded, needs_ocr = [], [], []
    carried = ""        # last heading seen on earlier pages
    prev = None         # (table dict, page height) of the last table, for page-break continuation
    with pymupdf.open(pdf_path) as pdf:
        for pno, page in enumerate(pdf, 1):
            if not page.get_text().strip() and (page.get_images() or page.get_drawings()):
                needs_ocr.append(pno)  # no text layer: PyMuPDF cannot read it
                continue
            groups = heading_groups(page)
            for t in page.find_tables().tables:
                above = [g for g in groups if g[0] <= t.bbox[1] + 1]
                section = above[-1][1] if above else carried
                raw = t.extract()
                # continuation: top of page, no heading of its own, previous table ended at the page bottom
                cont = (prev and not above and t.bbox[1] < 120 and prev[1] > prev[2] - 140 and prev[3] == pno - 1)
                tbl = grid_to_table(raw, prev[0]["headers"] if cont else None)
                if cont and tbl["rows"]:
                    prev[0]["rows"].extend(tbl["rows"])
                    prev[0]["pages"].append(pno)
                    prev[0]["page_bboxes"][pno] = [round(v, 1) for v in t.bbox]
                    prev[0]["page_rows"][pno] = list(tbl["rows"])
                    prev[0].setdefault("page_repeated", {})[pno] = tbl["repeated_header"]
                    prev[0]["dropped_rows"] += tbl["dropped_rows"]
                    prev[1] = t.bbox[3]; prev[3] = pno
                    continue
                if len(tbl["headers"]) < 2 or is_bullet(tbl["headers"][0]):
                    continue  # prose/list or reference text that find_tables mistook for a grid
                key = tuple(h.lower() for h in tbl["headers"])
                if key in EXCLUDE_HEADERS:
                    excluded.append({"page": pno, "reason": EXCLUDE_HEADERS[key], "bbox": [round(v, 1) for v in t.bbox],
                                     "headers": tbl["headers"], "rows": tbl["rows"]})
                    continue
                rec = {"table_id": f"table-{len(tables) + 1:03d}", "page": pno, "pages": [pno],
                       "section": section, "bbox": [round(v, 1) for v in t.bbox], **tbl,
                       "page_bboxes": {pno: [round(v, 1) for v in t.bbox]}, "page_rows": {pno: list(tbl["rows"])}}
                tables.append(rec)
                prev = [rec, t.bbox[3], page.rect.height, pno]
            if groups:
                carried = groups[-1][1]
    return {"source": pdf_path.name, "tables": tables, "excluded": excluded, "needs_ocr_pages": needs_ocr}


CSS = """:root{--ink:#071f36;--line:#d6dee6;--header:#06233d;--stripe:#f4f7f9}
body{font-family:-apple-system,"Segoe UI",sans-serif;color:var(--ink);margin:32px auto;max-width:1100px;line-height:1.45}
.table-wrap{overflow-x:auto;border:1px solid var(--line);border-radius:10px}
table{border-collapse:collapse;width:100%}th{background:var(--header);color:#fff;text-align:left}
th,td{padding:10px 14px;border-bottom:1px solid var(--line)}tbody tr:nth-child(even){background:var(--stripe)}"""


def render_html(tbl: dict, source: str) -> str:
    th = "".join(f"<th>{html.escape(h)}</th>" for h in tbl["headers"])
    body = "".join(
        "<tr>" + "".join(f"<td>{html.escape(r[h])}</td>" for h in tbl["headers"]) + "</tr>"
        for r in tbl["rows"])
    title = html.escape(tbl["section"] or tbl["table_id"])
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{title}</title>'
            f"<style>{CSS}</style></head><body><h1>{title}</h1>"
            f'<p>Source: {html.escape(source)} &middot; Page {tbl["page"]}</p>'
            f'<div class="table-wrap"><table class="policy-table"><thead><tr>{th}</tr></thead>'
            f"<tbody>{body}</tbody></table></div></body></html>")


def cmd_extract(pdf: Path, out: Path) -> dict:
    result = extract_tables(pdf)
    out.mkdir(parents=True, exist_ok=True)
    for tbl in result["tables"]:
        (out / f"{tbl['table_id']}.json").write_text(json.dumps(tbl, indent=2, ensure_ascii=False))
        (out / f"{tbl['table_id']}.html").write_text(render_html(tbl, pdf.name))
    (out / "extraction.json").write_text(json.dumps(result, indent=2, ensure_ascii=False))
    return result


# --------------------------------------------------------------------------- spec + check
def spec_from(result: dict, doc_id: str) -> dict:
    return {"document_id": doc_id, "source": result["source"],
            "tables": [{k: t[k] for k in ("page", "section", "headers", "rows")} for t in result["tables"]],
            "excluded": result["excluded"]}


def _collect_excluded(node, page, out):
    """Find `excluded` entries in either findings.json layout (per-page list, or single-page dict)."""
    if isinstance(node, dict):
        if "pdf" in node and re.search(r"page-(\d+)", str(node["pdf"])):
            page = int(re.search(r"page-(\d+)", node["pdf"]).group(1))
        elif isinstance(node.get("page"), int):
            page = node["page"]
        for e in node.get("excluded", []) if isinstance(node.get("excluded"), list) else []:
            out.append({"page": page, "reason": e.get("reason")})
        for v in node.values():
            _collect_excluded(v, page, out)
    elif isinstance(node, list):
        for v in node:
            _collect_excluded(v, page, out)


def spec_from_gold(run_dir: Path) -> dict:
    manifest = json.loads((run_dir / "run-manifest.json").read_text())
    tables = []
    for f in sorted((run_dir / "candidate" / "tables").glob("table-*.json")):
        t = json.loads(f.read_text())
        tables.append({"page": t["source_pages"][0], "section": t["section"],
                       "headers": t["headers"], "rows": t["rows"]})
    excluded = []
    for f in sorted((run_dir / "iterations").glob("*/findings.json")):
        _collect_excluded(json.loads(f.read_text()), None, excluded)
    excluded = sorted({(e["page"], e["reason"]) for e in excluded})
    excluded = [{"page": p, "reason": r} for p, r in excluded]
    return {"document_id": manifest["document_id"], "source": "input/source.pdf",
            "gold": "reviewed candidate/tables/*.json", "tables": tables, "excluded": excluded}


def check(result: dict, spec: dict) -> list[str]:
    """Differences between extraction and spec. Spec waivers ({match, reason}) turn matching
    differences into 'WAIVED: ...' lines; needs_ocr_pages must equal what the harness detects."""
    errs = _diffs(result, spec)
    if spec.get("needs_ocr_pages") or result.get("needs_ocr_pages"):
        if spec.get("needs_ocr_pages") == result.get("needs_ocr_pages"):
            return [f"SKIP needs OCR: pages {result['needs_ocr_pages']} have no text layer"]
        errs.append(f"needs_ocr_pages {result.get('needs_ocr_pages')} != spec {spec.get('needs_ocr_pages')}")
    out = []
    for e in errs:
        w = next((w for w in spec.get("waivers", []) if w["match"] in e), None)
        out.append(f"WAIVED: {e}  [{w['reason']}]" if w else e)
    return out


def _diffs(result: dict, spec: dict) -> list[str]:
    errs = []
    got, want = result["tables"], spec["tables"]
    if len(got) != len(want):
        errs.append(f"table count: got {len(got)}, spec {len(want)}")
    unpaged = any(e["page"] is None for e in spec["excluded"])  # some gold layouts do not record the page
    key = (lambda e: e["reason"]) if unpaged else (lambda e: (e["page"], e["reason"]))
    if [key(e) for e in result["excluded"]] != [key(e) for e in spec["excluded"]]:
        errs.append(f"excluded: got {result['excluded']}, spec {spec['excluded']}")
    for i, (g, w) in enumerate(zip(got, want), 1):
        tag = f"table {i} (page {g['page']})"
        if g["page"] != w["page"]:
            errs.append(f"{tag}: page {g['page']} != {w['page']}")
        if _quotes(g["section"]) != _quotes(w["section"]):
            errs.append(f"{tag}: section {g['section']!r} != {w['section']!r}")
        if g["headers"] != w["headers"]:
            errs.append(f"{tag}: headers {g['headers']} != {w['headers']}")
        if g["dropped_rows"]:
            errs.append(f"{tag}: dropped non-table rows (informational): {len(g['dropped_rows'])}")
        if len(g["rows"]) != len(w["rows"]):
            errs.append(f"{tag}: row count {len(g['rows'])} != {len(w['rows'])}")
        for j, (gr, wr) in enumerate(zip(g["rows"], w["rows"]), 1):
            for h in w["headers"]:
                if _quotes(gr.get(h, "")) != _quotes(wr.get(h, "")):
                    errs.append(f"{tag} row {j} [{h}]: {gr.get(h)!r} != {wr[h]!r}")
    return errs


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("extract"); e.add_argument("pdf", type=Path); e.add_argument("out", type=Path)
    g = sub.add_parser("spec-gold"); g.add_argument("run_dir", type=Path)
    d = sub.add_parser("spec-draft"); d.add_argument("pdf", type=Path)
    c = sub.add_parser("check"); c.add_argument("pdf", type=Path); c.add_argument("spec", type=Path)
    a = ap.parse_args()

    if a.cmd == "extract":
        r = cmd_extract(a.pdf, a.out)
        print(f"{len(r['tables'])} tables, {len(r['excluded'])} excluded -> {a.out}")
    elif a.cmd == "spec-gold":
        print(json.dumps(spec_from_gold(a.run_dir), indent=2, ensure_ascii=False))
    elif a.cmd == "spec-draft":
        print(json.dumps(spec_from(extract_tables(a.pdf), a.pdf.stem), indent=2, ensure_ascii=False))
    else:
        errs = check(extract_tables(a.pdf), json.loads(a.spec.read_text()))
        for x in errs:
            print("NOTE" if "informational" in x or x.startswith("WAIVED") else "SKIP" if x.startswith("SKIP") else "FAIL", x)
        hard = [x for x in errs if not x.startswith(("WAIVED", "SKIP")) and "informational" not in x]
        print("PASS" if not hard else f"FAILED ({len(hard)} differences)")
        return 1 if hard else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
