"""Check a bill-of-lading run's schema boxes against the ruling lines actually printed on the page.

    python bill_of_lading_geometry.py RUN_DIR [--page 1] [--tolerance 6] [--overlay out.png] [--output out.json]

For every block and cell edge in the run's schema.json (scaled exactly as segment_bill_of_lading_with_schema
scales it), find the printed horizontal/vertical rule along that edge and report how far the schema edge is
from it, in pixels of the source image. No model call. Exit status 1 if any edge is off by more than the tolerance.

Edge verdicts:
  ok         a rule runs along the edge within the tolerance
  off        a rule runs along the edge but sits farther than the tolerance from it
  no_line    no printed rule covers the edge within the search window (the edge may be an unruled boundary)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import cv2
import numpy as np

DARK = 110           # gray level below which a pixel counts as ink
MIN_LINE_PX = 60     # shortest straight run kept; removes text strokes
COVERAGE = 0.5       # fraction of an edge's span a rule must cover
SEARCH_PX = 40       # how far from the schema edge to look for a rule


def rule_masks(gray: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    ink = (gray < DARK).astype(np.uint8)
    horizontal = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (MIN_LINE_PX, 1)))
    vertical = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, MIN_LINE_PX)))
    return horizontal, vertical


def scaled_edges(schema: dict, width: int, height: int) -> list[dict]:
    canvas = schema["source_canvas"]
    sx, sy = width / canvas["width"], height / canvas["height"]
    edges, seen = [], set()

    def add(owner: str, side: str, orient: str, pos: float, start: float, end: float) -> None:
        pos, start, end = round(pos), round(start), round(end)
        key = (orient, pos, start, end)
        if key in seen:
            return
        seen.add(key)
        edges.append({"owner": owner, "side": side, "orient": orient, "expected": pos, "span": [start, end]})

    for block in schema["blocks"]:
        b = block["box"]
        boxes = [(f"block-{block['block']}", b["x"], b["y"], b["width"], b["height"])]
        for cell in block["cells"]:
            c = cell["box"]
            boxes.append((f"block-{block['block']}/{cell['id']}", b["x"] + c["x"], b["y"] + c["y"], c["width"], c["height"]))
        for owner, x, y, w, h in boxes:
            x1, y1, x2, y2 = x * sx, y * sy, (x + w) * sx, (y + h) * sy
            add(owner, "top", "h", y1, x1, x2)
            add(owner, "bottom", "h", y2, x1, x2)
            add(owner, "left", "v", x1, y1, y2)
            add(owner, "right", "v", x2, y1, y2)
    return edges


def check_edge(edge: dict, horizontal: np.ndarray, vertical: np.ndarray, tolerance: int) -> dict:
    height, width = horizontal.shape
    start, end = edge["span"]
    inset = max(2, round((end - start) * 0.04))  # keep corners out of the measurement
    lo, hi = max(0, start + inset), max(0, end - inset)
    if edge["orient"] == "h":
        limit, mask = height, horizontal
        profile = mask[:, lo:hi].mean(axis=1) if hi > lo else np.zeros(height)
    else:
        limit, mask = width, vertical
        profile = mask[lo:hi, :].mean(axis=0) if hi > lo else np.zeros(width)
    expected = min(max(edge["expected"], 0), limit - 1)
    window = np.arange(max(0, expected - SEARCH_PX), min(limit, expected + SEARCH_PX + 1))
    covered = window[profile[window] >= COVERAGE]
    if covered.size == 0:
        return {**edge, "verdict": "no_line", "found": None, "offset_px": None}
    # rules are 2-4 px thick: take the contiguous group of covered rows/cols nearest the expected position
    groups = np.split(covered, np.where(np.diff(covered) > 1)[0] + 1)
    centers = [float(g.mean()) for g in groups]
    found = min(centers, key=lambda c: abs(c - edge["expected"]))
    offset = round(found - edge["expected"], 1)
    return {**edge, "verdict": "ok" if abs(offset) <= tolerance else "off", "found": round(found, 1), "offset_px": offset}


def draw_overlay(image: np.ndarray, results: list[dict], path: Path) -> None:
    canvas = image.copy()
    colors = {"ok": (80, 180, 60), "off": (40, 40, 230), "no_line": (0, 160, 255)}  # BGR
    for r in results:
        color = colors[r["verdict"]]
        a, b = r["span"]
        if r["orient"] == "h":
            cv2.line(canvas, (a, r["expected"]), (b, r["expected"]), color, 3)
            if r["found"] is not None and r["verdict"] == "off":
                cv2.line(canvas, (a, round(r["found"])), (b, round(r["found"])), (255, 0, 255), 2)
        else:
            cv2.line(canvas, (r["expected"], a), (r["expected"], b), color, 3)
            if r["found"] is not None and r["verdict"] == "off":
                cv2.line(canvas, (round(r["found"]), a), (round(r["found"]), b), (255, 0, 255), 2)
    cv2.imwrite(str(path), canvas)


def build_report(image: np.ndarray, schema: dict, tolerance: int, **identity: object) -> tuple[dict, list[dict]]:
    height, width = image.shape[:2]
    horizontal, vertical = rule_masks(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY))
    results = [check_edge(e, horizontal, vertical, tolerance) for e in scaled_edges(schema, width, height)]
    counts = {v: sum(r["verdict"] == v for r in results) for v in ("ok", "off", "no_line")}
    offsets = [abs(r["offset_px"]) for r in results if r["offset_px"] is not None]
    report = {
        **identity, "image_size_px": [width, height],
        "layout": schema.get("layout"), "tolerance_px": tolerance, "search_px": SEARCH_PX,
        "summary": {"edges": len(results), **counts,
                    "max_abs_offset_px": max(offsets) if offsets else None,
                    "mean_abs_offset_px": round(float(np.mean(offsets)), 2) if offsets else None},
        "edges": results,
    }
    return report, results


def validate(run_dir: Path, page: int, tolerance: int) -> tuple[dict, np.ndarray, list[dict]]:
    page_dir = run_dir / "pages" / f"page-{page:03d}"
    schema = json.loads((page_dir / "segments" / "schema.json").read_text(encoding="utf-8"))
    image = cv2.imread(str(page_dir / "source.png"))
    if image is None:
        raise FileNotFoundError(page_dir / "source.png")
    report, results = build_report(image, schema, tolerance, run=run_dir.name, page=page)
    return report, image, results


REPORT_NAME = "geometry-validation.json"


def check_segmentation(source_png: Path, segmentation: dict, output_dir: Path, tolerance: int = 6) -> dict:
    """Run right after segmentation: validate the schema boxes and write segments/geometry-validation.json.

    Never raises, so a problem here cannot break the run; a failure to validate is recorded as status "error".
    """
    try:
        image = cv2.imread(str(source_png))
        if image is None:
            raise FileNotFoundError(source_png)
        report, _ = build_report(image, segmentation["schema"], tolerance, source_image=source_png.name)
        summary = report["summary"]
        report["status"] = "passed" if summary["off"] == 0 else "failed"
    except Exception as error:  # noqa: BLE001 - validation must never stop segmentation
        report = {"status": "error", "error": f"{type(error).__name__}: {error}"}
    (output_dir / REPORT_NAME).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return {k: report.get(k) for k in ("status", "error") if report.get(k)} | report.get("summary", {})


def record_in_qc(run_dir: Path, page: int = 1) -> dict | None:
    """Copy the segmentation-time geometry result into the run's qc-report.json (idempotent)."""
    report_path = run_dir / "pages" / f"page-{page:03d}" / "segments" / REPORT_NAME
    qc_path = run_dir / "qc-report.json"
    if not report_path.is_file() or not qc_path.is_file():
        return None
    report = json.loads(report_path.read_text(encoding="utf-8"))
    summary = report.get("summary", {})
    entry = {"status": report["status"], "report": str(report_path.relative_to(run_dir)),
             "tolerance_px": report.get("tolerance_px"), **{k: summary.get(k) for k in (
                 "edges", "ok", "off", "no_line", "max_abs_offset_px", "mean_abs_offset_px")}}
    if report["status"] == "error":
        entry["error"] = report.get("error")
    qc = json.loads(qc_path.read_text(encoding="utf-8"))
    qc["geometry_validation"] = entry
    qc["structural_errors"] = [e for e in qc.get("structural_errors", [])
                               if e.get("issue") != "bill_of_lading_geometry_off"]
    if report["status"] == "failed":
        off = [f"{e['owner']} {e['side']}: {e['offset_px']} px" for e in report["edges"] if e["verdict"] == "off"]
        qc["status"] = "failed"
        qc["structural_errors"].append({"issue": "bill_of_lading_geometry_off", "errors": off})
    if not qc["structural_errors"]:
        qc.pop("structural_errors")
    tmp = qc_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(qc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(qc_path)
    return entry


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--page", type=int, default=1)
    parser.add_argument("--tolerance", type=int, default=6)
    parser.add_argument("--overlay", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        report, image, results = validate(args.run_dir.resolve(), args.page, args.tolerance)
    except (FileNotFoundError, KeyError) as error:
        print(f"cannot validate: {error!r} (older runs have no segments/schema.json)", file=sys.stderr)
        return 2
    print(json.dumps(report["summary"]))
    for r in results:
        if r["verdict"] != "ok":
            print(f"  {r['verdict']:8} {r['owner']} {r['side']} expected {r['expected']} found {r['found']} offset {r['offset_px']}")
    if args.output:
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if args.overlay:
        draw_overlay(image, results, args.overlay)
    return 1 if report["summary"]["off"] else 0


if __name__ == "__main__":
    sys.exit(main())
