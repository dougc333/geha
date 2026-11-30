"""No-LLM harness for fillable GEHA forms (geha_misc). PyMuPDF only.

    python src/harness_form.py run  UMF0007-GEHA.pdf UMF0007-GEHA-SP.pdf   # extract + draft spec if missing + check
    python src/harness_form.py extract UMF0007-GEHA.pdf                    # out/<stem>/fields.json + form.html
    python src/harness_form.py spec-draft UMF0007-GEHA.pdf                 # specs/<stem>.json from this harness's own output
    python src/harness_form.py check UMF0007-GEHA.pdf                      # compare extraction with specs/<stem>.json
    python src/harness_form.py pair UMF0007-GEHA.pdf UMF0007-GEHA-SP.pdf   # English vs Spanish structural match
    python src/harness_form.py all                                         # every PDF here + every -SP pair

What a form is here: a few pages of text plus AcroForm widgets (text boxes, radio buttons, check boxes,
signature fields). Extraction pulls out
  * every widget: type, page, name, rect, visible label (the text beside or above it), radio options
  * the page text in reading order, with each widget placed inline in its row -> form.html
Language never enters the extraction. The English/Spanish pair is compared by structure (field types, order,
row layout), since field names and labels differ between the two files.

Specs are drafts generated from this harness's own output: they catch regressions, they are not ground truth
until a person reviews them (status stays "draft-unreviewed").
"""
import collections
import html
import json
import re
import sys
from pathlib import Path

import pymupdf

BASE = Path(__file__).resolve().parent.parent  # geha_misc/
OUT, SPECS = BASE / "out", BASE / "specs"
ROW_TOL = 6.0       # pt: items whose vertical centres are this close share a row
RECT_TOL = 2.0      # pt: allowed drift of a widget rect against its spec
MIN_RECALL = MIN_PRECISION = 0.99
ES_WORDS = {"el", "la", "de", "y", "para", "que", "su", "los", "las", "con", "por", "del"}
EN_WORDS = {"the", "and", "for", "of", "to", "your", "that", "this", "with", "are", "is"}


# ---------- reading the PDF ----------

GAP = 8.0  # pt: a horizontal gap wider than this splits a text line into separate segments (label | label | ...)
JUNK = re.compile(r"[\x00-\x1f\u2002\u2003\u00a0]")


def clean_word(w: str) -> str:
    return JUNK.sub("", w)


def read_lines(page) -> list[dict]:
    """Text segments: words of one PDF line, split where a wide gap separates side-by-side labels."""
    spans = [(s["bbox"], s["size"], bool(s["flags"] & 16 or "bold" in s["font"].lower()))
             for b in page.get_text("dict")["blocks"] for ln in b.get("lines", []) for s in ln["spans"]
             if s["text"].strip()]

    def style(box):
        cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        hit = next((s for s in spans if s[0][0] <= cx <= s[0][2] and s[0][1] <= cy <= s[0][3]), None)
        return (round(hit[1], 1), hit[2]) if hit else (round(box[3] - box[1], 1), False)

    by_line: dict[tuple, list] = collections.defaultdict(list)
    for w in page.get_text("words"):
        if clean_word(w[4]):
            by_line[(w[5], w[6])].append(w)
    out = []
    for words in by_line.values():
        words.sort(key=lambda w: w[7])
        seg = [words[0]]
        for w in words[1:] + [None]:
            if w is not None and w[0] - seg[-1][2] <= GAP:
                seg.append(w)
                continue
            box = [min(x[0] for x in seg), min(x[1] for x in seg), max(x[2] for x in seg), max(x[3] for x in seg)]
            size, bold = style(box)
            out.append(dict(text=" ".join(clean_word(x[4]) for x in seg), bbox=box, size=size, bold=bold))
            seg = [w] if w is not None else []
    return out


def read_widgets(page) -> list[dict]:
    return [dict(type=w.field_type_string, name=w.field_name or "", rect=[round(x, 1) for x in w.rect],
                 tooltip=w.field_label or "") for w in page.widgets() or []]


def v_overlap(a, b) -> float:
    return min(a[3], b[3]) - max(a[1], b[1])


def cluster_rows(items: list[dict], key=lambda i: i["bbox"]) -> list[list[dict]]:
    """Group items into visual rows by vertical centre, each row sorted left to right."""
    rows: list[list[dict]] = []
    for it in sorted(items, key=lambda i: (key(i)[1] + key(i)[3]) / 2):
        cy = (key(it)[1] + key(it)[3]) / 2
        if rows and cy - sum((key(i)[1] + key(i)[3]) / 2 for i in rows[-1]) / len(rows[-1]) <= ROW_TOL:
            rows[-1].append(it)
        else:
            rows.append([it])
    return [sorted(r, key=lambda i: key(i)[0]) for r in rows]


# ---------- labelling ----------

def short(text: str, n: int = 4) -> bool:
    return len(text.split()) <= n


def option_label(w, lines):
    """Text right beside a radio/checkbox (preferring right), short and close."""
    best = None
    for ln in lines:
        if v_overlap(ln["bbox"], w["rect"]) < 0.5 * min(ln["bbox"][3] - ln["bbox"][1], w["rect"][3] - w["rect"][1]):
            continue
        right = ln["bbox"][0] - w["rect"][2]
        left = w["rect"][0] - ln["bbox"][2]
        gap, side = (right, 0) if right >= -2 else (left, 1) if left >= -2 else (None, 0)
        if gap is None or gap > 45 or not short(ln["text"]):
            continue
        if best is None or (gap, side) < best[0]:
            best = ((gap, side), ln)
    return best[1] if best else None


def left_label(w, lines, skip):
    r = w["rect"]
    cands = [ln for ln in lines if id(ln) not in skip and v_overlap(ln["bbox"], r) >= 0.5 * min(
        ln["bbox"][3] - ln["bbox"][1], r[3] - r[1]) and ln["bbox"][2] <= r[0] + 3]
    if cands:
        return max(cands, key=lambda ln: ln["bbox"][2])["text"]
    above = [ln for ln in lines if id(ln) not in skip and r[1] - 28 <= ln["bbox"][3] <= r[1] + 3
             and ln["bbox"][0] <= r[2] and ln["bbox"][2] >= r[0]]
    return max(above, key=lambda ln: ln["bbox"][3])["text"] if above else ""


def base_name(name: str) -> str:
    return re.sub(r"_\d+$", "", name)


def logical_fields(page_no: int, lines, widgets) -> tuple[list[dict], list[list[dict]]]:
    """Group radio buttons by name; label every field; order fields row by row, left to right."""
    skip: set[int] = set()
    opts: dict[int, str] = {}
    for i, w in enumerate(widgets):
        if w["type"] in ("RadioButton", "CheckBox"):
            ln = option_label(w, lines)
            if ln:
                opts[i] = ln["text"]
                skip.add(id(ln))
    fields: dict[tuple, dict] = {}
    for i, w in enumerate(widgets):
        key = (w["type"], w["name"]) if w["type"] == "RadioButton" else (w["type"], w["name"], i)
        f = fields.setdefault(key, dict(page=page_no, type=w["type"], name=w["name"], group=base_name(w["name"]),
                                        tooltip=w["tooltip"], rects=[], options=[], _w=w))
        f["rects"].append(w["rect"])
        if w["type"] in ("RadioButton", "CheckBox") and i in opts:
            f["options"].append(opts[i])
    out = list(fields.values())
    for f in out:
        f["rect"] = min(f["rects"], key=lambda r: (r[1], r[0]))
        f["label"] = left_label(f["_w"] | {"rect": f["rect"]}, lines, skip)
    rows = cluster_rows(out, key=lambda f: f["rect"])
    first_label: dict[str, str] = {}
    ordered = []
    for r_i, row in enumerate(rows):
        for f in row:
            f["row"] = r_i
            if f["group"] in first_label and f["type"] == "Text":
                f["label"] = first_label[f["group"]]       # date/phone parts inherit the first part's label
                f["part"] = True
            else:
                first_label.setdefault(f["group"], f["label"])
            ordered.append(f)
    return ordered, rows


# ---------- HTML ----------

def language(text: str) -> str:
    words = re.findall(r"[a-záéíóúñ]+", text.lower())
    es, en = sum(w in ES_WORDS for w in words), sum(w in EN_WORDS for w in words)
    return "es" if es > en else "en"


def inp(w: dict, field: dict) -> str:
    x0, y0, x1, y1 = w["rect"]
    nm, t = html.escape(field["name"], quote=True), w["type"]
    if t == "Text":
        return f'<input type="text" data-field="{nm}" style="width:{max(x1 - x0, 24):.0f}px">'
    if t == "RadioButton":
        return f'<input type="radio" name="{nm}" data-field="{nm}">'
    if t == "CheckBox":
        return f'<input type="checkbox" data-field="{nm}">'
    return f'<span class="sig" data-field="{nm}" style="width:{x1 - x0:.0f}px">signature</span>'


def render_html(title: str, lang: str, pages: list[dict]) -> str:
    body = collections.Counter()
    for pg in pages:
        for ln in pg["lines"]:
            body[ln["size"]] += len(ln["text"])
    body_size = body.most_common(1)[0][0] if body else 10
    parts, first = [], True
    for pg in pages:
        items = [dict(kind="t", bbox=ln["bbox"], ln=ln) for ln in pg["lines"]] + \
                [dict(kind="w", bbox=w["rect"], w=w, f=w["field"]) for w in pg["widgets"]]
        parts.append(f'<section data-page="{pg["page"]}"><h4 class="pg">Page {pg["page"]}</h4>')
        for row in cluster_rows(items):
            has_w = any(i["kind"] == "w" for i in row)
            cells = []
            for i in row:
                if i["kind"] == "w":
                    cells.append(inp(i["w"], i["f"]))
                else:
                    t = html.escape(i["ln"]["text"])
                    cells.append(f"<b>{t}</b>" if i["ln"]["bold"] and has_w else t)
            ln = row[0].get("ln")
            if not has_w and len(row) == 1 and ln:
                if ln["size"] >= 1.3 * body_size:
                    tag = "h1" if first else "h2"
                    first = False
                    parts.append(f"<{tag}>{cells[0]}</{tag}>")
                    continue
                if ln["bold"] and ln["size"] >= 1.05 * body_size and short(ln["text"], 8):
                    parts.append(f"<h3>{cells[0]}</h3>")
                    continue
            parts.append(f'<div class="row{" has-field" if has_w else ""}">{" ".join(cells)}</div>')
        parts.append("</section>")
    css = ("body{font:14px/1.5 Calibri,-apple-system,sans-serif;max-width:820px;margin:24px auto;color:#071f36}"
           "h1{font:700 1.6rem Georgia,serif}h2{font-size:1.2rem}h3{font-size:1rem;margin:1em 0 .2em}"
           ".pg{color:#5f6f7f;font-weight:normal;font-size:.75rem;border-top:1px solid #d6dee6;padding-top:8px}"
           ".row{margin:.25em 0}.has-field{display:flex;gap:8px;align-items:center;flex-wrap:wrap}"
           "input[type=text]{border:1px solid #9aa9b8;border-radius:3px;height:20px}"
           ".sig{display:inline-block;border-bottom:1px solid #071f36;color:#9aa9b8;font-size:.75rem}")
    return (f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><title>{html.escape(title)}</title>'
            f'<style>{css}</style></head><body>{"".join(parts)}</body></html>')


# ---------- extraction ----------

def extract(pdf_path: Path) -> dict:
    pages, fields = [], []
    with pymupdf.open(pdf_path) as d:
        for p in d:
            lines, widgets = read_lines(p), read_widgets(p)
            fs, rows = logical_fields(p.number + 1, lines, widgets)
            by_name = {(f["type"], f["name"]): f for f in fs}
            for w in widgets:
                w["field"] = by_name.get((w["type"], w["name"])) or next(
                    f for f in fs if f["rect"] == w["rect"] and f["type"] == w["type"])
            pages.append(dict(page=p.number + 1, lines=lines, widgets=widgets,
                              words=[c for w in p.get_text("words") if (c := clean_word(w[4]))],
                              row_sizes=[len(r) for r in rows]))
            fields += fs
        text = " ".join(l["text"] for pg in pages for l in pg["lines"])
        meta = d.metadata
    lang = language(text)
    doc = render_html(pdf_path.stem, lang, pages)
    clean = [{k: v for k, v in f.items() if k not in ("_w", "rects")} | {"n_widgets": len(f["rects"])} for f in fields]
    return dict(source=pdf_path.name, language=lang, producer=meta.get("producer"), pages=len(pages),
                fields=clean, row_layout=[pg["row_sizes"] for pg in pages], html=doc,
                page_words=[pg["words"] for pg in pages])


def write_outputs(res: dict) -> Path:
    stem = Path(res["source"]).stem
    d = OUT / stem
    d.mkdir(parents=True, exist_ok=True)
    (d / "form.html").write_text(res["html"])
    slim = {k: v for k, v in res.items() if k not in ("html", "page_words")}
    (d / "fields.json").write_text(json.dumps(slim, indent=1, ensure_ascii=False))
    return d


# ---------- fidelity ----------

def html_words(doc: str) -> list[str]:
    body = re.sub(r"<h4 class=\"pg\">.*?</h4>", " ", doc)
    body = re.sub(r"<head>.*?</head>|<span class=\"sig\"[^>]*>.*?</span>", " ", body, flags=re.S)
    return [c for w in html.unescape(re.sub(r"<[^>]+>", " ", body)).split() if (c := clean_word(w))]


def fidelity(res: dict) -> dict:
    pdf = collections.Counter(w for ws in res["page_words"] for w in ws)
    got = collections.Counter(html_words(res["html"]))
    hit = sum((pdf & got).values())
    return dict(recall=hit / max(sum(pdf.values()), 1), precision=hit / max(sum(got.values()), 1))


# ---------- spec + check ----------

SPEC_KEYS = ("page", "type", "name", "label", "options")


def spec_path(pdf: Path) -> Path:
    return SPECS / f"{pdf.stem}.json"


def spec_draft(res: dict) -> dict:
    return dict(document_id=Path(res["source"]).stem, source=res["source"], language=res["language"],
                status="draft-unreviewed", pages=res["pages"], min_word_recall=MIN_RECALL,
                min_word_precision=MIN_PRECISION, row_layout=res["row_layout"], waivers=[],
                fields=[{k: f[k] for k in SPEC_KEYS} | {"rect": f["rect"]} for f in res["fields"]])


def check(res: dict, spec: dict) -> list[str]:
    errs = []
    if res["pages"] != spec["pages"]:
        errs.append(f"page count {res['pages']} != spec {spec['pages']}")
    got, want = res["fields"], spec["fields"]
    if len(got) != len(want):
        errs.append(f"field count {len(got)} != spec {len(want)}")
    for i, (g, w) in enumerate(zip(got, want)):
        for k in SPEC_KEYS:
            if g[k] != w[k]:
                errs.append(f"field {i} ({w['name'][:30]}): {k} {g[k]!r} != spec {w[k]!r}")
        if any(abs(a - b) > RECT_TOL for a, b in zip(g["rect"], w["rect"])):
            errs.append(f"field {i} ({w['name'][:30]}): rect moved {g['rect']} vs {w['rect']}")
        if not g["label"] and not g["options"]:
            errs.append(f"WARN: field {i} ({g['name'][:30]}): no visible label")
    if res["row_layout"] != spec.get("row_layout", res["row_layout"]):
        errs.append("row layout (fields per visual row) differs from spec")
    n_html = len(re.findall(r"data-field=", res["html"]))
    n_w = sum(f["n_widgets"] for f in got)
    if n_html != n_w:
        errs.append(f"{n_w} widgets in PDF but {n_html} inputs in HTML")
    fid = fidelity(res)
    if fid["recall"] < spec["min_word_recall"]:
        errs.append(f"word recall {fid['recall']:.3f} < {spec['min_word_recall']}")
    if fid["precision"] < spec["min_word_precision"]:
        errs.append(f"word precision {fid['precision']:.3f} < {spec['min_word_precision']}")
    out = []
    for e in errs:
        reason = next((w["reason"] for w in spec.get("waivers", []) if w["match"] in e), None)
        out.append(f"WAIVED: {e} [{reason}]" if reason else e)
    return out


# ---------- English / Spanish pairing ----------

def is_hard(e: str) -> bool:
    """WAIVED / WARN / INFO lines are reported but do not fail a run."""
    return not e.startswith(("WAIVED", "WARN", "INFO"))


def pair_check(a: dict, b: dict) -> list[str]:
    """English vs Spanish. Per page, the multiset of (type, options) must match; order and row grouping may differ
    because Spanish text wraps differently (reported as INFO). Words, names and labels are allowed to differ."""
    errs = []
    if a["pages"] != b["pages"]:
        errs.append(f"page count {a['pages']} (en) vs {b['pages']} (es)")
    sig = lambda r, p: collections.Counter((f["type"], max(len(f["options"]), f["n_widgets"]))
                                           for f in r["fields"] if f["page"] == p)
    for p in range(1, min(a["pages"], b["pages"]) + 1):
        ca, cb = sig(a, p), sig(b, p)
        if ca != cb:
            errs.append(f"page {p}: only in en {dict(ca - cb)}; only in es {dict(cb - ca)}  (type, options/widgets)")
    na, nb = sum(f["n_widgets"] for f in a["fields"]), sum(f["n_widgets"] for f in b["fields"])
    if na != nb and not errs:
        errs.append(f"widget count {na} (en) vs {nb} (es)")
    if not errs:
        ord_a = [(f["page"], f["type"], max(len(f["options"]), f["n_widgets"])) for f in a["fields"]]
        ord_b = [(f["page"], f["type"], max(len(f["options"]), f["n_widgets"])) for f in b["fields"]]
        if ord_a != ord_b:
            errs.append("INFO: same fields per page, but reading order differs (Spanish rows wrap differently)")
        elif a["row_layout"] != b["row_layout"]:
            errs.append("INFO: same fields and order, fields-per-visual-row grouping differs")
    return errs


# ---------- CLI ----------

def resolve(arg: str) -> Path:
    p = Path(arg)
    return p if p.exists() else BASE / arg


def cmd_run(args: list[str], pair: bool = True) -> int:
    results, bad = [], 0
    for a in args:
        pdf = resolve(a)
        res = extract(pdf)
        d = write_outputs(res)
        SPECS.mkdir(exist_ok=True)
        if not spec_path(pdf).exists():
            spec_path(pdf).write_text(json.dumps(spec_draft(res), indent=1, ensure_ascii=False))
            print(f"  wrote draft spec {spec_path(pdf).relative_to(BASE)}")
        errs = check(res, json.loads(spec_path(pdf).read_text()))
        hard = [e for e in errs if is_hard(e)]
        fid = fidelity(res)
        n_w = sum(f["n_widgets"] for f in res["fields"])
        print(f"{'PASS' if not hard else 'FAIL'}  {pdf.name}  [{res['language']}] {res['pages']}p, "
              f"{len(res['fields'])} fields ({n_w} widgets), recall {fid['recall']:.3f} precision {fid['precision']:.3f}"
              f"  -> {d.relative_to(BASE)}/form.html")
        for e in errs:
            print("      ", e)
        bad += bool(hard)
        results.append(res)
    if pair and len(results) == 2:
        print("\npair check (en vs es):")
        errs = pair_check(*sorted(results, key=lambda r: r["language"] != "en"))
        print("  structure matches" if not errs else "\n".join("  " + e for e in errs))
        bad += any(is_hard(e) for e in errs)
    return 1 if bad else 0


def main() -> int:
    cmd, args = (sys.argv[1], sys.argv[2:]) if len(sys.argv) > 1 else ("", [])
    if cmd == "run":
        return cmd_run(args)
    if cmd == "all":
        pdfs = sorted(p.name for p in BASE.glob("*.pdf"))
        bad = cmd_run(pdfs, pair=False)
        by = {p: extract(BASE / p) for p in pdfs}
        print("\npairs (en vs es):")
        for sp in (p for p in pdfs if p.endswith("-SP.pdf")):
            errs = pair_check(by[sp.replace("-SP.pdf", ".pdf")], by[sp])
            print(f"  {'OK  ' if not errs else 'INFO' if not any(is_hard(e) for e in errs) else 'DIFF'} {sp}")
            for e in errs:
                print("        ", e[:230])
            bad += any(is_hard(e) for e in errs)
        return 1 if bad else 0
    if cmd == "extract":
        res = extract(resolve(args[0]))
        print(write_outputs(res))
        return 0
    if cmd == "spec-draft":
        pdf = resolve(args[0])
        SPECS.mkdir(exist_ok=True)
        spec_path(pdf).write_text(json.dumps(spec_draft(extract(pdf)), indent=1, ensure_ascii=False))
        print(spec_path(pdf))
        return 0
    if cmd == "check":
        pdf = resolve(args[0])
        errs = check(extract(pdf), json.loads(spec_path(pdf).read_text()))
        print("\n".join(errs) or "PASS")
        return 1 if [e for e in errs if is_hard(e)] else 0
    if cmd == "pair":
        errs = pair_check(extract(resolve(args[0])), extract(resolve(args[1])))
        print("\n".join(errs) or "structure matches")
        return 1 if any(is_hard(e) for e in errs) else 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
