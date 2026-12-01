#!/usr/bin/env python3
"""Score a bench.py run with automatic checks (no model judge, so no extra cost or bias).

  python3 score.py --run-id r1     -> results/r1/scores.csv and results/r1/report.md

Per page and model:
  word_recall / word_precision   HTML words vs the PDF text layer (pages with a text layer only)
  num_recall / num_precision     numeric tokens (values, percents) vs the text layer
  consensus_recall / precision   numeric tokens vs tokens most models agree on (pages with no or partial
                                 text layer, where there is no ground truth: agreement, not correctness)
  render_sim                     weak layout signal: rendered HTML vs page image; compare models, not absolutes
  quality                        mean of the four reference metrics, or of the two consensus metrics
"""

from __future__ import annotations

import argparse
import csv
import html as htmllib
import json
import math
import re
import statistics
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORD = re.compile(r"[a-z0-9]+")
NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?%?")
UNSAFE = re.compile(r"<\s*(script|iframe|object|embed|form)\b|\bon\w+\s*=", re.I)


def extract_html(text: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S | re.I).strip()
    text = re.sub(r"^```(?:html)?\s*|\s*```$", "", text, flags=re.I).strip()
    match = re.search(r"<!doctype html|<html", text, re.I)
    return text[match.start():] if match else text


def html_complete(text: str) -> bool:
    low = text.lower()
    return "<html" in low and "</html>" in low


def visible_text(html: str) -> str:
    html = re.sub(r"<(style|script)\b[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
    return htmllib.unescape(re.sub(r"<[^>]+>", " ", html))


def words(text: str) -> Counter:
    return Counter(WORD.findall(text.lower()))


def numbers(text: str) -> Counter:
    return Counter(t.rstrip(",") for t in NUMBER.findall(text))


def overlap(a: Counter, b: Counter) -> float:
    """Multiset overlap size."""
    return float(sum(min(n, b[k]) for k, n in a.items()))


def ratio(num: float, den: float):
    return None if den == 0 else num / den


class _Tables(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tables = self.rows = self.cells = 0

    def handle_starttag(self, tag, attrs):
        self.tables += tag == "table"
        self.rows += tag == "tr"
        self.cells += tag in ("td", "th")


def table_stats(html: str) -> dict:
    p = _Tables()
    p.feed(html)
    return {"tables": p.tables, "rows": p.rows, "cells": p.cells}


# ---- table structure -------------------------------------------------------------------------------------
def _int(value) -> int:
    try:
        return max(1, int(str(value).strip()))
    except (TypeError, ValueError):
        return 1


def norm_cell(text: str) -> str:
    return re.sub(r"\s+", " ", htmllib.unescape(text or "")).strip().lower()


def _expand(rows: list[list[dict]]) -> list[list[str]]:
    """Rows of cells with rowspan/colspan -> rectangular grid; a merged cell's text sits in its top-left slot."""
    placed: dict[tuple[int, int], str] = {}
    taken: set[tuple[int, int]] = set()
    for r, row in enumerate(rows):
        c = 0
        for cell in row:
            while (r, c) in taken:
                c += 1
            placed[(r, c)] = norm_cell("".join(cell["text"]))
            for dr in range(cell["rs"]):
                for dc in range(cell["cs"]):
                    taken.add((r + dr, c + dc))
            c += cell["cs"]
    height = max((r for r, _ in taken), default=-1) + 1
    width = max((c for _, c in taken), default=-1) + 1
    return [[placed.get((r, c), "") for c in range(width)] for r in range(height)]


class _Grids(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tables: list[list[list[str]]] = []
        self.stack: list[dict] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "table":
            self.stack.append({"rows": [], "row": None, "cell": None})
            return
        if not self.stack:
            return
        t = self.stack[-1]
        if tag == "tr":
            t["row"] = []
            t["rows"].append(t["row"])
        elif tag in ("td", "th"):
            if t["row"] is None:
                t["row"] = []
                t["rows"].append(t["row"])
            t["cell"] = {"text": [], "rs": _int(a.get("rowspan")), "cs": _int(a.get("colspan"))}
            t["row"].append(t["cell"])

    def handle_endtag(self, tag):
        if not self.stack:
            return
        if tag in ("td", "th"):
            self.stack[-1]["cell"] = None
        elif tag == "tr":
            self.stack[-1]["row"] = None
        elif tag == "table":
            self.tables.append(_expand(self.stack.pop()["rows"]))

    def handle_data(self, data):
        if self.stack and self.stack[-1]["cell"] is not None:
            self.stack[-1]["cell"]["text"].append(data)


def parse_tables(html: str) -> list[list[list[str]]]:
    p = _Grids()
    p.feed(html)
    p.close()
    return [g for g in p.tables if g]


def reference_tables(page, min_rows: int = 3, min_cols: int = 2, min_filled: float = 0.4):
    """Tables PyMuPDF finds in the text layer that look real (mostly filled cells); empty/merged -> ''."""
    out = []
    try:
        found = page.find_tables().tables
    except Exception:  # noqa: BLE001 - advisory
        return out
    for t in found:
        grid = [[norm_cell(c or "") for c in row] for row in t.extract()]
        cells = sum(len(r) for r in grid)
        filled = sum(bool(c) for r in grid for c in r)
        if len(grid) >= min_rows and max(len(r) for r in grid) >= min_cols and cells and filled / cells >= min_filled:
            out.append(grid)
    return out


def _cellset(grid):
    return Counter(c for row in grid for c in row if c)


def _best_cohesion(ref_lines, got_lines):
    """For each reference row (or column): share of its cells found together in the single best model row."""
    scores = []
    for line in ref_lines:
        cells = {c for c in line if c}
        if not cells:
            continue
        scores.append(max((len(cells & {c for c in g if c}) / len(cells) for g in got_lines), default=0.0))
    return statistics.fmean(scores) if scores else None


def _cols(grid):
    width = max((len(r) for r in grid), default=0)
    return [[(r[i] if i < len(r) else "") for r in grid] for i in range(width)]


def _position_accuracy(ref, got):
    """Share of reference cells at the same (row, col) in the model grid, allowing a small header shift."""
    cells = [(i, j, c) for i, row in enumerate(ref) for j, c in enumerate(row) if c]
    if not cells:
        return None
    best = 0.0
    for dr in range(-3, 4):
        for dc in range(-3, 4):
            hit = 0
            for i, j, c in cells:
                r2, c2 = i + dr, j + dc
                if 0 <= r2 < len(got) and 0 <= c2 < len(got[r2]) and got[r2][c2] == c:
                    hit += 1
            best = max(best, hit / len(cells))
    return best


def table_structure(ref_tables: list, got_tables: list) -> dict:
    """Mean over reference tables of how well the best-matching model table reproduces them."""
    per = []
    for ref in ref_tables:
        rc = _cellset(ref)
        best = max(got_tables, key=lambda g: overlap(rc, _cellset(g)), default=None)
        if best is None or overlap(rc, _cellset(best)) == 0:
            per.append({"found": 0.0, "shape": 0.0, "cell_f1": 0.0, "position": 0.0, "row": 0.0, "col": 0.0})
            continue
        gc = _cellset(best)
        inter = overlap(rc, gc)
        p, r = inter / gc.total(), inter / rc.total()
        rows_r, rows_g = len(ref), len(best)
        cols_r, cols_g = max(len(x) for x in ref), max(len(x) for x in best)
        per.append({"found": 1.0,
                    "shape": (min(rows_r, rows_g) / max(rows_r, rows_g) + min(cols_r, cols_g) / max(cols_r, cols_g)) / 2,
                    "cell_f1": 0.0 if p + r == 0 else 2 * p * r / (p + r),
                    "position": _position_accuracy(ref, best) or 0.0,
                    "row": _best_cohesion(ref, best) or 0.0,
                    "col": _best_cohesion(_cols(ref), _cols(best)) or 0.0})
    m = {f"tbl_{k}": round(statistics.fmean(d[k] for d in per), 4) for k in per[0]}
    m["tbl_structure"] = round(statistics.fmean(m[f"tbl_{k}"] for k in ("shape", "position", "row", "col")), 4)
    m["tbl_ref_tables"] = len(ref_tables)
    return m


def reference_metrics(reference: str, html: str) -> dict:
    ref_w, got_w = words(reference), words(visible_text(html))
    ref_n, got_n = numbers(reference), numbers(visible_text(html))
    # Recall counts every occurrence (a dropped value is an error). Precision uses DISTINCT tokens: the prompt
    # asks for a data table of chart values, so repeating a printed number is correct, but a token that is not
    # in the reference at all (transposed digits, invented value) is not.
    return {"word_recall": ratio(overlap(ref_w, got_w), ref_w.total()),
            "word_precision": ratio(len(set(got_w) & set(ref_w)), len(got_w)),
            "num_recall": ratio(overlap(ref_n, got_n), ref_n.total()),
            "num_precision": ratio(len(set(got_n) & set(ref_n)), len(got_n))}


def consensus_sets(token_sets: dict[str, set]) -> set:
    n = len(token_sets)
    need = max(2, math.ceil(n / 2))
    counts = Counter(t for s in token_sets.values() for t in s)
    return {t for t, c in counts.items() if c >= need} if n >= 3 else set()


def consensus_metrics(tokens: set, consensus: set) -> dict:
    hit = len(tokens & consensus)
    return {"consensus_recall": ratio(hit, len(consensus)), "consensus_precision": ratio(hit, len(tokens))}


def quality(m: dict, mode: str):
    keys = (["word_recall", "word_precision", "num_recall", "num_precision"] if mode == "reference"
            else ["consensus_recall", "consensus_precision"])
    vals = [m.get(k) for k in keys]
    return None if any(v is None for v in vals) else round(sum(vals) / len(vals), 4)


def render_similarity(browser, html: str, source_png: Path):
    from PIL import Image, ImageChops
    import io
    with Image.open(source_png) as src:
        size = src.size
        src_small = src.convert("L").resize((160, max(1, round(160 * size[1] / size[0]))))
    ctx = browser.new_context(viewport={"width": size[0], "height": size[1]}, java_script_enabled=False)
    try:
        ctx.route("**/*", lambda route: route.abort())
        page = ctx.new_page()
        page.set_content(html, wait_until="load")
        shot = page.screenshot(full_page=False)
    finally:
        ctx.close()
    with Image.open(io.BytesIO(shot)) as img:
        small = img.convert("L").resize(src_small.size)
    diff = ImageChops.difference(src_small, small)
    return round(1 - statistics.fmean(diff.getdata()) / 255, 4)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--no-render", action="store_true", help="skip the Playwright layout check")
    ap.add_argument("--readme", action="store_true", help="write the two result tables into README.md")
    args = ap.parse_args()
    run_dir = HERE / "results" / args.run_id
    run = json.loads((run_dir / "run.json").read_text())
    # Page settings added after a run was recorded (table_reference...) come from the current pages.json.
    current = {p["tag"]: p for p in json.loads((HERE / "pages.json").read_text())["pages"]}
    for p in run["pages"]:
        p.update({k: v for k, v in current.get(p["tag"], {}).items() if k.startswith("table_reference")})
    pages = {p["tag"]: p for p in run["pages"]}
    prices = run.get("prices_per_million_usd") or {}
    import pymupdf
    raw_root = json.loads((HERE / "pages.json").read_text())["raw_root"]
    reference = {tag: pymupdf.open(Path(raw_root) / p["pdf"])[p["page"] - 1].get_text("text") for tag, p in pages.items()}

    ref_tbls = {tag: reference_tables(pymupdf.open(Path(raw_root) / p["pdf"])[p["page"] - 1])
                for tag, p in pages.items() if p.get("table_reference") == "pymupdf"}
    calls = {}
    for f in sorted((run_dir / "raw").glob("*/*.json")):
        d = json.loads(f.read_text())
        calls[(d["model_id"], d["tag"])] = d

    htmls = {k: extract_html(c["text"]) for k, c in calls.items() if c.get("ok")}
    # Consensus over numeric tokens, per page, across models that produced complete HTML.
    cons = {}
    for tag in pages:
        sets = {m: set(numbers(visible_text(h))) for (m, t), h in htmls.items() if t == tag and html_complete(h)}
        cons[tag] = (consensus_sets(sets), sets)

    browser = pw = None
    if not args.no_render:
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        browser = pw.chromium.launch()
    rows = []
    grids = {}
    try:
        for (model_id, tag), call in sorted(calls.items()):
            page = pages[tag]
            row = {"model": model_id, "page": tag, "ok": bool(call.get("ok")), "error": call.get("error"),
                   "finish": call.get("finish_reason"), "seconds": call.get("seconds"),
                   "in_tokens": (call.get("usage") or {}).get("input"),
                   "out_tokens": (call.get("usage") or {}).get("output"),
                   "reasoning_tokens": (call.get("usage") or {}).get("reasoning")}
            price = prices.get(model_id)
            if price and row["in_tokens"] is not None and row["out_tokens"] is not None:
                row["cost_usd"] = round((row["in_tokens"] * price[0] + row["out_tokens"] * price[1]) / 1e6, 6)
            html = htmls.get((model_id, tag))
            if html is not None:
                row.update(complete=html_complete(html), unsafe=bool(UNSAFE.search(html)), **table_stats(html))
                mode = "reference" if page["reference"] == "native" else "consensus"
                if mode == "reference":
                    row.update(reference_metrics(reference[tag], html))
                else:
                    consensus, sets = cons[tag]
                    row.update(consensus_metrics(sets.get(model_id, set(numbers(visible_text(html)))), consensus))
                row["quality"], row["quality_mode"] = quality(row, mode), mode
                if pages[tag].get("table_reference") == "agreement":
                    found = [g for g in parse_tables(html) if len(g) >= 3 and max(map(len, g)) >= 2]
                    if found:
                        grids[(model_id, tag)] = max(found, key=lambda g: sum(map(len, g)))
                if ref_tbls.get(tag):
                    row.update(table_structure(ref_tbls[tag], parse_tables(html)))
                if browser and row["complete"]:
                    try:
                        row["render_sim"] = render_similarity(browser, html, HERE / "pages" / f"{tag}.png")
                    except Exception as exc:    # noqa: BLE001 - layout check is advisory
                        row["render_error"] = type(exc).__name__
            rows.append(row)
    finally:
        if browser:
            browser.close()
            pw.stop()

    for tag in [t for t, p in pages.items() if p.get("table_reference") == "agreement"]:
        for row in (r for r in rows if r["page"] == tag):
            mine = grids.get((row["model"], tag))
            others = [g for (m, t), g in grids.items() if t == tag and m != row["model"]]
            row["tbl_agree"] = 0.0 if mine is None or not others else round(
                statistics.fmean(table_structure([g], [mine])["tbl_structure"] for g in others), 4)

    fields = ["model", "page", "ok", "error", "finish", "seconds", "in_tokens", "out_tokens", "reasoning_tokens",
              "cost_usd", "complete", "unsafe", "tables", "rows", "cells", "word_recall", "word_precision",
              "num_recall", "num_precision", "consensus_recall", "consensus_precision", "render_sim",
              "quality", "quality_mode", "render_error", "tbl_ref_tables", "tbl_found", "tbl_shape", "tbl_cell_f1",
              "tbl_position", "tbl_row", "tbl_col", "tbl_structure", "tbl_agree"]
    with open(run_dir / "scores.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    (run_dir / "report.md").write_text(report(run, rows, prices))
    if args.readme:
        update_readme(readme_block(run, rows))
        print("updated", HERE / "README.md")
    print("wrote", run_dir / "scores.csv", "and", run_dir / "report.md")
    return 0


def price_only(run: dict, rows: list[dict]) -> list[dict]:
    out = []
    for po in run.get("price_only") or []:
        price = po.get("price_per_million")
        like = [x for x in rows if x["model"] == po["tokens_like"]]
        tin = _mean([x.get("in_tokens") for x in like])
        tout = _mean([x.get("out_tokens") for x in like])
        est = estimate_per_1000(price, tin, tout)
        if est is None:
            continue
        out.append({"id": po["id"], "provider": po["provider"], "model": po["model"], "like": po["tokens_like"],
                    "price": price, "in": tin, "out": tout, "cost": f"${est:.2f}\u2020", "cost10": est / 100})
    return out


def readme_block(run: dict, rows: list[dict]) -> str:
    models, n_pages, T = run["models"], len(run["pages"]), tag_sets(run)

    def avg(m, key, tags):
        v = mean_all(rows, m["id"], key, tags)
        return "n/a" if v is None else v

    def per_call(m, key):
        v = _mean([x.get(key) for x in rows if x["model"] == m["id"]])
        return "n/a" if v is None else v

    def cost(m):
        c = cost_per_1000(rows, m["id"])
        mark = "*" if m.get("price_proxy") else ""
        return "n/a" if c is None else f"${c:.2f}{mark}"

    def complete(m):
        return f"{sum(1 for x in rows if x['model'] == m['id'] and x.get('complete'))}/{n_pages}"

    out = [f"Run `{run['run_id']}`: {len(models)} models x {n_pages} pages, one pass per page, page image in and HTML out. "
           f"Quality is scored against the PDF text layer on {len(T['text'])} pages, and by agreement with the other models "
           f"on {len(T['agree'])} pages that have no or only a partial text layer. **A page with no usable result (failed call, "
           "empty or truncated output, no table) counts as 0**, so reliability is part of every score. "
           "10 pages is a small sample: treat differences of a few points as noise.", "",
           "### Table 1: text and number accuracy, without table-structure metrics", "",
           "| model | via | complete HTML | quality, text-layer pages | quality, agreement pages | render sim | "
           "in tokens/page | out tokens/page | of which reasoning | sec/page | $/1000 pages |",
           "|---|---|---|---|---|---|---|---|---|---|---|"]
    for m in models:
        out.append(f"| {m['id']} | {m['provider']} | {complete(m)} | {avg(m, 'quality', T['text'])} | "
                   f"{avg(m, 'quality', T['agree'])} | {per_call(m, 'render_sim')} | {per_call(m, 'in_tokens')} | "
                   f"{per_call(m, 'out_tokens')} | {per_call(m, 'reasoning_tokens')} | {per_call(m, 'seconds')} | {cost(m)} |")
    for po in price_only(run, rows):
        out.append(f"| {po['id']} | {po['provider']} | not run | not run | not run | not run | {po['in']} | {po['out']} | "
                   f"not run | not run | {po['cost']} |")
    out += ["", "### Table 2: the same quality scores with table-structure metrics added", "",
            f"Two structure scores, because a table needs a reliable reference to be graded against:", "",
            f"- **Against the PDF** ({len(T['tbl_ref'])} pages: " + ", ".join(f"`{t}`" for t in T["tbl_ref"]) + "). The reference "
            "is the table PyMuPDF finds in the text layer; each model's HTML table is parsed with colspan/rowspan expanded. "
            "shape = row and column counts; cell F1 = cell text, ignoring position; position = cell in the same row and "
            "column (a small header shift is allowed); row / col = the cells of a reference row or column stay together. "
            "structure = mean of shape, position, row and col.",
            f"- **Agreement between models** ({len(T['tbl_agree'])} pages: " + ", ".join(f"`{t}`" for t in T["tbl_agree"]) + "). "
            "No usable reference exists (PyMuPDF garbles the AHR table, the AAP grid's checkmarks are graphics, the KFF table "
            "is an image), so each model's largest table is scored with the same structure measure against every other "
            "model's table and averaged. This measures consistency, not correctness: models can agree and be wrong.", "",
            "| model | quality, text-layer pages | quality, agreement pages | structure vs PDF | shape | cell F1 | position | "
            "row | col | structure, agreement | complete HTML | in tokens/page | out tokens/page | sec/page | $/1000 pages |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for m in models:
        out.append(f"| {m['id']} | {avg(m, 'quality', T['text'])} | {avg(m, 'quality', T['agree'])} | "
                   f"{avg(m, 'tbl_structure', T['tbl_ref'])} | {avg(m, 'tbl_shape', T['tbl_ref'])} | "
                   f"{avg(m, 'tbl_cell_f1', T['tbl_ref'])} | {avg(m, 'tbl_position', T['tbl_ref'])} | "
                   f"{avg(m, 'tbl_row', T['tbl_ref'])} | {avg(m, 'tbl_col', T['tbl_ref'])} | "
                   f"{avg(m, 'tbl_agree', T['tbl_agree'])} | {complete(m)} | {per_call(m, 'in_tokens')} | "
                   f"{per_call(m, 'out_tokens')} | {per_call(m, 'seconds')} | {cost(m)} |")
    for po in price_only(run, rows):
        out.append(f"| {po['id']} | not run | not run | not run | not run | not run | not run | not run | not run | "
                   f"not run | not run | {po['in']} | {po['out']} | not run | {po['cost']} |")
    priced = []
    for m in models:
        c = cost_per_1000(rows, m["id"])
        if c is not None:
            priced.append((c, m["id"], "*" if m.get("price_proxy") else ""))
    for po in price_only(run, rows):
        priced.append((float(po["cost"].lstrip("$").rstrip("\u2020")), po["id"], "\u2020"))
    if priced:
        out += ["", "### Cost per 1,000 pages", "", "| model | $/1000 pages |", "|---|---|"]
        out += [f"| {name} | ${c:.2f}{mark} |" for c, name, mark in sorted(priced)]
    for po in price_only(run, rows):
        out += ["", f"\u2020 `{po['id']}` was not benchmarked. Priced at Nous Research's list price for `{po['model']}` "
                f"(${po['price'][0]:.2f} in / ${po['price'][1]:.2f} out per million tokens) on `{po['like']}`'s measured tokens "
                f"per page ({po['in']} in, {po['out']} out), so the figure compares directly with that model's row. "
                "Reasoning tokens are billed as output and are assumed to be inside that output count. "
                f"Running it on the 10 pages would cost about ${po['cost10']:.2f}."]
    proxied = {m["id"]: m["price_proxy"] for m in models if m.get("price_proxy")}
    if proxied:
        out += ["", "\\* Priced at Nous Research's list price for " + ", ".join(f"`{v}`" for v in proxied.values()) +
                " as a stand-in; the calls ran on Fireworks, whose price is not exposed by its API."]
    out += ["", "Full per-page numbers, problems and notes: `results/" + run["run_id"] + "/report.md` and `scores.csv`."]
    return "\n".join(out)


def update_readme(block: str) -> None:
    start, end = "<!-- results:start -->", "<!-- results:end -->"
    path = HERE / "README.md"
    text = path.read_text()
    section = f"{start}\n{block}\n{end}"
    if start in text and end in text:
        text = text[:text.index(start)] + section + text[text.index(end) + len(end):]
    else:
        text = text.rstrip() + "\n\n## Results\n\n" + section + "\n"
    path.write_text(text)


def tag_sets(run: dict) -> dict:
    pg = run["pages"]
    return {"text": [p["tag"] for p in pg if p["reference"] == "native"],
            "agree": [p["tag"] for p in pg if p["reference"] != "native"],
            "tbl_ref": [p["tag"] for p in pg if p.get("table_reference") == "pymupdf"],
            "tbl_agree": [p["tag"] for p in pg if p.get("table_reference") == "agreement"]}


def mean_all(rows: list[dict], model: str, key: str, tags: list[str]):
    """Mean over ``tags``; a page with no usable result (failed call, truncated, no table) counts as 0."""
    out = []
    for tag in tags:
        x = next((r for r in rows if r["model"] == model and r["page"] == tag), None)
        v = x.get(key) if x and x.get("ok") else None
        out.append(0.0 if v is None else v)
    return round(statistics.fmean(out), 3) if out else None


def cost_per_1000(rows: list[dict], model: str):
    """Unrounded mean cost per page x 1000, or None when the model has no priced calls."""
    v = [x["cost_usd"] for x in rows if x["model"] == model and x.get("cost_usd") is not None]
    return statistics.fmean(v) * 1000 if v else None


def estimate_per_1000(price, tokens_in: float, tokens_out: float):
    """$ per 1,000 pages from per-million prices and per-page token counts."""
    if not price or tokens_in is None or tokens_out is None:
        return None
    return (tokens_in * price[0] + tokens_out * price[1]) / 1e6 * 1000


def _mean(values):
    values = [v for v in values if v is not None]
    return round(statistics.fmean(values), 3) if values else None


def report(run: dict, rows: list[dict], prices: dict) -> str:
    models = [m["id"] for m in run["models"]]
    tags = [p["tag"] for p in run["pages"]]
    T = tag_sets(run)
    lines = [f"# Model benchmark {run['run_id']}", "",
             f"{len(models)} models x {len(tags)} pages. Page image in, standalone HTML out, one pass, no OCR "
             "evidence given. Scores are automatic checks, not human judgments. A page with no usable result counts as 0.", "",
             "## Summary", "",
             "| model | ok | complete HTML | quality (text layer) | quality (agreement) | render sim | structure vs PDF | "
             "structure (agreement) | out tokens/page | sec/page | $/page | $/1000 pages |", "|---|" + "---|" * 11]
    for m in models:
        r = [x for x in rows if x["model"] == m]
        per1000 = cost_per_1000(rows, m)
        lines.append(
            f"| {m} | {sum(1 for x in r if x['ok'])}/{len(tags)} | {sum(1 for x in r if x.get('complete'))} | "
            f"{mean_all(rows, m, 'quality', T['text'])} | {mean_all(rows, m, 'quality', T['agree'])} | "
            f"{_mean([x.get('render_sim') for x in r])} | {mean_all(rows, m, 'tbl_structure', T['tbl_ref'])} | "
            f"{mean_all(rows, m, 'tbl_agree', T['tbl_agree'])} | {_mean([x.get('out_tokens') for x in r])} | "
            f"{_mean([x.get('seconds') for x in r])} | "
            f"{round(per1000 / 1000, 5) if per1000 is not None else 'n/a'} | "
            f"{round(per1000, 2) if per1000 is not None else 'n/a'} |")

    def matrix(title: str, key: str, ptags: list[str], note: str):
        if not ptags:
            return []
        out = ["", f"## {title}", "", note, "", "| page | " + " | ".join(models) + " |", "|---|" + "---|" * len(models)]
        for tag in ptags:
            cells = []
            for m in models:
                x = next((x for x in rows if x["model"] == m and x["page"] == tag), None)
                v = None if x is None else x.get(key)
                cells.append("-" if x is None else ("FAIL" if not x["ok"] else ("0 (no table)" if v is None else str(v))))
            out.append(f"| {tag} | " + " | ".join(cells) + " |")
        return out

    lines += matrix("Quality by page", "quality", tags, "Text-layer pages are scored against the PDF text; the others by agreement.")
    lines += matrix("Table structure vs the PDF", "tbl_structure", T["tbl_ref"],
                    "Reference = the table PyMuPDF finds in the text layer (only pages where it is clean).")
    lines += matrix("Table structure, agreement between models", "tbl_agree", T["tbl_agree"],
                    "Each model's largest table vs every other model's. Consistency, not correctness.")
    sub = ["", "## Structure sub-metrics (vs the PDF)", "", "| model | structure | shape | cell F1 | position | row | col |",
           "|---|---|---|---|---|---|---|"]
    for m in models:
        sub.append(f"| {m} | " + " | ".join(str(mean_all(rows, m, k, T["tbl_ref"])) for k in
                   ("tbl_structure", "tbl_shape", "tbl_cell_f1", "tbl_position", "tbl_row", "tbl_col")) + " |")
    lines += sub
    fails = [x for x in rows if not x["ok"] or x.get("finish") == "length" or x.get("unsafe") or x.get("complete") is False]
    if fails:
        lines += ["", "## Problems", ""]
        for x in fails:
            why = x["error"] or ("truncated (hit max_tokens)" if x.get("finish") == "length" else
                                 "unsafe active content" if x.get("unsafe") else "incomplete HTML")
            lines.append(f"- {x['model']} / {x['page']}: {why}")
    notes = [p for p in run["pages"] if p.get("table_reference_note")]
    lines += ["", "## Reading this", "",
              "- Text-layer pages measure transcription against the PDF's own text.",
              "- Agreement pages (raster or partial text layer) have no ground truth: a model that disagrees may be wrong "
              "or may be the only one that read it correctly.",
              "- render_sim is a coarse layout check (mostly-white pages score high regardless). Rank with it, do not judge.",
              "- Cost uses live Nous prices; add price_per_million in models.json to fill the Fireworks rows.",
              "- 10 pages is a small sample; treat differences of a few points as noise."]
    for p in notes:
        lines.append(f"- `{p['tag']}` table reference ({p['table_reference']}): {p['table_reference_note']}.")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
