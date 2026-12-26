#!/usr/bin/env python3
"""Benchmark Qwen3.5 MLX multimodal models (0.8B / 2B / 4B) locally on Apple Silicon:

1. Cell-crop literal OCR on the 4 exact failure cells from Tesseract & RapidOCR.
2. Optional 1-call full-page structured JSON extraction on the native embedded PNG
   of Logistics BoLs, verified directly against ocr-mini-bench ground_truth.
"""

from __future__ import annotations

import argparse
import gc
import io
import json
import re
import time
from pathlib import Path
from typing import Any

import pymupdf
from PIL import Image, ImageOps

from bol_extractor import VLM_LITERAL_OCR_PROMPT
from template_compiler import render_pdf_page
from verify_ground_truth import verify_against_ground_truth

HERE = Path(__file__).resolve().parent
LOGISTICS_DIR = Path("/Users/dc/ocr-mini-bench/bench_documents/Logistics")
GT_DIR = LOGISTICS_DIR / "ground_truth"
TESS_RUN = HERE / "runs" / "2026-12-15T060838Z-tier1"

DEFAULT_MODELS = [
    "mlx-community/Qwen3.5-0.8B-MLX-8bit",
    "mlx-community/Qwen3.5-2B-MLX-4bit",
    "mlx-community/Qwen3.5-4B-MLX-4bit",
]

HARD_CELLS = [
    ("bill_of_lading_indian", "b6_c4", ["20,340", "11,760"]),
    ("bill_of_lading_indian", "b2_c5", ["CONSIGNEE", "BuildMat Solutions"]),
    ("bill_of_lading_atlantic", "b7_c3", ["HS CODE: 38124744", "38129216", "38123137"]),
    ("bill_of_lading_alt_1", "b1_c3", ["BL232472785", "MRDN"]),
]

FULL_PAGE_JSON_PROMPT = """Extract this Bill of Lading into a single valid JSON object with NO markdown fences and NO commentary.
Use this exact schema (use null if a field is not present on the form):
{
  "fields": {
    "document_id": "string (same as bl_number)",
    "bl_number": "string",
    "booking_number": "string or null",
    "carrier_name": "string or null",
    "scac": "4-letter string or null",
    "shipper_name": "string or null",
    "shipper_address": "string or null",
    "consignee_name": "string or null",
    "consignee_address": "string or null",
    "notify_party_name": "string or null",
    "notify_party_address": "string or null",
    "vessel": "string or null",
    "voyage": "string or null",
    "port_of_loading": "string or null",
    "port_of_discharge": "string or null",
    "place_of_receipt": "string or null",
    "place_of_delivery": "string or null",
    "freight_terms": "PREPAID or COLLECT or null",
    "date_of_issue": "string or null",
    "place_of_issue": "string or null",
    "total_packages": "integer or null"
  },
  "containers": [
    {
      "container_no": "string",
      "seal_no": "string or null",
      "number_of_packages": "integer or null",
      "gross_weight": "number or null",
      "measurement": "number or null",
      "hs_code": "string or null"
    }
  ]
}
Transcribe every digit, weight, container number, and HS code with 100% literal accuracy."""


def extract_native_page_png(pdf_path: Path, out_path: Path) -> Path:
    """Extract embedded raster image at native pixels (zero resampling blur) if present, else render 144 DPI."""
    with pymupdf.open(pdf_path) as doc:
        page = doc[0]
        imgs = page.get_images(full=True)
        if len(page.get_text("text").strip()) < 30 and len(imgs) == 1:
            info = doc.extract_image(imgs[0][0])
            im = Image.open(io.BytesIO(info["image"])).convert("RGB")
            im.save(out_path, format="PNG")
            return out_path
    png_bytes, _, _ = render_pdf_page(pdf_path, page=1, dpi=144)
    out_path.write_bytes(png_bytes)
    return out_path


def crop_hard_cell(stem: str, cell_id: str, out_path: Path) -> Path:
    res = json.loads((TESS_RUN / stem / "result.json").read_text(encoding="utf-8"))
    cell = next(c for c in res["cells"] if c["id"] == cell_id)
    lw, lh = res["canvas"]["width"], res["canvas"]["height"]
    pdf_path = LOGISTICS_DIR / f"{stem}.pdf"

    # Crop directly from the native embedded PNG (zero resampling blur!)
    native_path = out_path.parent / f"{stem}_native.png"
    if not native_path.is_file():
        extract_native_page_png(pdf_path, native_path)
    im = Image.open(native_path).convert("RGB")
    nw, nh = im.size
    sx, sy = nw / lw, nh / lh
    x0, y0, x1, y1 = cell["box_px"]
    cx0 = max(0, int(round(x0 * sx)) + 2)
    cy0 = max(0, int(round(y0 * sy)) + 2)
    cx1 = min(nw, int(round(x1 * sx)) - 2)
    cy1 = min(nh, int(round(y1 * sy)) - 2)
    crop = ImageOps.expand(im.crop((cx0, cy0, cx1, cy1)), border=12, fill=(255, 255, 255))
    crop.save(out_path, format="PNG")
    return out_path


def _clean_think(text: str) -> str:
    # Strip any <think>...</think> reasoning block if Qwen3.5 emits one
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    cleaned = re.sub(r"^```(?:json|text)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


def run_mlx_vlm(model: Any, processor: Any, config: Any, image_path: Path, prompt: str, max_tokens: int = 512) -> tuple[str, float]:
    from mlx_vlm import generate
    from mlx_vlm.prompt_utils import apply_chat_template

    # Disable thinking mode via enable_thinking=False if supported by the tokenizer template
    try:
        formatted = apply_chat_template(
            processor,
            config,
            prompt,
            num_images=1,
            enable_thinking=False,
        )
    except TypeError:
        formatted = apply_chat_template(processor, config, prompt, num_images=1)

    t0 = time.perf_counter()
    out = generate(
        model,
        processor,
        formatted,
        [str(image_path)],
        max_tokens=max_tokens,
        temperature=0.0,
        verbose=False,
    )
    dt = time.perf_counter() - t0
    raw = out.text if hasattr(out, "text") else str(out)
    return _clean_think(raw), dt


def benchmark_model(model_id: str, work_dir: Path, run_full_page: bool = True) -> dict[str, Any]:
    import mlx.core as mx
    from mlx_vlm import load
    from mlx_vlm.utils import load_config

    print(f"\n==================== {model_id} ====================", flush=True)
    t_load0 = time.perf_counter()
    model, processor = load(model_id)
    config = load_config(model_id)
    load_s = round(time.perf_counter() - t_load0, 2)
    print(f"Loaded in {load_s}s", flush=True)

    cell_results: list[dict[str, Any]] = []
    for stem, cid, must_contain in HARD_CELLS:
        crop_path = crop_hard_cell(stem, cid, work_dir / f"{stem}_{cid}.png")
        text, dt = run_mlx_vlm(model, processor, config, crop_path, VLM_LITERAL_OCR_PROMPT, max_tokens=256)
        hits = [tok for tok in must_contain if tok.upper() in text.upper()]
        passed = len(hits) == len(must_contain)
        cell_results.append({
            "doc": stem,
            "cell": cid,
            "passed": passed,
            "matched_tokens": f"{len(hits)}/{len(must_contain)}",
            "latency_s": round(dt, 2),
            "text_preview": text[:140],
        })
        print(
            f"  [CELL {'PASS' if passed else 'FAIL'}] {stem} {cid:5s} ({dt:4.2f}s) "
            f"hits={len(hits)}/{len(must_contain)} | {text.replace(chr(10), ' / ')[:110]}",
            flush=True,
        )

    full_page_res: dict[str, Any] | None = None
    if run_full_page:
        stem = "bill_of_lading_indian"
        native_png = extract_native_page_png(LOGISTICS_DIR / f"{stem}.pdf", work_dir / f"{stem}_native.png")
        raw_json, dt = run_mlx_vlm(model, processor, config, native_png, FULL_PAGE_JSON_PROMPT, max_tokens=1200)
        parsed = None
        ver = None
        err = None
        try:
            m = re.search(r"\{.*\}", raw_json, re.S)
            parsed = json.loads(m.group(0) if m else raw_json)
            if "fields" not in parsed:
                parsed = {"fields": parsed, "containers": parsed.get("containers", [])}
            ver = verify_against_ground_truth(parsed, GT_DIR / f"{stem}.json")
            print(
                f"  [FULL-PAGE 1-CALL] {stem} ({dt:.2f}s) -> "
                f"crit={ver['critical_matched']}/{ver['critical_total']} ({ver['critical_accuracy']:.1%}) | "
                f"core={ver['core_scalar_matched']}/{ver['core_scalar_total']} ({ver['core_scalar_accuracy']:.1%}) | "
                f"cont={ver['container_fields_matched']}/{ver['container_fields_total']}",
                flush=True,
            )
            if ver["missed_critical"]:
                print(f"    missed_critical: {ver['missed_critical']}", flush=True)
        except Exception as exc:  # noqa: BLE001
            err = str(exc)
            print(f"  [FULL-PAGE JSON ERR] ({dt:.2f}s): {exc} | raw={raw_json[:200]!r}", flush=True)
        full_page_res = {
            "doc": stem,
            "latency_s": round(dt, 2),
            "error": err,
            "critical": f"{ver['critical_matched']}/{ver['critical_total']}" if ver else None,
            "critical_accuracy": ver["critical_accuracy"] if ver else None,
            "core": f"{ver['core_scalar_matched']}/{ver['core_scalar_total']}" if ver else None,
            "containers": f"{ver['container_fields_matched']}/{ver['container_fields_total']}" if ver else None,
            "missed_critical": ver["missed_critical"] if ver else None,
        }

    del model, processor
    gc.collect()
    try:
        mx.clear_cache()
    except Exception:
        pass

    return {
        "model_id": model_id,
        "load_s": load_s,
        "cells_passed": sum(1 for r in cell_results if r["passed"]),
        "cells_total": len(cell_results),
        "cell_results": cell_results,
        "full_page": full_page_res,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", nargs="+", default=DEFAULT_MODELS)
    parser.add_argument("--no-full-page", action="store_true")
    parser.add_argument("--out", type=Path, default=HERE / "runs" / "qwen35_mlx_benchmark.json")
    args = parser.parse_args()

    work_dir = Path("/tmp/qwen35_mlx_bench")
    work_dir.mkdir(parents=True, exist_ok=True)

    summary = []
    for mid in args.models:
        summary.append(benchmark_model(mid, work_dir, run_full_page=not args.no_full_page))

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"\nSaved benchmark -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
