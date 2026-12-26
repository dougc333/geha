"""Deterministic (no LLM) full-page HTML for coverage-policy PDFs, plus a per-page spec check.

Each PDF page becomes semantic HTML: headings, paragraphs, nested bullet/numbered lists,
bold/italic runs, links, image crops and tables (tables come from harness.py). Footers are
recorded as furniture. A page spec (page-NNN-fullpage.json) holds the expected block outline;
`check` also measures word recall/precision against the PDF text layer.

    python harness_fullpage.py render     SOURCE.pdf OUT_DIR
    python harness_fullpage.py spec-draft SOURCE.pdf DOC_ID SPEC_DIR      # draft: review before trusting
    python harness_fullpage.py check      SOURCE.pdf SPEC_DIR [OUT_DIR]
"""
from __future__ import annotations

import argparse
import difflib
import html
import json
import re
import statistics
from urllib.parse import unquote
import sys
from collections import Counter
from pathlib import Path

import pymupdf

import harness

FOOTER_ZONE = 60           # points from the bottom edge: page number + running title
NUMBER_MARKER = re.compile(r"^(\d+|[a-zA-Z])[.)]$")
BULLET = "o•◦▪‣\uf000-\uf0ff"
LEADING_BULLET = re.compile(rf"^\s*([{BULLET}])\s+(?=[\w(\"“‘'])")       # bullet and text stored as one line
SQUASHED_BULLET = re.compile(r"(?:^|\s)o\s+(?=[A-Z])|\s[•◦▪‣\uf000-\uf0ff]\s")   # bullet left inside a block's text
LABEL = re.compile(r"^[A-Z][\w()/ ,-]{1,40}:(\s|$)")   # "Policy type: ..." starts its own paragraph
URL = re.compile(r"https?://[^\s<>\"]+")


# --------------------------------------------------------------------------- lines
# Raised footnote numbers are kept between these private characters until the HTML is written, so
# "0-2" with footnote 2 does not become "0-22". The spec outline and word check see plain text.
SUP_OPEN, SUP_CLOSE = "\ue000", "\ue001"
FOOTNOTE = re.compile(r"\s*\d+(?:\s*,\s*\d+)*\s*")


def _runs(spans):
    runs = []
    for s in spans:
        text = s["text"]
        if not text:
            continue
        if s["flags"] & 1 and FOOTNOTE.fullmatch(text):
            text = f"{SUP_OPEN}{text}{SUP_CLOSE}"
        bold = bool(s["flags"] & 16) or "bold" in s["font"].lower()
        italic = bool(s["flags"] & 2) or any(k in s["font"].lower() for k in ("italic", "oblique"))
        if runs and runs[-1][1:] == (bold, italic):
            runs[-1] = (runs[-1][0] + text, bold, italic)
        else:
            runs.append((text, bold, italic))
    return runs


def read_lines(page: pymupdf.Page) -> list[dict]:
    lines, words = [], page.get_text("words")
    for b in page.get_text("dict")["blocks"]:
        for l in b.get("lines", []):
            text = harness.clean("".join(s["text"] for s in l["spans"]))
            if not text:
                continue
            main = max(l["spans"], key=lambda s: len(s["text"].strip()))
            x0, y0, x1, y1 = l["bbox"]
            line = {"x0": x0, "y0": y0, "x1": x1, "y1": y1, "text": text, "size": main["size"],
                    "font": main["font"], "runs": _runs(l["spans"]),
                    "bold": all(r[1] for r in _runs(l["spans"]) if r[0].strip())}
            lines += _split_bullet(line, words)
    return sorted(lines, key=lambda l: (round(l["y0"]), l["x0"]))


def _split_bullet(line: dict, words: list) -> list[dict]:
    """Separate "o Text" into the bullet and its text, as if the PDF had stored them apart."""
    match = LEADING_BULLET.match(line["text"])
    row = sorted(w for w in words if w[0] >= line["x0"] - 1 and w[2] <= line["x1"] + 1
                 and line["y0"] - 1 <= (w[1] + w[3]) / 2 <= line["y1"] + 1)
    if not match or len(row) < 2 or row[0][4] != match.group(1):
        return [line]
    runs, drop = [], len(LEADING_BULLET.match("".join(r[0] for r in line["runs"])).group(0))
    for text, bold, italic in line["runs"]:
        kept, drop = text[drop:], max(0, drop - len(text))
        if kept:
            runs.append((kept, bold, italic))
    return [
        {**line, "x1": row[0][2], "text": match.group(1), "runs": [(match.group(1), False, False)], "bold": False},
        {**line, "x0": row[1][0], "text": line["text"][match.end():], "runs": runs,
         "bold": all(r[1] for r in runs if r[0].strip())},
    ]


def is_marker(line: dict) -> bool:
    t = line["text"]
    if NUMBER_MARKER.match(t):
        return True
    return len(t) == 1 and (t == "-" or bool(re.match(f"[{BULLET}]", t)))


def join_markers(lines: list[dict]) -> list[dict]:
    """A bullet/number glyph is its own line in the PDF; attach it to the text line beside it."""
    pair, used = {}, set()          # marker index -> text-line index
    for i, l in enumerate(lines):
        if not is_marker(l):
            continue
        mate = next((j for j, m in enumerate(lines) if j != i and j not in used and not is_marker(m)
                     and abs(m["y0"] - l["y0"]) < 4 and m["x0"] > l["x1"] - 1 and m["x0"] - l["x1"] < 40), None)
        if mate is not None:
            pair[i] = mate; used.add(mate)
    out = []
    for i, l in enumerate(lines):
        if i in used:
            continue
        if i in pair:
            m = lines[pair[i]]
            out.append({**m, "marker": l["text"], "marker_x": l["x0"], "y0": min(l["y0"], m["y0"])})
        else:
            out.append(l)
    return sorted(out, key=lambda l: (round(l["y0"]), l["x0"]))


# --------------------------------------------------------------------------- blocks
LINKS: list[str] = []     # URI annotations of the page being built


def _glue(prev_runs, new_runs):
    """Join a wrapped line to its block; no space when a URL was broken across lines
    (the fragment before the break must be a strict prefix of a link annotation on the page)."""
    tail = re.search(r"https?://\S*$", "".join(r[0] for r in prev_runs))
    if tail and any(unquote(u).startswith(unquote(tail.group(0))) and len(unquote(u)) > len(unquote(tail.group(0))) for u in LINKS):
        return prev_runs + new_runs
    return prev_runs + [(" ", False, False)] + new_runs


def _inline(runs) -> str:
    out = []
    for text, bold, italic in runs:
        t = html.escape(text).replace(SUP_OPEN, "<sup>").replace(SUP_CLOSE, "</sup>")
        if bold and t.strip():
            t = f"<strong>{t}</strong>"
        if italic and t.strip():
            t = f"<em>{t}</em>"
        out.append(t)
    s = "".join(out)
    return URL.sub(lambda m: _link(m.group(0)), s)


def _link(raw: str) -> str:
    url = re.sub(r"</?(strong|em)>.*$", "", raw)       # stop at an inline tag boundary
    tail = ""
    while url and url[-1] in ".,;)":
        tail, url = url[-1] + tail, url[:-1]
    href = next((u for u in LINKS if u == url or unquote(u) == unquote(url)), url)
    return f'<a href="{href}">{url}</a>{tail}{raw[len(url) + len(tail):]}'


def _grow(block: dict, line: dict) -> None:
    """Extend a block's box over another of its lines."""
    x0, y0, x1, y1 = block["box"]
    block["box"] = [min(x0, line.get("marker_x", line["x0"])), min(y0, line["y0"]), max(x1, line["x1"]), max(y1, line["y1"])]


def _plain(runs) -> str:
    return harness.clean("".join(r[0] for r in runs).replace(SUP_OPEN, "").replace(SUP_CLOSE, ""))


def build_blocks(page: pymupdf.Page, tables: list[dict], pno: int) -> dict:
    H = page.rect.height
    LINKS[:] = [l["uri"] for l in page.get_links() if l.get("uri")]
    lines = join_markers(read_lines(page))
    footer = [l for l in lines if l["y0"] >= H - FOOTER_ZONE]
    furniture = [l["text"] for l in footer]
    lines = [l for l in lines if l["y0"] < H - FOOTER_ZONE]
    body = statistics.median(l["size"] for l in lines) if lines else 11
    log: set = set()

    # tables on this page (data tables from harness + excluded ones such as revision history)
    placed = []
    for t in tables:
        if pno in t["page_bboxes"]:
            placed.append({"type": "table", "bbox": t["page_bboxes"][pno], "headers": t["headers"],
                           "rows": t["page_rows"][pno], "section": t.get("section", ""),
                           "continued": pno != t["pages"][0], "kind": "data",
                           "repeated": t.get("page_repeated", {}).get(pno, False)})
    for e in tables_excluded.get(pno, []):
        placed.append({"type": "table", "bbox": e["bbox"], "headers": e["headers"], "rows": e["rows"],
                       "section": "", "continued": False, "kind": e["reason"], "repeated": False})

    consumed, blocks = set(), []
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

    heading_min = max(body * harness.HEADING_SCALE, 14)
    prev = None
    for i, l in enumerate(lines):
        if i in consumed:
            prev = None
            continue
        text = _plain(l["runs"])
        blk = None
        if l["size"] >= heading_min:
            if prev and prev["type"] == "heading" and abs(prev["size"] - l["size"]) < 0.5 and l["y0"] - prev["y1"] < 20:
                prev["runs"] = _glue(prev["runs"], l["runs"]); prev["y1"] = l["y1"]; _grow(prev, l)
                continue
            blk = {"type": "heading", "level": 1 if l["size"] >= 24 else 2, "size": l["size"]}
        elif "marker" in l:
            blk = {"type": "item", "ordered": bool(NUMBER_MARKER.match(l["marker"])), "marker": l["marker"],
                   "marker_x": l["marker_x"]}
        elif (prev and prev["type"] in ("paragraph", "item") and abs(prev["x0"] - l["x0"]) < 3
              and -5 <= l["y0"] - prev["y1"] < 0.6 * l["size"] and not is_marker(l)
              and prev.get("bold") == l["bold"] and not LABEL.match(l["text"])):
            prev["runs"] = _glue(prev["runs"], l["runs"]); prev["y1"] = l["y1"]; _grow(prev, l)
            continue
        elif prev and prev["type"] == "item" and l["x0"] > prev["marker_x"] + 3 and -5 <= l["y0"] - prev["y1"] < 0.6 * l["size"]:
            prev["runs"] = _glue(prev["runs"], l["runs"]); prev["y1"] = l["y1"]; _grow(prev, l)   # hanging continuation
            continue
        else:
            blk = {"type": "paragraph"}
        blk.update({"x0": l["x0"], "y": l["y0"], "y1": l["y1"], "runs": list(l["runs"]), "bold": l["bold"],
                    "box": [l.get("marker_x", l["x0"]), l["y0"], l["x1"], l["y1"]]})
        blocks.append(blk)
        prev = blk

    for b in blocks:
        if "runs" in b:
            b["runs"] = [(harness.repair(t, log), bo, it) for t, bo, it in b["runs"]]
            b["text"] = _plain(b["runs"])
            if b["type"] == "paragraph" and b["bold"] and b["text"].endswith(":") and len(b["text"].split()) <= 8:
                b["type"] = "heading"; b["level"] = 3          # bold label such as "Universal Approval Criteria:"
    # images (logos, figures): crop to PNG on render
    for info in page.get_image_info():
        r = pymupdf.Rect(info["bbox"]) & page.rect
        if r.width > 8 and r.height > 8:
            blocks.append({"type": "image", "bbox": [round(v, 1) for v in r], "y": r.y0})
    blocks.sort(key=lambda b: (round(b["y"]), b.get("x0", b.get("bbox", [0])[0])))
    # nesting level of list items = rank of marker x among this page's markers
    xs = sorted({round(b["marker_x"]) for b in blocks if b["type"] == "item"})
    for b in blocks:
        if b["type"] == "item":
            b["level"] = 1 + min(range(len(xs)), key=lambda k: abs(xs[k] - b["marker_x"]))
    links = sorted({l["uri"] for l in page.get_links() if l.get("uri")})
    boxes = [_box("list item" if b["type"] == "item" else b["type"], b.get("box") or b["bbox"],
                  b.get("text") or " | ".join(b.get("headers", []))) for b in blocks]
    boxes += [_box("footer", [l["x0"], l["y0"], l["x1"], l["y1"]], l["text"]) for l in footer]
    return {"blocks": blocks, "furniture": furniture, "links": links, "repairs": sorted(log), "boxes": boxes}


def _box(kind: str, bbox, text: str) -> dict:
    return {"type": kind, "bbox": [round(float(v), 1) for v in bbox], "text": text[:80]}


def boxes_match(got: list[dict], want: list[dict], tolerance: float = 2) -> bool:
    """Same boxes in the same order, allowing two points (under a millimetre) of movement."""
    return len(got) == len(want) and all(
        g["type"] == w["type"] and all(abs(a - b) <= tolerance for a, b in zip(g["bbox"], w["bbox"]))
        for g, w in zip(got, want))


tables_excluded: dict[int, list] = {}


# --------------------------------------------------------------------------- html
CSS = """body{font:15px/1.5 Calibri,-apple-system,"Segoe UI",sans-serif;color:#071f36;margin:0;background:#edf2f6}
article.page{max-width:820px;margin:24px auto;padding:40px 56px;background:#fff;box-shadow:0 4px 18px rgba(7,31,54,.12)}
h1{font:700 2rem/1.15 Georgia,serif;margin:0 0 .6em}h2{font-size:1.4rem;margin:1.2em 0 .4em}h3{font-size:1.05rem;margin:1em 0 .3em}
p{margin:.5em 0}ul,ol{margin:.4em 0;padding-left:1.4em}li{margin:.25em 0}img{max-width:100%}
table{border-collapse:collapse;width:100%;margin:.8em 0;font-size:.92em}th{background:#06233d;color:#fff;text-align:left}
th,td{padding:7px 11px;border-bottom:1px solid #d6dee6;vertical-align:top}tbody tr:nth-child(even){background:#f4f7f9}
.cont{font-size:.8em;color:#5f6f7f}footer{margin-top:2em;padding-top:.6em;border-top:1px solid #d6dee6;color:#5f6f7f;font-size:.8em}"""


def _table(b) -> str:
    th = "".join(f"<th>{html.escape(h)}</th>" for h in b["headers"])
    rows = "".join("<tr>" + "".join(f"<td>{html.escape(r[h])}</td>" for h in b["headers"]) + "</tr>" for r in b["rows"])
    cap = '<p class="cont">(table continued from previous page)</p>' if b["continued"] else ""
    syn = ' data-synthetic="1"' if b["continued"] and not b["repeated"] else ""   # header repeated from the previous page, not on this one
    return f'{cap}<table class="{b["kind"]}"><thead{syn}><tr>{th}</tr></thead><tbody>{rows}</tbody></table>'


def render_html(page: pymupdf.Page, pno: int, data: dict, asset_dir: Path | None) -> str:
    out, stack = [], []          # stack of (tag, level)
    LINKS[:] = data["links"]     # hrefs use the page's own link annotations

    def close(to=0):
        while len(stack) > to:
            out.append(f"</{stack.pop()[0]}>")
    for n, b in enumerate(data["blocks"]):
        t = b["type"]
        if t == "item":
            tag = "ol" if b["ordered"] else "ul"
            while stack and (stack[-1][1] > b["level"] or (stack[-1][1] == b["level"] and stack[-1][0] != tag)):
                out.append(f"</{stack.pop()[0]}>")
            if not stack or stack[-1][1] < b["level"]:
                out.append(f"<{tag}>"); stack.append((tag, b["level"]))
            start = f' value="{b["marker"].rstrip(".)")}"' if b["ordered"] and b["marker"][:-1].isdigit() else ""
            out.append(f"<li{start}>{_inline(b['runs'])}</li>")
            continue
        close()
        if t == "heading":
            out.append(f'<h{b["level"]}>{_inline(b["runs"])}</h{b["level"]}>')
        elif t == "paragraph":
            out.append(f"<p>{_inline(b['runs'])}</p>")
        elif t == "table":
            out.append(_table(b))
        elif t == "image":
            if asset_dir:
                asset_dir.mkdir(parents=True, exist_ok=True)
                name = f"page-{pno:03d}-img-{n}.png"
                page.get_pixmap(clip=pymupdf.Rect(b["bbox"]), matrix=pymupdf.Matrix(2, 2), alpha=False).save(asset_dir / name)
                out.append(f'<p><img alt="" src="{asset_dir.name}/{name}"></p>')
            else:
                out.append("<p><!-- image --></p>")
    close()
    foot = " &middot; ".join(html.escape(f) for f in data["furniture"])
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>page {pno}</title><style>{CSS}</style></head>'
            f'<body><article class="page" data-page="{pno}">{"".join(out)}<footer>{foot}</footer></article></body></html>')


# --------------------------------------------------------------------------- outline / spec / check
def outline(data: dict) -> list[dict]:
    out, cur = [], None
    for b in data["blocks"]:
        if b["type"] == "item":
            if cur is None or cur["ordered"] != b["ordered"]:
                cur = {"type": "list", "ordered": b["ordered"], "items": []}
                out.append(cur)
            cur["items"].append({"level": b["level"], "text": b["text"]})
            continue
        cur = None
        if b["type"] == "heading":
            out.append({"type": "heading", "level": b["level"], "text": b["text"]})
        elif b["type"] == "paragraph":
            out.append({"type": "paragraph", "text": b["text"]})
        elif b["type"] == "table":
            out.append({"type": "table", "kind": b["kind"], "headers": b["headers"], "rows": len(b["rows"]),
                        "continued": b["continued"]})
        else:
            out.append({"type": "image", "bbox": b["bbox"]})
    return out


def process(pdf_path: Path) -> list[tuple[pymupdf.Page, int, dict]]:
    res = harness.extract_tables(pdf_path)
    tables_excluded.clear()
    for e in res["excluded"]:
        tables_excluded.setdefault(e["page"], []).append(e)
    pdf = pymupdf.open(pdf_path)
    out = []
    for pno, page in enumerate(pdf, 1):
        if pno in res["needs_ocr_pages"]:
            out.append((page, pno, {"blocks": [], "furniture": [], "links": [], "repairs": [], "needs_ocr": True}))
        else:
            out.append((page, pno, build_blocks(page, res["tables"], pno)))
    return out


def page_words(page: pymupdf.Page, drop_footer: bool, markers: list[str] | None = None) -> list[str]:
    """PDF text-layer words, minus footer lines and list markers (the HTML renders those as <li>)."""
    H = page.rect.height
    skip = Counter(m.lower() for m in markers or [])
    out = []
    for w in page.get_text("words", sort=True):
        if drop_footer and w[1] >= H - FOOTER_ZONE:
            continue
        word = harness._quotes(w[4]).lower()
        if skip[word] > 0 and (len(word) == 1 or NUMBER_MARKER.match(word)):
            skip[word] -= 1
            continue
        out.append(word)
    uris = [unquote(l["uri"]).lower() for l in page.get_links() if l.get("uri")]
    merged, i = [], 0
    while i < len(out):          # a URL broken after '-' is two PDF words but one HTML word
        w = out[i]
        if w.startswith("http") and w.endswith("-") and i + 1 < len(out) and any(w + out[i + 1] in u for u in uris):
            w, i = w + out[i + 1], i + 1
        merged.append(w); i += 1
    return merged


def html_words(doc: str) -> list[str]:
    body = re.sub(r"<footer>.*?</footer>|<style>.*?</style>|<title>.*?</title>|<p class=\"cont\">.*?</p>"
                  r"|<thead data-synthetic.*?</thead>", " ", doc, flags=re.S)
    body = re.sub(r"</?(a|strong|em|sup)\b[^>]*>", "", body)           # inline tags never split a word
    return [harness._quotes(w).lower() for w in html.unescape(re.sub(r"<[^>]+>", " ", body)).split()]


def fidelity(page, doc: str, data: dict) -> dict:
    words = page_words(page, True, [b["marker"] for b in data["blocks"] if b["type"] == "item"])
    src, got = Counter(words), Counter(html_words(doc))
    common = sum((src & got).values())
    seq = difflib.SequenceMatcher(None, words, html_words(doc), autojunk=False).ratio()
    return {"recall": common / max(1, sum(src.values())), "precision": common / max(1, sum(got.values())), "order": seq}


def spec_for(doc_id: str, source: str, pno: int, data: dict, doc: str, page) -> dict:
    return {"document_id": doc_id, "page": pno, "source": source, "status": "draft-unreviewed",
            "min_word_recall": 0.98, "min_word_precision": 0.98, "min_order_ratio": 0.9,
            "needs_ocr": data.get("needs_ocr", False), "furniture": data["furniture"], "links": data["links"],
            "images": sum(1 for b in data["blocks"] if b["type"] == "image"), "blocks": outline(data),
            "page_size": [round(page.rect.width, 1), round(page.rect.height, 1)], "boxes": data.get("boxes", [])}


def check_page(spec: dict, page, data: dict, doc: str) -> list[str]:
    errs = []
    if spec.get("needs_ocr") or data.get("needs_ocr"):
        return [] if spec.get("needs_ocr") and data.get("needs_ocr") else ["needs_ocr differs from spec"]
    f = fidelity(page, doc, data)
    has_table = any(b["type"] == "table" for b in data["blocks"])
    for key, spec_key in (("recall", "min_word_recall"), ("precision", "min_word_precision"), ("order", "min_order_ratio")):
        if key == "order" and has_table:
            continue   # table cells are read row-wise in HTML, column-wise in the PDF word stream
        if f[key] < spec[spec_key]:
            errs.append(f"word {key} {f[key]:.3f} < {spec[spec_key]}")
    for b in data["blocks"]:
        if b["type"] in ("item", "paragraph") and (found := SQUASHED_BULLET.search(b["text"])):
            errs.append(f"list bullet left inside text: ...{b['text'][max(0, found.start() - 30):found.end() + 30]}...")
    if data["furniture"] != spec["furniture"]:
        errs.append(f"furniture {data['furniture']} != {spec['furniture']}")
    if data["links"] != spec["links"]:
        errs.append(f"links {data['links']} != {spec['links']}")
    hrefs = set(re.findall(r'href="([^"]+)"', doc))
    for uri in data["links"]:
        if html.escape(uri) not in hrefs and uri not in hrefs:
            errs.append(f"PDF link annotation not present as <a>: {uri}")
    if "boxes" in spec and not boxes_match(data["boxes"], spec["boxes"]):
        errs.append(f"bounding boxes differ: {len(data['boxes'])} now, {len(spec['boxes'])} in the spec")
    got, want = outline(data), spec["blocks"]
    got_img = [g for g in got if g["type"] == "image"]
    if len(got_img) != spec["images"]:
        errs.append(f"images {len(got_img)} != {spec['images']}")
    strip = lambda o: [x for x in o if x["type"] != "image"]
    got, want = strip(got), strip(want)
    if len(got) != len(want):
        errs.append(f"block count {len(got)} != {len(want)}")
    for i, (g, w) in enumerate(zip(got, want), 1):
        if json.dumps(g, sort_keys=True) != json.dumps(w, sort_keys=True):
            errs.append(f"block {i} ({w['type']}) differs: got {json.dumps(g)[:140]} spec {json.dumps(w)[:140]}")
    return errs


def spec_path(spec_dir: Path, pno: int) -> Path:
    return spec_dir / f"page-{pno:03d}-fullpage.json"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("render"); r.add_argument("pdf", type=Path); r.add_argument("out", type=Path)
    s = sub.add_parser("spec-draft"); s.add_argument("pdf", type=Path); s.add_argument("doc_id"); s.add_argument("spec_dir", type=Path)
    c = sub.add_parser("check"); c.add_argument("pdf", type=Path); c.add_argument("spec_dir", type=Path); c.add_argument("out", type=Path, nargs="?")
    a = ap.parse_args()

    pages = process(a.pdf)
    if a.cmd in ("render", "check") and (a.cmd == "render" or a.out):
        out = a.out
        out.mkdir(parents=True, exist_ok=True)
    if a.cmd == "render":
        for page, pno, data in pages:
            doc = render_html(page, pno, data, a.out / "assets")
            (a.out / f"page-{pno:03d}.html").write_text(doc)
            (a.out / f"page-{pno:03d}.json").write_text(json.dumps({**data, "blocks": outline(data)}, indent=2, ensure_ascii=False))
            f = fidelity(page, doc, data) if not data.get("needs_ocr") else {}
            print(f"page {pno}: {len(data['blocks'])} blocks", {k: round(v, 3) for k, v in f.items()})
        return 0
    if a.cmd == "spec-draft":
        a.spec_dir.mkdir(parents=True, exist_ok=True)
        for page, pno, data in pages:
            doc = render_html(page, pno, data, None)
            spec_path(a.spec_dir, pno).write_text(json.dumps(
                spec_for(a.doc_id, str(a.pdf), pno, data, doc, page), indent=2, ensure_ascii=False))
        print(f"wrote {len(pages)} draft specs to {a.spec_dir}")
        return 0
    bad = 0
    for page, pno, data in pages:
        sp = spec_path(a.spec_dir, pno)
        if not sp.exists():
            print(f"page {pno}: no spec"); bad += 1; continue
        doc = render_html(page, pno, data, a.out / "assets" if a.out else None)
        if a.out:
            (a.out / f"page-{pno:03d}.html").write_text(doc)
        errs = check_page(json.loads(sp.read_text()), page, data, doc)
        print(f"page {pno}: {'PASS' if not errs else 'FAIL'}")
        for e in errs:
            print("   ", e)
        bad += bool(errs)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
