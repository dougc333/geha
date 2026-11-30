"""Build out/index.html: every policy's extracted tables next to the PDF pages they came from.

    python build_index.py        # after run_all.py
"""
import html
import json
from pathlib import Path

import pymupdf

import harness

ROOT = Path("/Users/dc/geha/crawl_dir/runs/coverage-policies")
OUT = Path("out")
ZOOM = 1.3


def render_pages(pdf_path: Path, pages: set[int], boxes: dict[int, list], folder: Path) -> dict[int, str]:
    """PNG per page with the extracted table boxes outlined; returns {page: relative path}."""
    folder.mkdir(parents=True, exist_ok=True)
    out = {}
    with pymupdf.open(pdf_path) as pdf:
        for pno in sorted(pages):
            page = pdf[pno - 1]
            for bbox in boxes.get(pno, []):
                page.draw_rect(pymupdf.Rect(bbox), color=(0.1, 0.6, 0.3), width=2)
            name = f"page-{pno}.png"
            page.get_pixmap(matrix=pymupdf.Matrix(ZOOM, ZOOM), alpha=False).save(folder / name)
            out[pno] = f"{folder.name}/{name}"
    return out


def table_html(t: dict) -> str:
    head = "".join(f"<th>{html.escape(h)}</th>" for h in t["headers"])
    body = "".join("<tr>" + "".join(f"<td>{html.escape(r[h])}</td>" for h in t["headers"]) + "</tr>"
                   for r in t["rows"])
    return f'<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'


def section(sp: Path) -> tuple[str, str]:
    spec = json.loads(sp.read_text())
    short = sp.stem.replace("geha-coverage-policy-", "")
    pdf = ROOT / spec["source"]
    res = harness.extract_tables(pdf)
    errs = [e for e in harness.check(res, spec) if "informational" not in e]
    hard = [e for e in errs if not e.startswith(("WAIVED", "SKIP"))]
    status = "fail" if hard else "skip" if errs and errs[0].startswith("SKIP") else "waived" if errs else "pass"

    pages = {p for t in res["tables"] for p in t["pages"]} | set(res["needs_ocr_pages"])
    boxes: dict[int, list] = {}
    for t in res["tables"]:
        boxes.setdefault(t["page"], []).append(t["bbox"])
    imgs = render_pages(pdf, pages, boxes, OUT / short)

    notes = "".join(f'<li class="{"w" if e.startswith("WAIVED") else "f"}">{html.escape(e)}</li>' for e in errs)
    parts = [f'<section id="{short}" data-status="{status}"><h2>{short} <span class="b {status}">{status}</span></h2>',
             f'<p class="src">{html.escape(spec["source"])}</p>', f"<ul>{notes}</ul>" if notes else ""]
    for p in res["needs_ocr_pages"]:
        parts.append(f'<div class="row"><div class="pg"><b>Page {p}: no text layer, needs OCR</b>'
                     f'<img loading="lazy" src="{imgs[p]}"></div></div>')
    for t in res["tables"]:
        pg = "".join(f'<figure><figcaption>PDF page {p}</figcaption><img loading="lazy" src="{imgs[p]}"></figure>'
                     for p in t["pages"])
        dropped = (f'<p class="d">Dropped non-table rows: {len(t["dropped_rows"])}</p>' if t["dropped_rows"] else "")
        rep = f'<p class="d">Text repairs: {html.escape(", ".join(t["repairs"]))}</p>' if t["repairs"] else ""
        parts.append(f'<div class="row"><div class="pg">{pg}</div><div class="tb">'
                     f'<h3>{html.escape(t["section"] or "(no heading)")}</h3>'
                     f'<p class="d">{t["table_id"]} &middot; pages {t["pages"]} &middot; {len(t["rows"])} rows</p>'
                     f'{table_html(t)}{dropped}{rep}</div></div>')
    if res["excluded"]:
        parts.append(f'<p class="d">Excluded: {html.escape(json.dumps(res["excluded"]))}</p>')
    parts.append("</section>")
    return status, "\n".join(parts)


CSS = """body{font:14px -apple-system,"Segoe UI",sans-serif;margin:0;color:#071f36;background:#f4f7f9}
nav{position:sticky;top:0;background:#fff;border-bottom:1px solid #d6dee6;padding:10px 20px;z-index:2}
nav a{display:inline-block;margin:2px 4px;text-decoration:none;color:#071f36;font-size:12px}
nav label{margin-right:12px}main{padding:20px;max-width:1700px;margin:auto}
section{background:#fff;border:1px solid #d6dee6;border-radius:10px;padding:16px 20px;margin-bottom:24px}
h2{margin:0 0 4px}h3{margin:0 0 2px}.src,.d{color:#5f6f7f;font-size:12px;margin:2px 0}
.b{font-size:11px;padding:2px 8px;border-radius:10px;vertical-align:middle}
.pass{background:#d9f2e3}.waived{background:#fff1c9}.skip{background:#e4e7eb}.fail{background:#ffd9d9}
.row{display:grid;grid-template-columns:minmax(320px,42%) 1fr;gap:20px;margin:14px 0;align-items:start}
.pg img{width:100%;border:1px solid #d6dee6}.pg figure{margin:0 0 8px}figcaption{font-size:11px;color:#5f6f7f}
.tb{overflow-x:auto}table{border-collapse:collapse;width:100%}th{background:#06233d;color:#fff;text-align:left}
th,td{padding:6px 10px;border-bottom:1px solid #d6dee6;vertical-align:top}tbody tr:nth-child(even){background:#f4f7f9}
li.w{color:#7a5b00}li.f{color:#a00}ul{margin:6px 0;padding-left:18px;font-size:12px}"""

JS = """document.querySelectorAll('nav input').forEach(i=>i.addEventListener('change',()=>{
const on=[...document.querySelectorAll('nav input:checked')].map(x=>x.value);
document.querySelectorAll('section').forEach(s=>s.hidden=!on.includes(s.dataset.status));
document.querySelectorAll('nav a').forEach(a=>a.hidden=!on.includes(a.dataset.status));}));"""


def main() -> None:
    sections, links, counts = [], [], {}
    for sp in sorted(Path("specs").glob("*.json")):
        status, body = section(sp)
        short = sp.stem.replace("geha-coverage-policy-", "")
        counts[status] = counts.get(status, 0) + 1
        sections.append(body)
        links.append(f'<a href="#{short}" data-status="{status}"><span class="b {status}">{status[0].upper()}</span> {short}</a>')
    boxes = "".join(f'<label><input type="checkbox" value="{k}" checked> {k} ({v})</label>' for k, v in sorted(counts.items()))
    (OUT / "index.html").write_text(
        f'<!doctype html><html><head><meta charset="utf-8"><title>Coverage policy tables</title><style>{CSS}</style></head>'
        f'<body><nav>{boxes}<div>{"".join(links)}</div></nav><main>{"".join(sections)}</main><script>{JS}</script></body></html>')
    print(f"out/index.html: {sum(counts.values())} policies, {counts}")


if __name__ == "__main__":
    main()
