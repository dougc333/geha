"""Build out/index.html: every policy's extracted tables next to the PDF pages they came from.

    python build_index.py        # after run_all.py
"""
import hashlib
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


def table_hash(t: dict) -> str:
    """Fingerprint of the extracted content; an approval is void once this changes."""
    blob = json.dumps({"headers": t["headers"], "rows": t["rows"]}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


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
    approve_all = (f'<span class="ap-all"><span class="cnt" data-policy="{short}"></span>'
                   f'<button class="apall" data-policy="{short}">Approve all tables</button></span>'
                   if res["tables"] else "")
    parts = [f'<section id="{short}" data-status="{status}" data-policy="{short}">'
             f'<h2>{short} <span class="b {status}">{status}</span>{approve_all}</h2>',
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
                     f'<p class="d">{t["table_id"]} &middot; pages {t["pages"]} &middot; {len(t["rows"])} rows '
                     f'<button class="ap" data-key="{short}/{t["table_id"]}" data-hash="{table_hash(t)}" '
                     f'data-status="{status}">Approve</button><span class="stale"></span></p>'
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
button{font:inherit;font-size:12px;padding:3px 10px;border:1px solid #9aa9b8;border-radius:6px;background:#fff;cursor:pointer;margin-left:8px}
button.ap.on{background:#d9f2e3;border-color:#2f9e5b;color:#145a32}.ap-all{float:right;font-size:12px;font-weight:normal}
.cnt{color:#5f6f7f}.stale{color:#a00;font-size:11px;margin-left:8px}nav .tools{float:right}
li.w{color:#7a5b00}li.f{color:#a00}ul{margin:6px 0;padding-left:18px;font-size:12px}"""

JS = """document.querySelectorAll('nav input').forEach(i=>i.addEventListener('change',()=>{
const on=[...document.querySelectorAll('nav input:checked')].map(x=>x.value);
document.querySelectorAll('section').forEach(s=>s.hidden=!on.includes(s.dataset.status));
document.querySelectorAll('nav a').forEach(a=>a.hidden=!on.includes(a.dataset.status));}));"""


APPROVE_JS = """
const KEY='coverage-table-approvals';
let store=JSON.parse(localStorage.getItem(KEY)||'{}');   // key -> {hash, approved_at}
const save=()=>localStorage.setItem(KEY,JSON.stringify(store));
function paint(){
  let ok=0,all=0;const per={};
  document.querySelectorAll('button.ap').forEach(b=>{
    all++;const a=store[b.dataset.key];const p=b.dataset.key.split('/')[0];
    per[p]=per[p]||[0,0];per[p][1]++;
    const valid=a&&a.hash===b.dataset.hash;
    b.classList.toggle('on',!!valid);b.textContent=valid?'Approved \u2713 (undo)':'Approve';
    b.nextElementSibling.textContent=a&&!valid?'approval void: table changed since '+a.approved_at.slice(0,10):'';
    if(valid){ok++;per[p][0]++;}
  });
  document.querySelectorAll('.cnt').forEach(c=>{const x=per[c.dataset.policy]||[0,0];c.textContent=x[0]+'/'+x[1]+' approved';});
  document.getElementById('total').textContent=ok+'/'+all+' tables approved';
}
document.addEventListener('click',e=>{
  const b=e.target.closest('button');if(!b)return;
  if(b.classList.contains('ap')){
    const a=store[b.dataset.key];
    if(a&&a.hash===b.dataset.hash)delete store[b.dataset.key];
    else store[b.dataset.key]={hash:b.dataset.hash,approved_at:new Date().toISOString(),extractor_status:b.dataset.status};
  }else if(b.classList.contains('apall')){
    const bs=[...document.querySelectorAll('button.ap')].filter(x=>x.dataset.key.startsWith(b.dataset.policy+'/'));
    const allOn=bs.every(x=>store[x.dataset.key]&&store[x.dataset.key].hash===x.dataset.hash);
    bs.forEach(x=>{if(allOn)delete store[x.dataset.key];else store[x.dataset.key]={hash:x.dataset.hash,approved_at:new Date().toISOString(),extractor_status:x.dataset.status};});
  }else if(b.id==='export'){
    const rows=Object.entries(store).map(([k,v])=>({policy:k.split('/')[0],table_id:k.split('/')[1],...v}));
    const url=URL.createObjectURL(new Blob([JSON.stringify({exported_at:new Date().toISOString(),approvals:rows},null,2)],{type:'application/json'}));
    Object.assign(document.createElement('a'),{href:url,download:'approvals.json'}).click();return;
  }else if(b.id==='clear'){
    if(!confirm('Remove all approvals stored in this browser?'))return;store={};
  }else return;
  save();paint();
});
document.getElementById('import').addEventListener('change',async e=>{
  const f=e.target.files[0];if(!f)return;
  for(const r of JSON.parse(await f.text()).approvals||[])store[r.policy+'/'+r.table_id]={hash:r.hash,approved_at:r.approved_at,extractor_status:r.extractor_status};
  save();paint();
});
document.querySelector('label.imp').addEventListener('click',()=>document.getElementById('import').click());
paint();
"""


def main() -> None:
    sections, links, counts = [], [], {}
    for sp in sorted(Path("specs").glob("*.json")):
        status, body = section(sp)
        short = sp.stem.replace("geha-coverage-policy-", "")
        counts[status] = counts.get(status, 0) + 1
        sections.append(body)
        links.append(f'<a href="#{short}" data-status="{status}"><span class="b {status}">{status[0].upper()}</span> {short}</a>')
    tools = ('<span class="tools"><span id="total"></span><button id="export">Export approvals</button>'
             '<label class="imp">Import <input id="import" type="file" accept="application/json" hidden></label>'
             '<button id="clear">Clear all</button></span>')
    boxes = tools + "".join(f'<label><input type="checkbox" value="{k}" checked> {k} ({v})</label>' for k, v in sorted(counts.items()))
    (OUT / "index.html").write_text(
        f'<!doctype html><html><head><meta charset="utf-8"><title>Coverage policy tables</title><style>{CSS}</style></head>'
        f'<body><nav>{boxes}<div>{"".join(links)}</div></nav><main>{"".join(sections)}</main><script>{JS}{APPROVE_JS}</script></body></html>')
    print(f"out/index.html: {sum(counts.values())} policies, {counts}")


if __name__ == "__main__":
    main()
