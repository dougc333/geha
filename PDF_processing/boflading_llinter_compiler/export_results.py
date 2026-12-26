#!/usr/bin/env python3
"""Run the 3-layer extractor + ground-truth verifier across all 9 Logistics BoLs and save
immutable timestamped runs using crawl_dir's exact date-time format (`%Y-%m-%dT%H%M%SZ`):

    runs/
      runs_index.json
      2026-12-15T061000Z-tier1/
        index.json
        bill_of_lading_alt_1/
          result.json, page.png, overlay.png, critical/*.json, cells/*.json
        ...
      2026-12-15T061230Z-tier2-vlm/
        ...
"""

from __future__ import annotations

import argparse
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from bol_extractor import detect_vlm_provider, extract_canonical_bol
from template_compiler import detect_layout, render_pdf_page, render_red_overlay
from verify_ground_truth import verify_against_ground_truth

HERE = Path(__file__).resolve().parent
DEFAULT_PDF_DIR = Path("/Users/dc/ocr-mini-bench/bench_documents/Logistics")
DEFAULT_RUNS_DIR = HERE / "runs"


def crawl_run_id(
    enable_tier2_vlm: bool = False,
    ocr_engine: str = "tesseract",
    ocr_dpi: int = 144,
    now: datetime | None = None,
) -> str:
    """Exact crawl_dir timestamp format (%Y-%m-%dT%H%M%SZ) with engine + DPI + mode tag."""
    value = now or datetime.now(timezone.utc)
    eng = (ocr_engine or "tesseract").strip().lower()
    mode = "tier2-vlm" if enable_tier2_vlm else "tier1"
    return f"{value.strftime('%Y-%m-%dT%H%M%SZ')}-{eng}-{int(ocr_dpi)}dpi-{mode}"


def _slug(name: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_]+", "_", name).strip("_").lower()


def rebuild_runs_index(runs_dir: Path = DEFAULT_RUNS_DIR) -> dict[str, Any]:
    """Scan runs/*/index.json and write runs/runs_index.json sorted newest-first."""
    runs_dir.mkdir(parents=True, exist_ok=True)
    entries: list[dict[str, Any]] = []
    for sub in sorted(runs_dir.iterdir(), key=lambda p: p.name, reverse=True):
        idx_path = sub / "index.json"
        if not sub.is_dir() or not idx_path.is_file():
            continue
        try:
            idx = json.loads(idx_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        ov = idx.get("overall", {})
        entries.append({
            "run_id": sub.name,
            "generated_at": idx.get("generated_at"),
            "ocr_engine": idx.get("ocr_engine", "tesseract"),
            "ocr_dpi": idx.get("ocr_dpi", 144),
            "tier2_vlm_enabled": bool(idx.get("tier2_vlm_enabled", False)),
            "tier2_provider": idx.get("tier2_provider"),
            "tier2_model": idx.get("tier2_model"),
            "tier2_cells_escalated": idx.get("tier2_cells_escalated", 0),
            "tier2_cells_updated": idx.get("tier2_cells_updated", 0),
            "duration_s": idx.get("duration_s"),
            "pdf_count": idx.get("pdf_count", len(idx.get("documents", []))),
            "critical_matched": ov.get("critical_matched", 0),
            "critical_total": ov.get("critical_total", 0),
            "critical_accuracy": ov.get("critical_accuracy", 0.0),
            "core_scalar_matched": ov.get("core_scalar_matched", 0),
            "core_scalar_total": ov.get("core_scalar_total", 0),
        })
    payload = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "runs_dir": str(runs_dir),
        "run_count": len(entries),
        "latest_run_id": entries[0]["run_id"] if entries else None,
        "runs": entries,
    }
    try:
        (runs_dir / "runs_index.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass
    return payload


def export_run(
    *,
    pdf_dir: Path = DEFAULT_PDF_DIR,
    runs_dir: Path = DEFAULT_RUNS_DIR,
    ocr_engine: str = "tesseract",
    ocr_dpi: int = 144,
    enable_tier2_vlm: bool = False,
    conf_threshold: float = 90.0,
    requested_run_id: str | None = None,
    vlm_fn: Callable[[bytes, str], dict[str, Any]] | None = None,
    progress_cb: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    """Execute a full immutable run across all Logistics BoL PDFs and persist under runs/<run_id>/."""
    engine_name = (ocr_engine or "tesseract").strip().lower()
    if engine_name not in ("tesseract", "rapidocr"):
        raise ValueError(f"Unsupported ocr_engine: {ocr_engine!r}")
    dpi_val = int(ocr_dpi)
    if enable_tier2_vlm and vlm_fn is None and not detect_vlm_provider()["available"]:
        raise RuntimeError(
            "Tier-2 Vision LLM escalation is enabled, but no API key is set in the server environment. "
            "Export NOUS_API_KEY, OPENAI_API_KEY, or ANTHROPIC_API_KEY and restart server.py."
        )

    t0 = time.perf_counter()
    rid = requested_run_id or crawl_run_id(enable_tier2_vlm=enable_tier2_vlm, ocr_engine=engine_name, ocr_dpi=dpi_val)
    run_dir = runs_dir / rid
    if run_dir.exists():
        # Ensure strict immutability if two runs start within the same second
        rid = f"{rid}-{int(time.time() * 1000) % 1000:03d}"
        run_dir = runs_dir / rid
    run_dir.mkdir(parents=True, exist_ok=False)

    gt_dir = pdf_dir / "ground_truth"
    pdfs = sorted(pdf_dir.glob("bill_of_lading_*.pdf"))
    vlm_cfg = detect_vlm_provider()

    docs_index: list[dict[str, Any]] = []
    tot_cm = tot_ct = tot_sm = tot_st = tot_km = tot_kt = 0
    tot_t2_escalated = tot_t2_updated = 0

    for doc_i, pdf in enumerate(pdfs, start=1):
        stem = pdf.stem
        if progress_cb:
            progress_cb(doc_i - 1, len(pdfs), f"Processing {pdf.name}...")
        gt = gt_dir / f"{stem}.json"
        doc_dir = run_dir / stem
        crit_dir = doc_dir / "critical"
        cells_dir = doc_dir / "cells"
        crit_dir.mkdir(parents=True, exist_ok=True)
        cells_dir.mkdir(parents=True, exist_ok=True)

        res = extract_canonical_bol(
            pdf,
            conf_threshold=conf_threshold,
            ocr_engine=engine_name,
            ocr_dpi=dpi_val,
            enable_tier2_vlm=enable_tier2_vlm,
            vlm_fn=vlm_fn,
        )
        ver = verify_against_ground_truth(res, gt)
        res["verification"] = ver
        res["run_id"] = rid

        png_bytes, width, height = render_pdf_page(pdf, page=1)
        (doc_dir / "page.png").write_bytes(png_bytes)
        layout = detect_layout(png_bytes, width, height)
        render_red_overlay(png_bytes, layout, doc_dir / "overlay.png")

        cells_by_id = {c["id"]: c for c in res["cells"]}
        field_sources = res.get("field_sources", {})

        # 1. Write 1 JSON file per CRITICAL field
        critical_files: list[dict[str, Any]] = []
        crit_entries: list[dict[str, Any]] = []
        for r in ver["scalar_results"]:
            if r["critical"]:
                crit_entries.append({
                    "field": r["field"],
                    "kind": "scalar",
                    "type": r["type"],
                    "matched": r["matched"],
                    "expected": r["expected"],
                    "actual": r["actual"],
                })
        for crow in ver["container_results"]:
            for ck, cv in crow["fields"].items():
                if cv["critical"]:
                    crit_entries.append({
                        "field": f"container[{crow['row']}].{ck}",
                        "kind": "container",
                        "row": crow["row"],
                        "container_field": ck,
                        "matched": cv["matched"],
                        "expected": cv["expected"],
                        "actual": cv["actual"],
                    })

        for idx, entry in enumerate(crit_entries, start=1):
            src_id = field_sources.get(entry["field"])
            src_cell = cells_by_id.get(src_id) if src_id else None
            fname = f"{idx:02d}_{_slug(entry['field'])}.json"
            payload = {
                "run_id": rid,
                "index": idx,
                "total": len(crit_entries),
                "document": stem,
                **entry,
                "source_cell_id": src_id,
                "box_px": src_cell["box_px"] if src_cell else None,
                "box_xywh": src_cell["box_xywh"] if src_cell else None,
                "ocr_min_conf": src_cell["tier1_ocr"]["min_conf"] if src_cell else None,
                "ocr_mean_conf": src_cell["tier1_ocr"]["mean_conf"] if src_cell else None,
                "tier1_ocr_text": src_cell["tier1_ocr"]["text"] if src_cell else None,
                "tier2_vlm": src_cell["tier2_vlm"] if src_cell else None,
                "ocr_raw_text": src_cell["ocr"]["text"] if src_cell else None,
                "escalate_to_vlm": src_cell["escalate_to_vlm"] if src_cell else True,
            }
            (crit_dir / fname).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
            critical_files.append({
                "index": idx,
                "filename": fname,
                "field": entry["field"],
                "matched": entry["matched"],
                "source_cell_id": src_id,
                "box_px": payload["box_px"],
                "tier2_updated": bool(src_cell and src_cell.get("tier2_vlm") and src_cell["tier2_vlm"].get("changed")),
            })

        # 2. Write 1 JSON file per OpenCV-detected cell
        cell_files: list[dict[str, Any]] = []
        for idx, c in enumerate(res["cells"], start=1):
            fname = f"{idx:02d}_{c['id']}.json"
            payload = {
                "run_id": rid,
                "index": idx,
                "total": len(res["cells"]),
                "document": stem,
                "cell_id": c["id"],
                "col": c["col"],
                "subrow": c["subrow"],
                "reading_order": c["reading_order"],
                "box_px": c["box_px"],
                "box_xywh": c["box_xywh"],
                "mapped_fields": c["mapped_fields"],
                "escalate_to_vlm": c["escalate_to_vlm"],
                "tier1_ocr": c["tier1_ocr"],
                "tier2_vlm": c["tier2_vlm"],
                "ocr": c["ocr"],
            }
            (cells_dir / fname).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
            cell_files.append({
                "index": idx,
                "filename": fname,
                "cell_id": c["id"],
                "box_px": c["box_px"],
                "word_count": c["ocr"]["word_count"],
                "min_conf": c["tier1_ocr"]["min_conf"],
                "mapped_fields": c["mapped_fields"],
                "escalate_to_vlm": c["escalate_to_vlm"],
                "tier2_updated": bool(c.get("tier2_vlm") and c["tier2_vlm"].get("changed")),
            })

        res["critical_files"] = critical_files
        res["cell_files"] = cell_files
        (doc_dir / "result.json").write_text(json.dumps(res, indent=2) + "\n", encoding="utf-8")

        t2 = res.get("tier2_vlm", {})
        tot_t2_escalated += t2.get("cells_escalated", 0)
        tot_t2_updated += t2.get("cells_updated", 0)

        tot_cm += ver["critical_matched"]; tot_ct += ver["critical_total"]
        tot_sm += ver["core_scalar_matched"]; tot_st += ver["core_scalar_total"]
        tot_km += ver["container_fields_matched"]; tot_kt += ver["container_fields_total"]

        docs_index.append({
            "stem": stem,
            "pdf_name": pdf.name,
            "source_pdf": str(pdf),
            "carrier_name": res["fields"].get("carrier_name") or stem,
            "bl_number": res["fields"].get("bl_number"),
            "template_fingerprint": res["template_fingerprint"],
            "canvas": res["canvas"],
            "block_count": res["block_count"],
            "cell_count": res["cell_count"],
            "critical_matched": ver["critical_matched"],
            "critical_total": ver["critical_total"],
            "critical_accuracy": ver["critical_accuracy"],
            "core_scalar_matched": ver["core_scalar_matched"],
            "core_scalar_total": ver["core_scalar_total"],
            "core_scalar_accuracy": ver["core_scalar_accuracy"],
            "container_count_actual": ver["container_count_actual"],
            "container_count_expected": ver["container_count_expected"],
            "container_fields_matched": ver["container_fields_matched"],
            "container_fields_total": ver["container_fields_total"],
            "all_invariants_passed": res["all_invariants_passed"],
            "lint_score": res["lint_report"]["score"],
            "lint_passed": res["lint_report"]["passed"],
            "escalate_to_vlm_count": res["confidence_gate"]["escalate_to_vlm_count"],
            "tier2_cells_escalated": t2.get("cells_escalated", 0),
            "tier2_cells_updated": t2.get("cells_updated", 0),
        })
        if progress_cb:
            progress_cb(doc_i, len(pdfs), f"Finished {pdf.name} ({ver['critical_matched']}/{ver['critical_total']})")
        print(
            f"[{rid}] {stem:28s} -> {len(critical_files):2d} crit ({ver['critical_matched']}/{ver['critical_total']} = {ver['critical_accuracy']:.1%}), "
            f"{len(cell_files):2d} cells, t2_updated={t2.get('cells_updated', 0)}"
        )

    duration_s = round(time.perf_counter() - t0, 2)
    index_payload = {
        "run_id": rid,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "duration_s": duration_s,
        "run_dir": str(run_dir),
        "ocr_engine": engine_name,
        "ocr_dpi": dpi_val,
        "tier2_vlm_enabled": enable_tier2_vlm,
        "tier2_provider": (vlm_cfg["provider"] if vlm_fn is None else "custom") if enable_tier2_vlm else None,
        "tier2_model": (vlm_cfg["model"] if vlm_fn is None else "custom") if enable_tier2_vlm else None,
        "tier2_cells_escalated": tot_t2_escalated,
        "tier2_cells_updated": tot_t2_updated,
        "pdf_count": len(docs_index),
        "overall": {
            "critical_matched": tot_cm,
            "critical_total": tot_ct,
            "critical_accuracy": round(tot_cm / tot_ct, 4) if tot_ct else 1.0,
            "core_scalar_matched": tot_sm,
            "core_scalar_total": tot_st,
            "core_scalar_accuracy": round(tot_sm / tot_st, 4) if tot_st else 1.0,
            "container_fields_matched": tot_km,
            "container_fields_total": tot_kt,
        },
        "documents": docs_index,
    }
    (run_dir / "index.json").write_text(json.dumps(index_payload, indent=2) + "\n", encoding="utf-8")
    rebuild_runs_index(runs_dir)
    print(
        f"\nSaved immutable run -> {run_dir} ({duration_s}s) | "
        f"OVERALL critical={tot_cm}/{tot_ct} ({index_payload['overall']['critical_accuracy']:.1%})"
    )
    return index_payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run 3-layer BoL extraction across all Logistics PDFs into runs/<crawl_dir_timestamp>/.")
    parser.add_argument("--ocr-engine", choices=["tesseract", "rapidocr"], default="tesseract", help="Local Tier-1 OCR engine")
    parser.add_argument("--ocr-dpi", type=int, default=144, help="PNG render DPI for cell OCR crops (default 144)")
    parser.add_argument("--tier2-vlm", action="store_true", help="Enable Tier-2 Vision LLM escalation on low-conf cells")
    parser.add_argument("--conf-threshold", type=float, default=90.0)
    parser.add_argument("--run-id", default=None)
    args = parser.parse_args(argv)
    export_run(
        ocr_engine=args.ocr_engine,
        ocr_dpi=args.ocr_dpi,
        enable_tier2_vlm=args.tier2_vlm,
        conf_threshold=args.conf_threshold,
        requested_run_id=args.run_id,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
