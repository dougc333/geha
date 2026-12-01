"""Build out/fullpage_approval.html: each PDF page (left) next to its generated HTML (right), with an approval button.

    python build_fullpage_review.py        # renders every page, then writes the review page

Approvals live in browser localStorage, keyed by policy/page and bound to a hash of the page's HTML
(an approval is void once the generated HTML changes). Export/Import move them as approvals JSON.
"""
import hashlib
import html
import json
import re
from pathlib import Path

import pymupdf

import harness_fullpage as fp

ROOT = Path("/Users/dc/geha/crawl_dir/runs/coverage-policies")
OUT = Path("out")
HTML_DIR = Path("out-fullpage")
ZOOM = 1.2

# Generated-page styles, scoped so they cannot leak into the review UI.
PAGE_CSS = """.fp{font:15px/1.5 Calibri,-apple-system,"Segoe UI",sans-serif;color:#071f36;padding:20px 28px;background:#fff;border:1px solid #d6dee6;border-radius:8px}
.fp h1{font:700 1.8rem/1.15 Georgia,serif;margin:0 0 .6em}.fp h2{font-size:1.3rem;margin:1.1em 0 .4em}.fp h3{font-size:1.05rem;margin:1em 0 .3em}
.fp p{margin:.5em 0}.fp ul,.fp ol{margin:.4em 0;padding-left:1.4em}.fp li{margin:.25em 0}.fp img{max-width:100%}
.fp table{border-collapse:collapse;width:100%;margin:.8em 0;font-size:.92em}.fp th{background:#06233d;color:#fff;text-align:left}
.fp th,.fp td{padding:6px 10px;border-bottom:1px solid #d6dee6;vertical-align:top}.fp tbody tr:nth-child(even){background:#f4f7f9}
.fp .cont{font-size:.8em;color:#5f6f7f}.fp footer{margin-top:1.5em;padding-top:.5em;border-top:1px solid #d6dee6;color:#5f6f7f;font-size:.8em}"""

CSS = """body{font:14px -apple-system,"Segoe UI",sans-serif;margin:0;color:#071f36;background:#f4f7f9}
nav{position:sticky;top:0;background:#fff;border-bottom:1px solid #d6dee6;padding:10px 20px;z-index:5}
nav a{display:inline-block;margin:2px 4px;text-decoration:none;color:#071f36;font-size:12px}nav label{margin-right:12px}
nav .tools{float:right}main{padding:20px;max-width:1900px;margin:auto}
section.pg{background:#fff;border:1px solid #d6dee6;border-radius:10px;padding:14px 18px;margin-bottom:26px}
section.pg h2{margin:0 0 8px;font-size:15px;display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.b{font-size:11px;padding:2px 8px;border-radius:10px;font-weight:normal}.pass{background:#d9f2e3}.fail{background:#ffd9d9}.ocr{background:#e4e7eb}
.m{color:#5f6f7f;font-size:12px;font-weight:normal}.cols{display:grid;grid-template-columns:1fr 1fr;gap:18px;align-items:start}
.cols>.l img{width:100%;border:1px solid #d6dee6;display:block}.errs{color:#a00;font-size:12px;margin:4px 0 8px;padding-left:18px}
button{font:inherit;font-size:12px;padding:3px 10px;border:1px solid #9aa9b8;border-radius:6px;background:#fff;cursor:pointer;margin-left:8px}
button.ap.on{background:#d9f2e3;border-color:#2f9e5b;color:#145a32}.stale{color:#a00;font-size:11px}.push{margin-left:auto}
h2[id]{scroll-margin-top:90px}.noh{padding:40px;color:#5f6f7f;border:1px dashed #9aa9b8;border-radius:8px;text-align:center}"""

JS = """
const KEY='coverage-fullpage-approvals';
let store=JSON.parse(localStorage.getItem(KEY)||'{}');          // key -> {hash, approved_at, spec_status}
const save=()=>localStorage.setItem(KEY,JSON.stringify(store));
const valid=b=>{const a=store[b.dataset.key];return a&&a.hash===b.dataset.hash;};
function paint(){
  let ok=0,all=0;const per={};
  document.querySelectorAll('button.ap').forEach(b=>{
    all++;const a=store[b.dataset.key],p=b.dataset.key.split('/')[0];per[p]=per[p]||[0,0];per[p][1]++;
    const v=valid(b);b.classList.toggle('on',v);b.textContent=v?'Approved \\u2713 (undo)':'Approve page';
    b.parentElement.querySelector('.stale').textContent=a&&!v?'approval void: page changed since '+a.approved_at.slice(0,10):'';
    if(v){ok++;per[p][0]++;}
  });
  document.querySelectorAll('.cnt').forEach(c=>{const x=per[c.dataset.policy]||[0,0];c.textContent=x[0]+'/'+x[1];});
  document.getElementById('total').textContent=ok+'/'+all+' pages approved';
  const want=[...document.querySelectorAll('nav input:checked')].map(x=>x.value);
  document.querySelectorAll('section.pg').forEach(s=>{
    const b=s.querySelector('button.ap');const st=!b?'ocr':valid(b)?'approved':'pending';s.hidden=!want.includes(st);});
}
const stamp=b=>({hash:b.dataset.hash,approved_at:new Date().toISOString(),spec_status:b.dataset.spec});
document.addEventListener('click',e=>{
  const b=e.target.closest('button');if(!b)return;
  if(b.classList.contains('ap')){valid(b)?delete store[b.dataset.key]:store[b.dataset.key]=stamp(b);}
  else if(b.classList.contains('apall')){
    const bs=[...document.querySelectorAll('button.ap')].filter(x=>x.dataset.key.startsWith(b.dataset.policy+'/'));
    const on=bs.every(valid);bs.forEach(x=>on?delete store[x.dataset.key]:store[x.dataset.key]=stamp(x));
  }else if(b.id==='export'){
    const rows=Object.entries(store).map(([k,v])=>({policy:k.split('/')[0],page:+k.split('/')[1],...v}));
    const url=URL.createObjectURL(new Blob([JSON.stringify({exported_at:new Date().toISOString(),approvals:rows},null,2)],{type:'application/json'}));
    Object.assign(document.createElement('a'),{href:url,download:'fullpage-approvals.json'}).click();return;
  }else if(b.id==='clear'){if(!confirm('Remove all page approvals stored in this browser?'))return;store={};}
  else return;
  save();paint();
});
document.getElementById('import').addEventListener('change',async e=>{
  const f=e.target.files[0];if(!f)return;
  for(const r of JSON.parse(await f.text()).approvals||[])store[r.policy+'/'+r.page]={hash:r.hash,approved_at:r.approved_at,spec_status:r.spec_status};
  save();paint();
});
document.querySelector('label.imp').addEventListener('click',()=>document.getElementById('import').click());
document.querySelectorAll('nav input').forEach(i=>i.addEventListener('change',paint));
paint();
"""


def article(doc: str, rel_assets: str) -> str:
    """Inner <article> of a generated page, with image paths made relative to out/."""
    m = re.search(r"<article[^>]*>(.*)</article>", doc, re.S)
    return re.sub(r'src="assets/', f'src="{rel_assets}/', m.group(1))


def main() -> None:
    OUT.mkdir(exist_ok=True)
    sections, links, counts = [], [], {"pass": 0, "fail": 0, "ocr": 0}
    for sp in sorted(Path("specs").glob("*.json")):
        spec = json.loads(sp.read_text())
        doc_id = spec["document_id"]
        short = doc_id.replace("geha-coverage-policy-", "")
        pdf = ROOT / spec["source"]
        page_dir, hdir = OUT / "fullpage_review" / short, HTML_DIR / short
        page_dir.mkdir(parents=True, exist_ok=True)
        hdir.mkdir(parents=True, exist_ok=True)
        pspec_dir = Path("specs/fullpage") / doc_id
        parts = [f'<h2 style="margin:24px 0 10px" id="{short}">{short}'
                 f'<span class="m">&nbsp;<span class="cnt" data-policy="{short}"></span> approved</span>'
                 f'<button class="apall push" data-policy="{short}">Approve all pages</button></h2>']
        links.append(f'<a href="#{short}">{short}</a>')
        with pymupdf.open(pdf) as raw:
            for pno, page in enumerate(raw, 1):
                page.get_pixmap(matrix=pymupdf.Matrix(ZOOM, ZOOM), alpha=False).save(page_dir / f"page-{pno}.png")
        for page, pno, data in fp.process(pdf):
            img = f'<img loading="lazy" src="fullpage_review/{short}/page-{pno}.png" alt="PDF page {pno}">'
            if data.get("needs_ocr"):
                counts["ocr"] += 1
                parts.append(f'<section class="pg" data-status="ocr"><h2>page {pno} <span class="b ocr">needs OCR</span></h2>'
                             f'<div class="cols"><div class="l">{img}</div><div class="noh">No text layer in this PDF page, '
                             f"so no HTML was generated.</div></div></section>")
                continue
            doc = fp.render_html(page, pno, data, hdir / "assets")
            (hdir / f"page-{pno:03d}.html").write_text(doc)
            body = article(doc, f"../{HTML_DIR.name}/{short}/assets")
            h = hashlib.sha256(re.sub(r"\s+", " ", body).encode()).hexdigest()[:16]
            f = fp.fidelity(page, doc, data)
            sp_path = fp.spec_path(pspec_dir, pno)
            errs = fp.check_page(json.loads(sp_path.read_text()), page, data, doc) if sp_path.exists() else ["no page spec"]
            status = "fail" if errs else "pass"
            counts[status] += 1
            err_html = "<ul class='errs'>" + "".join(f"<li>{html.escape(e[:240])}</li>" for e in errs) + "</ul>" if errs else ""
            parts.append(
                f'<section class="pg" data-status="{status}"><h2>page {pno} <span class="b {status}">spec {status}</span>'
                f'<span class="m">recall {f["recall"]:.3f} &middot; precision {f["precision"]:.3f} &middot; {len(data["blocks"])} blocks</span>'
                f'<span class="push"><button class="ap" data-key="{short}/{pno}" data-hash="{h}" data-spec="{status}">Approve page</button>'
                f'<span class="stale"></span></span></h2>{err_html}'
                f'<div class="cols"><div class="l">{img}</div><div class="fp">{body}</div></div></section>')
        sections.append("\n".join(parts))
    nav = ('<span class="tools"><span id="total"></span><button id="export">Export approvals</button>'
           '<label class="imp"><button type="button">Import</button><input id="import" type="file" accept="application/json" hidden></label>'
           '<button id="clear">Clear all</button></span>'
           + "".join(f'<label><input type="checkbox" value="{v}" checked> {v}</label>' for v in ("pending", "approved", "ocr"))
           + f'<div>{"".join(links)}</div>')
    (OUT / "fullpage_approval.html").write_text(
        f'<!doctype html><html><head><meta charset="utf-8"><title>Full-page review</title><style>{CSS}{PAGE_CSS}</style></head>'
        f'<body><nav>{nav}</nav><main>{"".join(sections)}</main><script>{JS}</script></body></html>')
    print(f"out/fullpage_approval.html: {sum(counts.values())} pages {counts}")


if __name__ == "__main__":
    main()
