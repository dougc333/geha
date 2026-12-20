#!/usr/bin/env python3
"""Spec-driven judge for coverage-policy table extraction.

Reads judge_spec.json, judges every page of every document against its PDF, then approves or
unapproves pages through the inspector API (the same endpoints the UI buttons call).

  python judge_harness.py            # dry run: prints the plan and writes judge_report.json
  python judge_harness.py --apply    # also apply approvals/unapprovals

Run with an interpreter that has pymupdf (e.g. /Users/dc/geha/.venv/bin/python).
"""
from __future__ import annotations

import argparse
import collections
import html as htmlmod
import json
import re
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from pathlib import Path

import pymupdf

HERE = Path(__file__).resolve().parent
PDF_DIR = Path("/Users/dc/geha/crawl_dir/raw/coverage-policies")
PREFIX = "geha-coverage-policy-"


def norm(s: str) -> str:
    return re.sub(r"[^\w%$.\-/]", "", s.lower())


class _Cells(HTMLParser):
    def __init__(self):
        super().__init__()
        self.t: list[str] = []
        self.depth = 0

    def handle_starttag(self, tag, attrs):
        self.depth += tag in ("td", "th")

    def handle_endtag(self, tag):
        if tag in ("td", "th"):
            self.depth = max(0, self.depth - 1)

    def handle_data(self, data):
        if self.depth:
            self.t.append(data)


def cell_tokens(h: str) -> list[str]:
    p = _Cells()
    p.feed(re.sub(r"<style.*?</style>", "", h, flags=re.S))
    return [norm(w) for w in " ".join(p.t).split() if norm(w)]


def region_tokens(pdf: Path, pno: int, bb: list[int]) -> list[str]:
    with pymupdf.open(pdf) as d:
        pg = d[pno - 1]
        r = pg.rect
        clip = pymupdf.Rect(r.x0 + bb[0] / 1000 * r.width - 2, r.y0 + bb[1] / 1000 * r.height - 2,
                            r.x0 + bb[2] / 1000 * r.width + 2, r.y0 + bb[3] / 1000 * r.height + 2)
        return [norm(w[4]) for w in pg.get_text("words", clip=clip) if norm(w[4])]


class Api:
    def __init__(self, base: str):
        self.base = base.rstrip("/") + "/api/documents"

    def get(self, path: str):
        return json.load(urllib.request.urlopen(self.base + path, timeout=180))

    def post(self, path: str, body: dict):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            return json.load(urllib.request.urlopen(req, timeout=180))
        except urllib.error.HTTPError as e:
            return {"error": e.read().decode()[:200]}


def auto_verdict(api: Api, doc: dict, pno: int, cfg: dict) -> dict:
    did = doc["document_id"]
    pl = api.get(f"/{did}/page/{pno}")
    bx = api.get(f"/{did}/page/{pno}/boxes")
    dl = sum(1 for b in bx["boxes"] if b["source"] == "docling")
    tabs = pl["pre_llm_spec"]["calculated_tables"]
    ex = len(tabs)
    ocr = pl["preflight"]["needs_ocr"]
    rec = {"docling_tables": dl, "extracted_tables": ex, "ocr": ocr}
    if dl == 0 and ex == 0:
        return {**rec, "verdict": "no_tables", "reason": "Docling and the extractor both find no table"}
    if dl > 0 and ex == 0:
        return {**rec, "verdict": "unresolved", "reason": "Docling sees a table the extractor missed"}
    if dl == 0:
        return {**rec, "verdict": "unresolved", "reason": "Extractor has a table Docling does not see"}
    if dl != ex:
        return {**rec, "verdict": "unresolved", "reason": f"table count differs (Docling {dl}, extractor {ex})"}
    if ocr:
        return {**rec, "verdict": "unresolved", "reason": "OCR page needs visual review"}
    worst_r = worst_p = 1.0
    for t, s in zip(tabs, pl["standalone_tables"]):
        ch = collections.Counter(cell_tokens(s["html"]))
        cr = collections.Counter(region_tokens(PDF_DIR / f"{did}.pdf", pno, t["table_bbox"]))
        inter = sum((ch & cr).values())
        worst_r = min(worst_r, inter / max(1, sum(cr.values())))
        worst_p = min(worst_p, inter / max(1, sum(ch.values())))
    rec.update(recall=round(worst_r, 3), precision=round(worst_p, 3))
    if worst_r >= cfg["min_recall"] and worst_p >= cfg["min_precision"]:
        return {**rec, "verdict": "approve", "reason": "text matches the PDF region"}
    return {**rec, "verdict": "unresolved", "reason": f"text mismatch (recall {worst_r:.2f}, precision {worst_p:.2f})"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", default=str(HERE / "judge_spec.json"))
    ap.add_argument("--apply", action="store_true", help="apply verdicts (default is a dry run)")
    ap.add_argument("--report", default=str(HERE / "judge_report.json"))
    ap.add_argument("--workers", type=int, default=6)
    args = ap.parse_args()

    spec = json.loads(Path(args.spec).read_text())
    api = Api(spec["server"])
    over: dict[tuple[str, int], dict] = {}
    for o in spec["overrides"]:
        for p in o["pages"]:
            over[(PREFIX + o["doc"].removeprefix(PREFIX), p)] = o

    docs = api.get("")["documents"]
    t0 = time.time()
    jobs = [(d, p) for d in docs for p in range(1, d["page_count"] + 1)]

    def judge(job):
        d, p = job
        o = over.get((d["document_id"], p))
        if o:
            return d["document_id"], p, {"verdict": o["verdict"], "reason": o["reason"], "source": "override"}
        r = auto_verdict(api, d, p, spec["auto"])
        return d["document_id"], p, {**r, "source": "auto"}

    pages: dict[str, dict[int, dict]] = collections.defaultdict(dict)
    with ThreadPoolExecutor(args.workers) as ex:
        for did, p, r in ex.map(judge, jobs):
            pages[did][p] = r

    plan = {}
    for d in docs:
        did, n = d["document_id"], d["page_count"]
        vs = [pages[did][p]["verdict"] for p in range(1, n + 1)]
        if "reject" in vs:
            doc_v = "reject"
        elif "unresolved" in vs:
            doc_v = "unresolved"
        else:
            doc_v = "approve"
        plan[did] = {"verdict": doc_v, "approved_before": d.get("approved_pages") or [], "pages": pages[did]}

    changes = collections.Counter()
    if args.apply:
        for d in docs:
            did = d["document_id"]
            have = set(plan[did]["approved_before"])
            v = plan[did]["verdict"]
            for p in range(1, d["page_count"] + 1):
                if v == "approve" and p not in have:
                    r = api.post(f"/{did}/page/{p}/review", {"action": "approve"})
                elif v == "reject" and p in have:
                    r = api.post(f"/{did}/page/{p}/review", {"action": "unapprove"})
                else:
                    continue
                changes["errors" if "error" in r else v + "d"] += 1

    summary = collections.Counter(x["verdict"] for x in plan.values())
    Path(args.report).write_text(json.dumps({"summary": summary, "applied": args.apply, "changes": changes,
                                             "documents": plan}, indent=1, default=str))
    print(f"judged {len(jobs)} pages in {len(docs)} documents in {time.time() - t0:.0f}s")
    print("document verdicts:", dict(summary))
    for did, x in plan.items():
        if x["verdict"] != "approve":
            bad = [(p, r["verdict"], r["reason"]) for p, r in x["pages"].items() if r["verdict"] in ("reject", "unresolved")]
            print(f"  {x['verdict'].upper():10s} {did.removeprefix(PREFIX)}: {bad[:4]}")
    print("mode:", "APPLY " + str(dict(changes)) if args.apply else "dry run (use --apply to change approvals)")
    print("report:", args.report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
