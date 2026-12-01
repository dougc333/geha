"""Group coverage-policy PDFs by how alike they are, to decide which can share one harness + spec template.

    python group_policies.py            # print groups
    python group_policies.py --json     # also write out/groups.json

Signals (all from the PDF itself, no LLM):
  producer family   how the PDF was made (Acrobat / Print-to-PDF / PDFium / Word) -> drives fonts, glyphs, link layout
  text layer        pages with no text need OCR and cannot use this harness
  table signature   the header sets of the extracted tables (e.g. a 3-col drug table, a 5-col preference table)
  harness result    pass / waived / skip from checking the policy's spec
Group key = (producer family, text layer yes/no, table signature). Fonts, page counts and sizes are shown for context.
"""
import collections
import json
import re
import sys
from pathlib import Path

import pymupdf

import harness

ROOT = Path("/Users/dc/geha/crawl_dir/runs/coverage-policies")
FAMILIES = [("Adobe", "acrobat"), ("Print To PDF", "print-to-pdf"), ("PDFium", "pdfium"), ("Word", "word")]


def family(meta: dict) -> str:
    p = (meta.get("producer") or "") + " " + (meta.get("creator") or "")
    return next((name for key, name in FAMILIES if key.lower() in p.lower()), "other")


def norm_header(h: list[str]) -> str:
    """Header signature that ignores PDF text glitches like 'HCPC S' / 'Requi res' and column order."""
    return "|".join(sorted(re.sub(r"\W", "", c).lower() for c in h))


def table_kind(headers: list[str]) -> str:
    n = norm_header(headers)
    return "drug-3col" if n.count("|") == 2 and "hcpcscode" in n.replace("hcpcs", "hcpcscode") else f"{len(headers)}col"


def fingerprint(spec_path: Path) -> dict:
    spec = json.loads(spec_path.read_text())
    short = spec["document_id"].replace("geha-coverage-policy-", "")
    pdf = ROOT / spec["source"]
    with pymupdf.open(pdf) as d:
        fam, pages = family(d.metadata), len(d)
        fonts = collections.Counter()
        for p in d:
            for b in p.get_text("dict")["blocks"]:
                for ln in b.get("lines", []):
                    for s in ln["spans"]:
                        fonts[s["font"].split("+")[-1]] += len(s["text"])
        words = sum(len(p.get_text().split()) for p in d)
    res = harness.extract_tables(pdf)
    errs = [e for e in harness.check(res, spec) if "informational" not in e]
    status = ("skip" if errs and errs[0].startswith("SKIP") else
              "waived" if errs and all(e.startswith("WAIVED") for e in errs) else "fail" if errs else "pass")
    sig = sorted({table_kind(t["headers"]) + ("+pref" if "preference" in norm_header(t["headers"]) else "")
                  for t in res["tables"]})
    return dict(policy=short, family=fam, pages=pages, words=words, font=fonts.most_common(1)[0][0] if fonts else "",
                text_layer=not res["needs_ocr_pages"], ocr_pages=len(res["needs_ocr_pages"]),
                tables=len(res["tables"]), signature="+".join(sig) or "none", status=status)


def main() -> None:
    fps = [fingerprint(p) for p in sorted(Path("specs").glob("*.json"))]
    groups = collections.defaultdict(list)
    for f in fps:
        key = (f["family"], "text" if f["text_layer"] else "NO-TEXT", f["signature"])
        groups[key].append(f)
    print(f"{len(fps)} policies, {len(groups)} groups\n")
    out = []
    for i, (key, items) in enumerate(sorted(groups.items(), key=lambda kv: -len(kv[1])), 1):
        st = collections.Counter(x["status"] for x in items)
        fonts = collections.Counter(x["font"] for x in items).most_common(2)
        pages = sorted({x["pages"] for x in items})
        print(f"G{i}  producer={key[0]}  layer={key[1]}  tables={key[2]}  n={len(items)}")
        print(f"    harness: {dict(st)}   pages={pages}   fonts={fonts}")
        print(f"    {', '.join(x['policy'] for x in items)}\n")
        out.append(dict(group=f"G{i}", producer=key[0], layer=key[1], tables=key[2], policies=[x["policy"] for x in items],
                        status=dict(st)))
    print("Suggested use: one spec template + harness settings per group; start with the largest all-pass group,")
    print("treat NO-TEXT groups as an OCR path, and watch groups with waived/fail as the ones needing rule changes.")
    if "--json" in sys.argv:
        Path("out").mkdir(exist_ok=True)
        Path("out/groups.json").write_text(json.dumps(dict(groups=out, policies=fps), indent=2))
        print("wrote out/groups.json")


if __name__ == "__main__":
    main()
