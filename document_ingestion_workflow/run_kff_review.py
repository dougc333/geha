"""Run or resume the KFF visual-review workflow in one persistent run directory."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from PIL import Image

from crawl_dir.src.pipeline.claude_client import CLAUDE_MODEL
from crawl_dir.src.pipeline.artifact_io import atomic_json, sha256_file
from crawl_dir.src.pipeline.chunks import build_chunk_records, write_jsonl
from crawl_dir.src.pipeline.figure_segmentation import (
    _draw_segmentation_overlay,
    generate_page_html_with_corrected_figures,
    segment_charts_and_figures,
)
from crawl_dir.src.pipeline.model_client import use_model_provider
from crawl_dir.src.pipeline.scanned_ingestion import (
    _figure_chunk_provenance,
    _raw_chunks,
    _render_html,
    correct_with_claude,
    html_to_markdown,
    pdf_page_count,
    process_scanned_document,
    render_pdf_page_with_pymupdf,
    review_chart_html_with_claude,
)


DOCUMENT = (
    "files.kff.org/attachment/"
    "Employer-Health-Benefits-Survey-2025-Annual-Survey.pdf"
)
ROOT = Path(__file__).resolve().parents[1] / "crawl_dir"
NOUS_VISION_MODEL = "deepseek/deepseek-v4.1-flash-1017"
OPENAI_VISION_MODEL = "gpt-4.1"


def emit(event: dict) -> None:
    print(json.dumps(event, ensure_ascii=False), flush=True)


def materialize_bounding_boxes(
    source_png: Path,
    segment_dir: Path,
    bounding_box_json: Path,
) -> dict:
    """Create normal segmentation artifacts from trusted normalized box JSON."""
    payload = json.loads(bounding_box_json.read_text(encoding="utf-8"))
    if payload.get("coordinate_system") != "normalized_0_1000":
        raise ValueError("Bounding boxes must use normalized_0_1000 coordinates")
    proposed = payload.get("regions")
    if not isinstance(proposed, list) or not proposed:
        raise ValueError("Bounding-box JSON must contain at least one region")

    segment_dir.mkdir(parents=True, exist_ok=True)
    with Image.open(source_png) as opened:
        image = opened.convert("RGB")
    width, height = image.size
    seen: set[str] = set()
    regions: list[dict] = []
    for index, raw in enumerate(proposed, start=1):
        coordinates = [int(raw[name]) for name in ("x1", "y1", "x2", "y2")]
        x1, y1, x2, y2 = coordinates
        if not (0 <= x1 < x2 <= 1000 and 0 <= y1 < y2 <= 1000):
            raise ValueError(f"Invalid normalized region coordinates: {coordinates}")
        pixel_box = [
            round(x1 * width / 1000),
            round(y1 * height / 1000),
            round(x2 * width / 1000),
            round(y2 * height / 1000),
        ]
        supplied_pixel_box = raw.get("pixel_box")
        if supplied_pixel_box is not None:
            supplied = [int(value) for value in supplied_pixel_box]
            if len(supplied) != 4 or any(
                abs(actual - expected) > 2
                for actual, expected in zip(supplied, pixel_box)
            ):
                raise ValueError(
                    f"Stored pixel box {supplied} does not match the rendered page {pixel_box}"
                )
            pixel_box = supplied
        safe_id = re.sub(
            r"[^a-z0-9_-]+", "-", str(raw.get("id", "")).lower()
        ).strip("-") or f"visual-{index:02d}"
        if safe_id in seen:
            safe_id = f"visual-{index:02d}"
        seen.add(safe_id)
        filename = f"figure-{index:02d}-{safe_id}.png"
        image.crop(tuple(pixel_box)).save(segment_dir / filename)
        title = str(raw["title"])
        regions.append({
            "id": safe_id,
            "kind": str(raw["kind"]),
            "title": title,
            "reading_order": int(raw.get("reading_order", index)),
            "x1": x1,
            "y1": y1,
            "x2": x2,
            "y2": y2,
            "label": f"{index}: {title}",
            "pixel_box": pixel_box,
            "image": filename,
        })

    overlay = _draw_segmentation_overlay(image, regions)
    overlay.save(segment_dir / "figures-overlay.png")
    overlay.save(segment_dir.parent / "figures-overlay.png")
    verification = {
        "schema_version": 1,
        "model": payload.get("source_model"),
        "status": "passed",
        "method": "trusted_normalized_bounding_box_json",
        "max_iterations": 0,
        "iterations": [],
        "selected_iteration": 0,
        "verified_regions": regions,
        "source": str(bounding_box_json),
    }
    atomic_json(segment_dir / "segmentation-verification.json", verification)
    result = {
        "reason": "Trusted human-selected Gemini 4 Neon bounding boxes.",
        "regions": regions,
        "page_type": "chart_figure_regions",
        "segmentation_recommended": True,
        "coordinate_system": "normalized_0_1000",
        "source_image": str(source_png),
        "overlay": "figures-overlay.png",
        "page_overlay": "../figures-overlay.png",
        "tool_id": "chart_figure_crop_html_correction",
        "deterministic_frame_adjustments": [],
        "pdf_object_evidence": [],
        "obsolete_overlays_archived": [],
        "segmentation_verification": {
            "version": 1,
            "status": "passed",
            "selected_iteration": 0,
            "history": "segmentation-verification.json",
        },
    }
    atomic_json(segment_dir / "regions.json", result)
    return result


def rebuild_page_from_boxes(
    *,
    page_dir: Path,
    page: int,
    bounding_box_json: Path,
    model: str,
    max_figure_iterations: int,
    max_page_iterations: int,
) -> None:
    """Rebuild one cleared page without validating unrelated run pages."""
    source_pdf = page_dir / "source.pdf"
    if not source_pdf.is_file():
        raise FileNotFoundError(source_pdf)
    source_png = render_pdf_page_with_pymupdf(
        source_pdf,
        page_dir / "source.png",
        dpi=180,
    )
    segment_dir = page_dir / "segments"
    if segment_dir.exists():
        raise FileExistsError(
            f"Refusing to overwrite existing page segmentation: {segment_dir}"
        )
    segmentation = materialize_bounding_boxes(
        source_png,
        segment_dir,
        bounding_box_json,
    )
    candidate = generate_page_html_with_corrected_figures(
        source_png,
        segmentation,
        segment_dir,
        model,
        max_iterations=max_figure_iterations,
        event_sink=emit,
    )

    history: list[dict] = []
    verdict = "mismatch"
    for iteration in range(max_page_iterations):
        html_path = page_dir / f"iteration-{iteration:02d}.html"
        png_path = page_dir / f"iteration-{iteration:02d}.png"
        html_path.write_text(candidate, encoding="utf-8")
        _render_html(html_path, png_path)
        review = review_chart_html_with_claude(
            source_png,
            png_path,
            candidate,
            model,
        )
        record = {
            "iteration": iteration,
            "acceptance_basis": "visual_source_render_comparison",
            **review,
        }
        history.append(record)
        verdict = review["verdict"]
        emit({
            "type": "review",
            "page": page,
            "iteration": iteration,
            "verdict": verdict,
            "errors": review["errors"],
        })
        if verdict == "match" and not review["errors"]:
            break
        if verdict != "mismatch" or iteration + 1 == max_page_iterations:
            break
        candidate = correct_with_claude(
            source_png,
            png_path,
            candidate,
            review["errors"],
            model,
        )

    passed = verdict == "match" and not history[-1]["errors"]
    (page_dir / "final.html").write_text(candidate, encoding="utf-8")
    (page_dir / "page.md").write_text(
        html_to_markdown(candidate),
        encoding="utf-8",
    )
    atomic_json(page_dir / "review-history.json", history)
    atomic_json(page_dir / "page-manifest.json", {
        "page": page,
        "source_pdf": f"page-{page:03d}/source.pdf",
        "source_sha256": sha256_file(source_pdf),
        "status": "passed" if passed else "failed",
        "markdown": "page.md",
        "html": "final.html",
        "tool_id": "chart_figure_crop_html_correction",
        "table_ids": [],
        "provider_model": model,
        "bounding_boxes": bounding_box_json.name,
        "max_figure_iterations": max_figure_iterations,
        "max_page_iterations": max_page_iterations,
    })
    figure_chunk_path = export_page_figure_chunks(page_dir, page)
    emit({
        "type": "single_page_rebuild_complete",
        "page": page,
        "status": "passed" if passed else "failed",
        "page_iterations": len(history),
        "figure_chunks": str(figure_chunk_path),
        "run": str(page_dir),
    })
    if not passed:
        raise RuntimeError(
            f"Page {page} did not pass visual review after {len(history)} iterations"
        )


def export_page_figure_chunks(page_dir: Path, page: int) -> Path:
    """Write only complete figure semantic units with their source lineage."""
    run_dir = page_dir.parents[1]
    markdown = (page_dir / "page.md").read_text(encoding="utf-8")
    pages = [(page, markdown)]
    provenance = _figure_chunk_provenance(
        run_dir / "pages", pages, run_dir=run_dir,
    )
    raw = [
        chunk for chunk in _raw_chunks(pages, {page: []}, provenance)
        if chunk.get("provenance")
    ]
    source_reference_path = run_dir / "input" / "source-reference.json"
    source_reference = json.loads(source_reference_path.read_text(encoding="utf-8"))
    records = build_chunk_records(
        raw,
        document_id=run_dir.parent.name,
        document_version="2025",
        plan_year=2025,
        source_sha256=str(source_reference["sha256"]),
    )
    destination = page_dir / "figure-chunks.jsonl"
    write_jsonl(destination, records)
    return destination


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--run-id",
        default="kff-2025-visual-human-review",
        help="Persistent run directory name; reuse the same value for later iterations.",
    )
    parser.add_argument(
        "--provider", choices=("anthropic", "openai", "nous"), default="openai"
    )
    parser.add_argument(
        "--model",
        help="Override the provider's default vision model.",
    )
    parser.add_argument(
        "--max-figure-iterations",
        type=int,
        choices=range(1, 7),
        default=6,
        help="Maximum correction/review iterations per detected figure (default: 6).",
    )
    parser.add_argument(
        "--max-page-iterations",
        type=int,
        choices=range(1, 7),
        default=6,
        help="Maximum render/review iterations for the assembled page (default: 6).",
    )
    parser.add_argument(
        "--bounding-box-json",
        type=Path,
        help="Trusted normalized box JSON used instead of model box detection.",
    )
    parser.add_argument(
        "--repair-page",
        type=int,
        help="Regenerate one page's figure segments in the existing run directory.",
    )
    parser.add_argument(
        "--start-page",
        type=int,
        default=1,
        help="Reuse earlier completed pages and resume normal processing at this page.",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=4,
        help="Number of pages to process concurrently (default: 4).",
    )
    args = parser.parse_args()

    source = ROOT / "raw" / "benefits_research" / DOCUMENT
    model = args.model or {
        "anthropic": CLAUDE_MODEL,
        "openai": OPENAI_VISION_MODEL,
        "nous": NOUS_VISION_MODEL,
    }[args.provider]
    visual_pages = list(range(1, pdf_page_count(source) + 1))

    def generate(source_png, segmentation, segment_dir, selected_model):
        return generate_page_html_with_corrected_figures(
            source_png,
            segmentation,
            segment_dir,
            selected_model,
            max_iterations=args.max_figure_iterations,
            event_sink=emit,
        )

    def segment(source_png, segment_dir, selected_model, layout_hint):
        if args.bounding_box_json is not None:
            return materialize_bounding_boxes(
                source_png,
                segment_dir,
                args.bounding_box_json.resolve(),
            )
        return segment_charts_and_figures(
            source_png,
            segment_dir,
            selected_model,
            layout_hint,
            require_pdf_object_geometry=True,
        )

    with use_model_provider(args.provider):
        if args.repair_page is not None:
            if args.bounding_box_json is None:
                raise ValueError("--repair-page requires --bounding-box-json")
            page_dir = (
                ROOT / "runs" / "benefits_research" /
                "files.kff.org--attachment--Employer-Health-Benefits-Survey-2025-Annual-Survey" /
                args.run_id / "pages" / f"page-{args.repair_page:03d}"
            )
            rebuild_page_from_boxes(
                page_dir=page_dir,
                page=args.repair_page,
                bounding_box_json=args.bounding_box_json.resolve(),
                model=model,
                max_figure_iterations=args.max_figure_iterations,
                max_page_iterations=args.max_page_iterations,
            )
            return
        output = process_scanned_document(
            root=ROOT,
            family="benefits_research",
            document=DOCUMENT,
            document_version="2025",
            model=model,
            max_corrections=args.max_page_iterations - 1,
            reviewer=review_chart_html_with_claude,
            page_segmenter=segment,
            segmented_generator=generate,
            segmentation_layout_hint=(
                "KFF Employer Health Benefits Survey with chapter pages, statistical tables, "
                "exhibits, charts, legends, notes, and source lines."
            ),
            additional_visual_pages=visual_pages,
            requested_run_id=args.run_id,
            event_sink=emit,
            reuse_existing_run=True,
            human_review_after_all_pages=True,
            process_pages=(
                [args.repair_page]
                if args.repair_page is not None
                else (
                    list(range(args.start_page, len(visual_pages) + 1))
                    if args.start_page > 1
                    else None
                )
            ),
            parallel_workers=args.workers,
        )
    print(output)


if __name__ == "__main__":
    main()
