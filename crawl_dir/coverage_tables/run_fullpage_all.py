"""Render full-page HTML for every policy, write draft page specs, report fidelity vs the PDF text layer."""
import json
from pathlib import Path
import harness_fullpage as fp

ROOT = Path("/Users/dc/geha/crawl_dir/runs/coverage-policies")
rows, low = [], []
for sp in sorted(Path("specs").glob("*.json")):
    spec = json.loads(sp.read_text()); doc_id = spec["document_id"]; short = doc_id.replace("geha-coverage-policy-", "")
    pdf = ROOT / spec["source"]
    out, sdir = Path("out-fullpage") / short, Path("specs/fullpage") / doc_id
    out.mkdir(parents=True, exist_ok=True); sdir.mkdir(parents=True, exist_ok=True)
    for page, pno, data in fp.process(pdf):
        doc = fp.render_html(page, pno, data, out / "assets")
        (out / f"page-{pno:03d}.html").write_text(doc)
        if data.get("needs_ocr"):
            rows.append((short, pno, None)); continue
        f = fp.fidelity(page, doc, data)
        rows.append((short, pno, f))
        sdir_p = fp.spec_path(sdir, pno)
        if not sdir_p.exists():
            sdir_p.write_text(json.dumps(fp.spec_for(doc_id, str(pdf), pno, data, doc, page), indent=2, ensure_ascii=False))
        errs = fp.check_page(json.loads(sdir_p.read_text()), page, data, doc)
        if errs:
            low.append((short, pno, errs))
tot = [r for r in rows if r[2]]
print(f"{len(rows)} pages, {len(tot)} rendered, {len(rows)-len(tot)} need OCR")
for short, pno, f in rows:
    if f is None:
        print(f"  OCR  {short} p{pno}")
    elif f["recall"] < 0.995 or f["precision"] < 0.995 or f["order"] < 0.95:
        print(f"  {short} p{pno}: recall {f['recall']:.3f} precision {f['precision']:.3f} order {f['order']:.3f}")
print("spec check failures:", len(low))
for short, pno, errs in low:
    print(" ", short, pno, errs[0][:160])
