"""Create one reviewable run per routed document, then STOP (the pipeline is not started).

figure_review documents: autodetect chart/figure boxes on every page and write, under
  crawl_dir/runs/<family>/<doc-id>/<run_id>/
    run-manifest.json            status = awaiting_box_review
    figure-boxes.json            page -> regions summary
    review/index.html            page overlays to review in a browser
    review/source-with-boxes.pdf the source PDF with proposed boxes drawn on it
    pages/page-NNN/source.png
    pages/page-NNN/segments/regions.json + figures-overlay.png   (same shape as figure_segmentation)
Other routes (native_tables / native_text): a manifest only, status = ready_not_started.

Run from /Users/dc/geha:
  .venv/bin/python crawl_dir/src/detect_figure_boxes.py [--only SUBSTRING] [--jobs 4]
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import figure_autodetect as fa  # noqa: E402
from geha_processing.io import atomic_json, sha256_file  # noqa: E402

CRAWL_DIR = Path(__file__).resolve().parents[1]
ROUTES = Path(__file__).with_name("figure_routes.json")


def doc_id(relative: str) -> str:
    parts = Path(relative).with_suffix("").parts[1:]
    return "--".join(re.sub(r"[^A-Za-z0-9._-]+", "-", p) for p in parts)


def process(entry: dict, run_stamp: str) -> dict:
    relative = entry["path"]
    family = relative.split("/", 1)[0]
    source = (CRAWL_DIR / "raw" / relative).resolve()
    if CRAWL_DIR / "raw" not in source.parents or not source.is_file():
        raise FileNotFoundError(source)
    run_id = f"{run_stamp}-figbox-autodetect"
    run_dir = CRAWL_DIR / "runs" / family / doc_id(relative) / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    manifest = {
        "schema_version": 1, "run_id": run_id, "workflow": "figure_autodetect_review",
        "document_id": doc_id(relative), "family": family, "source_pdf": str(source),
        "source_sha256": sha256_file(source), "pipeline_route": entry["pipeline"],
        "route_reason": entry["reason"], "created_at": datetime.now(timezone.utc).isoformat(),
    }
    if entry["pipeline"] != "figure_review":
        manifest["status"] = "ready_not_started"
        atomic_json(run_dir / "run-manifest.json", manifest)
        return {"document": relative, "run_dir": str(run_dir), **{k: manifest[k] for k in ("pipeline_route", "status")}}

    params = fa.Params()
    by_page: dict[int, list[dict]] = {}
    warnings: list[str] = []
    doc = pymupdf.open(source)
    try:
        for index, page in enumerate(doc):
            n = index + 1
            if page.rotation:
                warnings.append(f"page {n}: rotated page skipped")
                continue
            regions = fa.detect_regions(page, params)
            if not regions:
                continue
            by_page[n] = regions
            seg = run_dir / "pages" / f"page-{n:03d}" / "segments"
            seg.mkdir(parents=True)
            width, height = fa.draw_overlay(page, regions, seg / "figures-overlay.png",
                                            run_dir / "pages" / f"page-{n:03d}" / "source.png")
            atomic_json(seg / "regions.json", {
                "page_type": "chart_figure_regions", "segmentation_recommended": True,
                "regions": [{**r, "label": f"{r['reading_order']}: {r['title']}"} for r in by_page[n]],
                "coordinate_system": "normalized_0_1000", "page_size_pt": [page.rect.width, page.rect.height],
                "source_image": "../source.png", "overlay": "figures-overlay.png",
                "tool_id": fa.DETECTOR, "detector_version": fa.VERSION, "review_status": "unreviewed"})
        page_count = len(doc)
    finally:
        doc.close()
    review = run_dir / "review"
    fa.annotate_pdf(source, by_page, review / "source-with-boxes.pdf")
    kinds: dict[str, int] = {}
    for regions in by_page.values():
        for r in regions:
            kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
    atomic_json(run_dir / "figure-boxes.json", {
        "schema_version": 1, "coordinate_system": "normalized_0_1000",
        "detector": {"id": fa.DETECTOR, "version": fa.VERSION, "params": fa.params_dict(params)},
        "pages": {str(n): [{k: r[k] for k in ("id", "kind", "title", "x1", "y1", "x2", "y2", "box_pt")} for r in rs]
                  for n, rs in by_page.items()}})
    rows = "".join(
        f"<section><h3>Page {n} &mdash; "
        + ", ".join(f"{r['reading_order']}: {html.escape(r['kind'])}" for r in rs)
        + f"</h3><a href='../pages/page-{n:03d}/segments/figures-overlay.png'>"
          f"<img loading='lazy' src='../pages/page-{n:03d}/segments/figures-overlay.png' style='max-width:900px'></a></section>"
        for n, rs in sorted(by_page.items()))
    (review / "index.html").write_text(
        f"<!doctype html><meta charset=utf-8><title>{html.escape(doc_id(relative))}</title>"
        f"<body style='font-family:sans-serif'><h1>{html.escape(Path(relative).name)}</h1>"
        f"<p>{page_count} pages, {len(by_page)} with proposed boxes, {sum(kinds.values())} boxes ({html.escape(str(kinds))}). "
        "Cyan = chart/figure, magenta = photo/image only, orange = table-like. Proposals only; unreviewed.</p>"
        f"<p><a href='source-with-boxes.pdf'>source-with-boxes.pdf</a></p>{rows}</body>", encoding="utf-8")
    manifest.update(status="awaiting_box_review", pages_total=page_count, pages_with_regions=len(by_page),
                    regions_total=sum(kinds.values()), region_kinds=kinds, warnings=warnings,
                    review={"index": "review/index.html", "annotated_pdf": "review/source-with-boxes.pdf"},
                    detector={"id": fa.DETECTOR, "version": fa.VERSION})
    atomic_json(run_dir / "run-manifest.json", manifest)
    return {"document": relative, "run_dir": str(run_dir), "pipeline_route": "figure_review",
            "status": manifest["status"], "pages_total": page_count, "pages_with_regions": len(by_page),
            "regions_total": manifest["regions_total"], "region_kinds": kinds, "warnings": warnings}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--routes", type=Path, default=ROUTES)
    ap.add_argument("--only", help="substring of the document path")
    ap.add_argument("--jobs", type=int, default=4)
    args = ap.parse_args()
    entries = [e for e in json.loads(args.routes.read_text())["documents"] if not args.only or args.only in e["path"]]
    if not entries:
        ap.error("no documents match")
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H%M%SZ")
    results = []
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        futures = [(e, pool.submit(process, e, stamp)) for e in entries]
        for entry, future in futures:
            try:
                results.append(future.result())
            except Exception as exc:  # noqa: BLE001 - reported per document
                results.append({"document": entry["path"], "status": "error", "error": f"{type(exc).__name__}: {exc}"})
            print(json.dumps(results[-1]), flush=True)
    atomic_json(CRAWL_DIR / "runs" / f"figure-autodetect-{stamp}.json", {"created_at": stamp, "runs": results})
    return 0 if all(r["status"] != "error" for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
