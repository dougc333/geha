"""SSE backend for the public-document ingestion demo."""

from __future__ import annotations

import asyncio
import functools
import json
import os
import threading
import traceback
import uuid
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from aiohttp import web
from botocore.exceptions import BotoCoreError, ClientError

from crawl_dir.src.ingestion_mcp import ROOT, download_public_pdf
from crawl_dir.src.pipeline.scanned_ingestion import (
    image_only_pages,
    detect_visual_figure_pages,
    pdf_page_count,
    process_scanned_document,
    render_pdf_page_with_pymupdf,
    render_pdf_viewer_with_playwright_chromium,
    review_chart_html_with_claude,
)
from crawl_dir.src.pipeline.claude_client import CLAUDE_MODEL, claude_credentials_available
from crawl_dir.src.pipeline.model_client import use_model_provider
from crawl_dir.src.pipeline.figure_specs import (
    TOOL_ID as FIGURE_SPEC_TOOL_ID,
    make_spec_generator,
    make_spec_segmenter,
    spec_pages,
    spec_reviewer,
)
from crawl_dir.src.pipeline.figure_segmentation import (
    generate_page_html_with_corrected_figures,
    segment_charts_and_figures,
)
from document_ingestion_workflow.bill_of_lading_workflow import (
    BILL_OF_LADING_OCR_EFFORT,
    BILL_OF_LADING_OCR_MODEL,
    GRAPH_PROGRAM as BILL_OF_LADING_GRAPH_PROGRAM,
    correct_bill_of_lading_cells,
    generate_bill_of_lading_html_from_schema,
    review_bill_of_lading,
    segment_bill_of_lading_with_schema,
    verify_bill_of_lading_fields,
    BILL_OF_LADING_LAYOUTS,
    draw_bill_of_lading_layout_on_pdf,
    use_bill_of_lading_layout,
)
from PDF_processing.bill_lading.alt_2 import react_workflow as alt2_workflow
from document_ingestion_workflow.bill_of_lading_geometry import check_segmentation, record_in_qc
from document_ingestion_workflow.job_queue import ElasticJobQueue
from document_ingestion_workflow.mock_llm import SavedRunMockLLM, mock_llm_enabled
from document_ingestion_workflow.run_store import RunStore

DEFAULT_DOCUMENT = "coverage-policies/geha-coverage-policy-datroway.pdf"
# Bill-of-lading segment text review still calls OpenAI.
OPENAI_MODEL = "gpt-4.1-mini"
OPENAI_VISION_MODEL = "gpt-4.1"
NOUS_VISION_MODEL = "qwen/qwen3-vl-235b-a22b-instruct"
VISION_MODELS = {
    "anthropic": CLAUDE_MODEL,
    "openai": OPENAI_VISION_MODEL,
    "nous": NOUS_VISION_MODEL,
}
DEMO_DOCUMENTS = {
    DEFAULT_DOCUMENT: {
        "title": "Datroway",
        "family": "coverage-policies",
        "filename": "geha-coverage-policy-datroway.pdf",
        "document_version": "demo-2026-10-09",
        "layout_kind": "mixed_policy",
    },
    "coverage-policies/geha-coverage-policy-elrexfio.pdf": {
        "title": "Elrexfio",
        "family": "coverage-policies",
        "filename": "geha-coverage-policy-elrexfio.pdf",
        "document_version": "demo-2026-10-09",
        "layout_kind": "mixed_policy",
    },
    "coverage-policies/geha-coverage-policy-bendamustine.pdf": {
        "title": "Bendamustine",
        "family": "coverage-policies",
        "filename": "geha-coverage-policy-bendamustine.pdf",
        "document_version": "demo-2026-10-09",
        "layout_kind": "native_text_report",
    },
    "forms/bill-of-lading.pdf": {
        "title": "Bill of lading",
        "family": "forms",
        "filename": "bill-of-lading.pdf",
        "document_version": "synthetic-demo-2026-09-27",
        "layout_kind": "dense_form",
        "workflow": "bill_of_lading_schema_graph",
        "local_fixture": True,
        "layout_hint": (
            "Bill of lading with header, shipper/consignee fields, routing fields, "
            "container/cargo grid, freight charges, totals, terms, and signature areas."
        ),
    },
    "forms/bill_of_lading_alt_2.pdf": {
        "title": "Bill of lading alt 2",
        "family": "forms",
        "filename": "bill_of_lading_alt_2.pdf",
        "document_version": "synthetic-alt-2-2026-11-20",
        "layout_kind": "dense_form",
        "workflow": "bill_of_lading_alt_2",
        "local_fixture": True,
        "layout_hint": "Hemisphere bill of lading; one four-column cargo row and blank freight charges.",
    },
    "research/ey-limra-workforce-benefits-study-final-2025.pdf": {
        "title": "EY workforce benefits",
        "family": "research",
        "filename": "ey-limra-workforce-benefits-study-final-2025.pdf",
        "document_version": "2025",
        "layout_kind": "hybrid_figure_report",
        "local_fixture": True,
        "source_status": "Local public research report",
        "figure_specs": "../bounding_box/annotations/research/ey-limra-workforce-benefits-study-final-2025/figure-specs",
    },
    "benefits_research/files.kff.org/attachment/Employer-Health-Benefits-Survey-2025-Annual-Survey.pdf": {
        "title": "2025 Employer Health Benefits Survey",
        "family": "benefits_research",
        "filename": "files.kff.org/attachment/Employer-Health-Benefits-Survey-2025-Annual-Survey.pdf",
        "document_version": "2025",
        "layout_kind": "hybrid_figure_report",
        "local_fixture": True,
        "source_status": "Local public KFF research report",
        "reuse_run_dir": True,
        "human_review_after_all_pages": True,
        "layout_hint": (
            "KFF Employer Health Benefits Survey with chapter pages, statistical tables, "
            "exhibits, charts, legends, notes, and source lines."
        ),
    },
}
UI_DIST = Path(__file__).parent / "ui" / "dist"
ALLOWED_ARTIFACT_ROOTS = tuple((ROOT / name).resolve() for name in ("raw", "runs"))
SERVER_INSTANCE_ID = uuid.uuid4().hex


@dataclass
class DemoRun:
    run_id: str
    events: list[dict[str, Any]] = field(default_factory=list)
    complete: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock)

    def emit(self, event: dict[str, Any]) -> None:
        with self.lock:
            self.events.append({
                **event,
                "seq": len(self.events) + 1,
                "at": datetime.now(timezone.utc).isoformat(),
            })

    def finish(self) -> None:
        with self.lock:
            self.complete = True

    def snapshot(self, offset: int) -> tuple[list[dict[str, Any]], bool]:
        with self.lock:
            return self.events[offset:], self.complete


class RunEventSink(Protocol):
    run_id: str

    def emit(self, event: dict[str, Any]) -> None: ...

    def finish(self) -> None: ...


class ScreenshotToolRouter:
    """Choose the safest local PDF renderer for the requested evidence type."""

    PROFILES = [
        {
            "id": "pymupdf",
            "name": "PyMuPDF page rasterizer",
            "estimated_latency_ms": "50–300",
            "cost_usd_per_page": 0.0,
            "strength": "Exact page-only pixels; no browser controls",
        },
        {
            "id": "playwright_chromium",
            "name": "Playwright + Google Chrome",
            "estimated_latency_ms": "1,000–4,000",
            "cost_usd_per_page": 0.0,
            "strength": "Captures Chrome PDF-viewer behavior",
        },
    ]

    def __init__(self, run: RunEventSink) -> None:
        self.run = run

    def choose(self) -> tuple[str, Any]:
        chrome_available = bool(shutil.which("Google Chrome") or
            Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome").exists())
        profiles = [
            {**profile, "available": profile["id"] == "pymupdf" or chrome_available}
            for profile in self.PROFILES
        ]
        self.run.emit({"type": "screenshot_tools_considered", "tools": profiles,
                       "requirement": "authoritative page-only evidence"})
        selected = "pymupdf"
        reason = (
            "Selected PyMuPDF because visual review requires exact page-only pixels; "
            "Chrome can add viewer margins or controls and has higher startup latency."
        )
        self.run.emit({"type": "screenshot_tool_selected", "tool": selected,
                       "reason": reason})
        return selected, render_pdf_page_with_pymupdf


class LayoutToolRouter:
    """Choose among the extraction workflows used by the demo documents."""

    PROFILES = [
        {
            "id": "native_pdf_text_structure",
            "name": "Native PDF text + structure",
            "estimated_latency": "local parsing; no generation call",
            "incremental_cost": "$0 model cost",
            "strength": "Uses embedded PDF text plus deterministic table extraction",
            "runs": "Docling native export (scanned_ingestion._native_page_exports); no model",
        },
        {
            "id": "whole_page_semantic_html",
            "name": "Whole-page semantic HTML",
            "estimated_latency": "HTML generation + bounded visual correction loop",
            "incremental_cost": "vision generation/review/correction calls",
            "strength": "Preserves complete page composition, charts, tables, and reading order",
            "runs": "scanned_ingestion.py: generate/review/correct with the selected vision model",
        },
        {
            "id": "chart_figure_crop_html_correction",
            "name": "Chart/figure crop HTML correction (figure_segmentation)",
            "estimated_latency": "bounding boxes + up to 6 correction passes per visual",
            "incremental_cost": "vision segmentation, generation, review, and correction calls",
            "strength": "Auditable crop PNGs and per-figure attempts/errors before page assembly",
            "runs": ("figure_segmentation.py: the selected vision model finds figure boxes, writes HTML, "
                     "reviews and corrects it; fallback when a figure report has no specs"),
        },
        {
            "id": "bill_of_lading_named_cell_ocr",
            "name": "Bill of Lading named-cell OCR",
            "estimated_latency": "8 structured OCR calls + deterministic build",
            "incremental_cost": "8 vision OCR calls; no layout-generation call",
            "strength": "Literal named-cell records drive deterministic HTML assembly",
            "program": str(BILL_OF_LADING_GRAPH_PROGRAM),
            "runs": ("bill_of_lading_workflow.py: named-cell OCR with "
                     f"{BILL_OF_LADING_OCR_MODEL}, effort={BILL_OF_LADING_OCR_EFFORT}; "
                     f"segment text review with {OPENAI_MODEL}"),
        },
        {
            "id": FIGURE_SPEC_TOOL_ID,
            "name": "Authored figure specs (no model)",
            "estimated_latency": "local render + native-text verification",
            "incremental_cost": "$0 model cost",
            "strength": "Spec values/labels checked against PDF text; deterministic semantic HTML",
            "runs": "figure_specs.py: annotations/<doc>/figure-specs/page-NNN.json; no model",
        },
    ]

    def __init__(self, run: RunEventSink, layout_kind: str, workflow: str | None = None,
                 specs_dir: Path | None = None) -> None:
        self.run = run
        self.layout_kind = layout_kind
        self.workflow = workflow
        self.specs_dir = specs_dir
        self.spec_pages = spec_pages(specs_dir) if specs_dir and specs_dir.is_dir() else []
        self.selected: str | None = None

    def choose(self) -> tuple[Any | None, Any | None]:
        self.run.emit({
            "type": "layout_tools_considered",
            "tools": [
                {**profile, "available": (
                    self.layout_kind in {"native_text_report", "hybrid_figure_report"}
                    if profile["id"] == "native_pdf_text_structure"
                    else self.layout_kind in {"hybrid_figure_report", "mixed_policy"}
                    if profile["id"] == "whole_page_semantic_html"
                    else self.layout_kind == "hybrid_figure_report"
                    if profile["id"] == "chart_figure_crop_html_correction"
                    else self.workflow == "bill_of_lading_schema_graph"
                    if profile["id"] == "bill_of_lading_named_cell_ocr"
                    else bool(self.spec_pages)
                    if profile["id"] == FIGURE_SPEC_TOOL_ID
                    else True
                )}
                for profile in self.PROFILES
            ],
            "observed_layout": self.layout_kind,
        })
        if self.layout_kind == "hybrid_figure_report" and self.spec_pages:
            selected = FIGURE_SPEC_TOOL_ID
            reason = (
                f"Authored figure specs exist for {len(self.spec_pages)} pages "
                f"({self.specs_dir.name}). Verify every printed value and label against native "
                "PDF text inside each figure box and render semantic HTML without a model; "
                "pages without specs use native PDF text."
            )
            callbacks = (make_spec_segmenter(self.specs_dir),
                         make_spec_generator(self.specs_dir, event_sink=self.run.emit))
        elif self.layout_kind == "hybrid_figure_report":
            selected = "chart_figure_crop_html_correction"
            reason = (
                "The report uses designed layouts, tables, infographics, photography, and charts "
                "throughout. Detect each chart/figure, save its labeled crop and overlay, "
                "correct its semantic HTML for at most six passes, record every error, then assemble "
                "and verify the complete page HTML."
            )
            def generate_figures_with_trace(source_png, segmentation, segment_dir, model):
                return generate_page_html_with_corrected_figures(
                    source_png, segmentation, segment_dir, model,
                    max_iterations=6, event_sink=self.run.emit,
                )

            callbacks = segment_charts_and_figures, generate_figures_with_trace
        elif self.layout_kind == "native_text_report":
            selected = "native_pdf_text_structure"
            reason = (
                "The PDF contains embedded text on every page. Use local native-text and "
                "table extraction without a vision-generation call."
            )
            callbacks = None, None
        elif self.workflow == "bill_of_lading_alt_2":
            selected = "bill_of_lading_named_cell_ocr"
            reason = "Alt 2 uses its reviewed named-cell geometry and Claude OCR."
            def generate_alt2_with_trace(source_png, segmentation, segment_dir, model):
                return alt2_workflow.generate(source_png, segmentation, segment_dir, model,
                                              event_sink=self.run.emit)
            callbacks = with_geometry_check(alt2_workflow.segment), generate_alt2_with_trace
        elif self.workflow == "bill_of_lading_schema_graph":
            selected = "bill_of_lading_named_cell_ocr"
            reason = (
                "The source matches the curated Bill of Lading fixture. Use its versioned "
                "eight-block schema, extract literal named-cell records, and assemble HTML "
                "deterministically instead of asking a model to recreate the layout."
            )
            def generate_with_trace(source_png, segmentation, segment_dir, model):
                return generate_bill_of_lading_html_from_schema(
                    source_png, segmentation, segment_dir, model,
                    event_sink=self.run.emit,
                )

            callbacks = with_geometry_check(segment_bill_of_lading_with_schema), generate_with_trace
        else:
            selected = "whole_page_semantic_html"
            reason = "The page is primarily policy content; whole-page context is more useful."
            callbacks = None, None
        self.selected = selected
        self.run.emit({"type": "layout_tool_selected", "tool": selected, "reason": reason})
        return callbacks


def with_geometry_check(segmenter):
    """Validate the schema boxes against the printed rules right after a bill-of-lading segmentation."""
    @functools.wraps(segmenter)
    def segment(source_png, output_dir, model, layout_hint=""):
        segmentation = segmenter(source_png, output_dir, model, layout_hint)
        check_segmentation(Path(source_png), segmentation, Path(output_dir))
        return segmentation
    return segment


class IngestionDemoAgent:
    """Runs the real downloader and scanned-page correction workflow."""

    def __init__(self, run: RunEventSink, document: str, delay_seconds: float = 5,
                 provider: str = "anthropic",
                 layout: str = "gpt4o_only_8block_ocr.py",
                 source_run_id: str | None = None,
                 use_mock_llm: bool | None = None) -> None:
        self.run = run
        self.document = document
        self.config = DEMO_DOCUMENTS[document]
        self.delay_seconds = delay_seconds
        if provider not in VISION_MODELS:
            raise ValueError(f"Unknown vision provider: {provider}")
        self.provider = provider
        if layout not in BILL_OF_LADING_LAYOUTS:
            raise ValueError(f"Unknown bill-of-lading layout: {layout}")
        self.layout = (BILL_OF_LADING_LAYOUTS[2] if self.config.get("workflow") == "bill_of_lading_alt_2"
                       else layout)
        self.vision_model = VISION_MODELS[provider]
        self.source_run_id = source_run_id
        self.use_mock_llm = mock_llm_enabled() if use_mock_llm is None else use_mock_llm

    def execute(self) -> None:
        try:
            self.run.emit({"type": "agent_started", "document": self.document,
                           "title": self.config["title"], "provider": self.provider,
                           "vision_model": self.vision_model,
                           "mock_llm": self.use_mock_llm,
                           "layout": self.layout if self.config.get("workflow") in {"bill_of_lading_schema_graph", "bill_of_lading_alt_2"} else None})
            source = ROOT / "raw" / self.document
            if self.config.get("local_fixture") or (self.use_mock_llm and source.is_file()):
                if not source.is_file():
                    raise FileNotFoundError(source)
                self.run.emit({"type": "source_ready", "status": self.config.get(
                                   "source_status", "Local cached PDF (mock LLM mode)" if self.use_mock_llm else "Local synthetic fixture"),
                               "destination": str(source)})
            else:
                self.run.emit({"type": "tool_selected", "tool": "download_public_pdf",
                               "reason": "Acquire the manifest-pinned public source document."})
                download = download_public_pdf(self.document, confirm=True)
                self.run.emit({"type": "download_complete", **download})
            native_figure_report = self.config["layout_kind"] == "hybrid_figure_report"
            native_text_report = self.config["layout_kind"] == "native_text_report"
            specs_dir = ((ROOT / self.config["figure_specs"]).resolve()
                         if self.config.get("figure_specs") else None)
            if specs_dir is not None and not spec_pages(specs_dir):
                raise RuntimeError(f"Required authored figure specs are missing: {specs_dir}")
            self.run.emit({
                "type": "tool_selected",
                "tool": ("ingest_native_pdf_with_visual_figures"
                         if native_figure_report else "ingest_scanned_pdf"),
                "reason": (
                    "Rebuild the designed report's figure pages as semantic HTML and verify "
                    "them before assembling the candidate."
                    if native_figure_report else
                    "Use embedded PDF text and deterministic Docling table extraction; no "
                    "LLM generation call is required."
                    if native_text_report else
                    "The PDF may contain image-only pages requiring reconstruction."
                ),
            })
            renderer_name, renderer = ScreenshotToolRouter(self.run).choose()
            router = LayoutToolRouter(
                self.run, self.config["layout_kind"], self.config.get("workflow"), specs_dir
            )
            page_segmenter, segmented_generator = router.choose()
            is_bill_of_lading = self.config.get("workflow") in {"bill_of_lading_schema_graph", "bill_of_lading_alt_2"}
            authored_specs = router.selected == FIGURE_SPEC_TOOL_ID
            visual_pages: list[int] = []
            if is_bill_of_lading:
                # Named-cell OCR requires page pixels even when PDF metadata or a
                # stray text object makes image_only_pages() return false.
                visual_pages = list(range(1, pdf_page_count(source) + 1))
                self.run.emit({"type": "visual_pages_selected", "pages": visual_pages,
                               "count": len(visual_pages),
                               "method": "all pages in named-cell bill-of-lading workflow"})
            elif authored_specs:
                visual_pages = router.spec_pages
                self.run.emit({"type": "visual_pages_selected", "pages": visual_pages,
                               "count": len(visual_pages),
                               "method": "pages with authored figure specs"})
            elif self.config["layout_kind"] == "hybrid_figure_report":
                visual_pages = list(range(1, pdf_page_count(source) + 1))
                self.run.emit({"type": "visual_pages_selected", "pages": visual_pages,
                               "count": len(visual_pages),
                               "method": "all pages in designed research report"})
            mock_llm: SavedRunMockLLM | None = None
            if self.use_mock_llm:
                document_id = "--".join(Path(self.config["filename"]).with_suffix("").parts)
                mock_llm = SavedRunMockLLM(
                    ROOT,
                    self.config["family"],
                    document_id,
                    source_run_id=self.source_run_id,
                    allow_unfinished=bool(self.config.get("reuse_run_dir")),
                    exclude_run_id=self.run.run_id,
                )
                self.run.emit({
                    "type": "tool_selected",
                    "tool": "saved_run_mock_llm",
                    "source_run_id": mock_llm.source_run_id,
                    "reason": f"Mock LLM enabled: replaying saved model outputs from run {mock_llm.source_run_id}.",
                })
                if not authored_specs and page_segmenter is not None:
                    page_segmenter = mock_llm.segment_page
                    segmented_generator = mock_llm.generate_segmented_html
            with use_model_provider(self.provider), use_bill_of_lading_layout(self.layout):
                process_kwargs: dict[str, Any] = {
                    "root": ROOT,
                    "family": self.config["family"],
                    "document": self.config["filename"],
                    "document_version": self.config["document_version"],
                    # Segment text review still runs on OpenAI; cell OCR uses Claude Opus.
                    "model": (OPENAI_MODEL if is_bill_of_lading else
                              FIGURE_SPEC_TOOL_ID if authored_specs else self.vision_model),
                    "max_corrections": (3 if is_bill_of_lading else 0 if authored_specs else 6),
                    "corrector": (mock_llm.correct_html if mock_llm is not None else
                                  alt2_workflow.correct if self.config.get("workflow") == "bill_of_lading_alt_2"
                                  else correct_bill_of_lading_cells if is_bill_of_lading else None),
                    "reviewer": (spec_reviewer if authored_specs else
                                 mock_llm.review_html if mock_llm is not None else
                                 review_bill_of_lading if is_bill_of_lading else
                                 review_chart_html_with_claude if native_figure_report else None),
                    "source_renderer": renderer,
                    "source_renderer_name": renderer_name,
                    "source_renderer_cost_usd": 0.0,
                    "page_segmenter": page_segmenter,
                    "segmented_generator": segmented_generator,
                    "segmentation_layout_hint": self.config.get("layout_hint", ""),
                    "additional_visual_pages": visual_pages,
                    "requested_run_id": self.run.run_id,
                    "event_sink": self.run.emit,
                    "demo_delay_seconds": self.delay_seconds,
                    "reuse_existing_run": bool(self.config.get("reuse_run_dir")),
                    "human_review_after_all_pages": bool(
                        self.config.get("human_review_after_all_pages")
                    ),
                }
                if mock_llm is not None:
                    process_kwargs["initial_generator"] = mock_llm.generate_initial_html
                output = process_scanned_document(**process_kwargs)
            if is_bill_of_lading:
                verification = (alt2_workflow.verify(output) if self.config.get("workflow") == "bill_of_lading_alt_2"
                                else verify_bill_of_lading_fields(output))
                self.run.emit({"type": "field_verification", **verification})
                record_in_qc(output)
            qc = json.loads((output / "qc-report.json").read_text(encoding="utf-8"))
            self.run.emit({"type": "agent_finished", "run": str(output), "qc": qc})
        except Exception as exc:  # Keep the UI trace useful when an external call fails.
            self.run.emit({
                "type": "agent_error",
                "message": str(exc),
                "exception": type(exc).__name__,
                "traceback": traceback.format_exc(limit=8),
            })
        finally:
            self.run.finish()


async def health(_: web.Request) -> web.Response:
    mock_mode = mock_llm_enabled()
    return web.json_response({
        "ready": True if mock_mode else claude_credentials_available(),
        "nous_ready": True if mock_mode else bool(os.getenv("NOUS_API_KEY")),
        "openai_ready": True if mock_mode else bool(os.getenv("OPENAI_API_KEY")),
        "mock_llm": mock_mode,
        "build_revision": os.getenv("APP_BUILD_REVISION", "development"),
        "server_instance_id": SERVER_INSTANCE_ID,
        "document": DEFAULT_DOCUMENT,
        "delay_seconds": 5,
        "model": f"{CLAUDE_MODEL} (mock · saved data)" if mock_mode else CLAUDE_MODEL,
        "nous_model": f"{NOUS_VISION_MODEL} (mock · saved data)" if mock_mode else NOUS_VISION_MODEL,
        "bill_of_lading_model": BILL_OF_LADING_OCR_MODEL,
        "bill_of_lading_ocr_effort": BILL_OF_LADING_OCR_EFFORT,
        "bill_of_lading_html_model": OPENAI_MODEL,
    })


async def documents(_: web.Request) -> web.Response:
    results = []
    for document, config in DEMO_DOCUMENTS.items():
        source = ROOT / "raw" / document
        specs_dir = ((ROOT / config["figure_specs"]).resolve()
                     if config.get("figure_specs") else None)
        visual_pages = (spec_pages(specs_dir) if specs_dir else
                        list(range(1, pdf_page_count(source) + 1))
                        if config["layout_kind"] == "hybrid_figure_report" else [])
        results.append({
            "document": document,
            "title": config["title"],
            "filename": config["filename"],
            "page_count": pdf_page_count(source),
            "image_only_pages": image_only_pages(source),
            "visual_reconstruction_pages": visual_pages,
        })
    return web.json_response({"documents": results, "default": DEFAULT_DOCUMENT})


def _page_comparisons_for_run(run_dir: Path) -> dict[str, dict[str, Any]]:
    """Return browser-safe artifact metadata for one saved run."""
    comparisons: dict[str, dict[str, Any]] = {}
    pages_dir = run_dir / "pages"
    if not pages_dir.is_dir():
        return comparisons
    for page_dir in sorted(pages_dir.glob("page-[0-9][0-9][0-9]")):
        source_pdf = page_dir / "source.pdf"
        final_html = page_dir / "final.html"
        if not source_pdf.is_file() or not final_html.is_file():
            continue
        page = int(page_dir.name.rsplit("-", 1)[-1])
        initial_html = page_dir / "iteration-00.html"
        mode = "vision" if initial_html.is_file() else "native"
        tool_id = "native_pdf_text_structure"
        manifest_tool_id: str | None = None
        manifest_path = page_dir / "page-manifest.json"
        if manifest_path.is_file():
            try:
                manifest_tool_id = json.loads(
                    manifest_path.read_text(encoding="utf-8")
                ).get("tool_id")
            except (json.JSONDecodeError, OSError):
                pass
        regions_path = page_dir / "segments" / "regions.json"
        if regions_path.is_file():
            try:
                tool_id = json.loads(regions_path.read_text(encoding="utf-8")).get(
                    "tool_id", "bill_of_lading_named_cell_ocr"
                )
            except (json.JSONDecodeError, OSError):
                tool_id = "bill_of_lading_named_cell_ocr"
        elif manifest_tool_id:
            tool_id = manifest_tool_id
        elif mode == "vision":
            family = run_dir.parent.parent.name
            tool_id = (
                "native_pdf_visual_figures"
                if family == "research"
                else "whole_page_semantic_html"
            )
        base = {
            "page": page,
            "mode": mode,
            "tool_id": tool_id,
            "source_pdf": str(source_pdf),
        }
        before = {**base, "html": str(initial_html if mode == "vision" else final_html)}
        after = {**base, "html": str(final_html)}
        comparisons[str(page)] = {"before": before, "after": after}
    return comparisons


async def previous_run(request: web.Request) -> web.Response:
    """Return all valid saved runs (with source.pdf + final.html) for one curated document."""
    document = request.query.get("document", DEFAULT_DOCUMENT)
    if document not in DEMO_DOCUMENTS:
        raise web.HTTPBadRequest(text="Unknown demo document")
    config = DEMO_DOCUMENTS[document]
    document_id = "--".join(Path(config["filename"]).with_suffix("").parts)
    runs_dir = ROOT / "runs" / config["family"] / document_id
    excluded = request.query.get("exclude")
    # A run that is resumed in place for human review has no QC report until it
    # is finished, but its completed pages are still worth opening.
    unfinished_ok = bool(config.get("reuse_run_dir"))
    app = getattr(request, "app", None)
    store: RunStore | None = app.get("run_store") if isinstance(app, (dict, web.Application)) else None
    stored_run_ids = await asyncio.to_thread(store.run_ids_with_events) if store is not None else None
    candidates = sorted(
        (path for path in runs_dir.iterdir()
         if path.is_dir() and path.name != excluded
         and (unfinished_ok or (path / "qc-report.json").is_file())
         and (stored_run_ids is None or path.name in stored_run_ids)),
        key=lambda path: path.name,
        reverse=True,
    ) if runs_dir.is_dir() else []
    runs = []
    for run_dir in candidates:
        comparisons = _page_comparisons_for_run(run_dir)
        if comparisons:
            runs.append({"run_id": run_dir.name, "run_dir": str(run_dir), "pages": comparisons})
    return web.json_response({
        "available": bool(runs),
        "run_id": runs[0]["run_id"] if runs else None,
        "pages": runs[0]["pages"] if runs else {},
        "runs": runs,
    })


async def start_run(request: web.Request) -> web.Response:
    body = await request.json() if request.can_read_body else {}
    mock_mode = mock_llm_enabled()
    provider = str(body.get("provider", "anthropic"))
    if provider not in VISION_MODELS:
        raise web.HTTPBadRequest(
            text=json.dumps({"error": "provider must be anthropic, openai, or nous"}),
            content_type="application/json",
        )
    if not mock_mode:
        if provider == "anthropic" and not claude_credentials_available():
            raise web.HTTPConflict(
                text=json.dumps({"error": "No Anthropic credentials: set ANTHROPIC_API_KEY or run "
                                          "`ant auth login` in the backend environment."}),
                content_type="application/json",
            )
        if provider == "nous" and not os.getenv("NOUS_API_KEY"):
            raise web.HTTPConflict(
                text=json.dumps({"error": "NOUS_API_KEY is not set in the backend environment."}),
                content_type="application/json",
            )
        if provider == "openai" and not os.getenv("OPENAI_API_KEY"):
            raise web.HTTPConflict(
                text=json.dumps({"error": "OPENAI_API_KEY is not set in the backend environment."}),
                content_type="application/json",
            )
    layout = str(body.get("layout", BILL_OF_LADING_LAYOUTS[0]))
    if layout not in BILL_OF_LADING_LAYOUTS:
        raise web.HTTPBadRequest(
            text=json.dumps({"error": "Unknown bill-of-lading layout", "allowed": BILL_OF_LADING_LAYOUTS}),
            content_type="application/json",
        )
    delay = float(body.get("delay_seconds", 5))
    if delay < 0 or delay > 15:
        raise web.HTTPBadRequest(text="delay_seconds must be between 0 and 15")
    document = str(body.get("document", DEFAULT_DOCUMENT))
    if document not in DEMO_DOCUMENTS:
        raise web.HTTPBadRequest(text=json.dumps({
            "error": "document must be one of the curated demo documents",
            "allowed": sorted(DEMO_DOCUMENTS),
        }), content_type="application/json")
    if (not mock_mode
            and DEMO_DOCUMENTS[document].get("workflow") in {"bill_of_lading_schema_graph", "bill_of_lading_alt_2"}
            and not os.getenv("OPENAI_API_KEY")):
        raise web.HTTPConflict(
            text=json.dumps({"error": "OPENAI_API_KEY is not set; the bill-of-lading "
                                      "segment text review still uses OpenAI."}),
            content_type="application/json",
        )
    if DEMO_DOCUMENTS[document].get("workflow") == "bill_of_lading_alt_2":
        layout = BILL_OF_LADING_LAYOUTS[2]
    source_run_id = body.get("source_run_id")
    if source_run_id is not None:
        source_run_id = str(source_run_id) or None
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_id = f"agent-demo-{stamp}-{uuid.uuid4().hex[:6]}"
    store: RunStore = request.app["run_store"]
    store.create(run_id, document)
    try:
        await asyncio.to_thread(
            request.app["job_queue"].send,
            {"run_id": run_id, "document": document, "delay_seconds": delay,
             "provider": provider, "layout": layout, "source_run_id": source_run_id},
        )
    except (BotoCoreError, ClientError, OSError) as exc:
        error = {"message": str(exc), "exception": type(exc).__name__}
        store.finish(run_id, "failed", error)
        raise web.HTTPServiceUnavailable(
            text=json.dumps({"error": "The ingestion queue is unavailable", "run_id": run_id}),
            content_type="application/json",
        ) from exc
    return web.json_response(
        {"run_id": run_id, "status": "queued", "layout": layout,
         "events": f"/api/runs/{run_id}/events"},
        status=202,
    )


async def run_trace(request: web.Request) -> web.Response:
    """Return stored trace events from SQLite RunStore, falling back to saved run artifacts."""
    run_id = request.match_info["run_id"]
    document = request.query.get("document", DEFAULT_DOCUMENT)
    store: RunStore = request.app["run_store"]
    record = await asyncio.to_thread(store.get, run_id)
    if record is not None:
        events, _ = await asyncio.to_thread(store.snapshot, run_id, 0)
        if events:
            return web.json_response({"run_id": run_id, "source": "sqlite", "events": events})

    run_dir: Path | None = None
    if document in DEMO_DOCUMENTS:
        config = DEMO_DOCUMENTS[document]
        document_id = "--".join(Path(config["filename"]).with_suffix("").parts)
        candidate = ROOT / "runs" / config["family"] / document_id / run_id
        if candidate.is_dir():
            run_dir = candidate
    if run_dir is None:
        for doc_key, config in DEMO_DOCUMENTS.items():
            document_id = "--".join(Path(config["filename"]).with_suffix("").parts)
            candidate = ROOT / "runs" / config["family"] / document_id / run_id
            if candidate.is_dir():
                run_dir = candidate
                document = doc_key
                break
    if run_dir is None:
        return web.json_response({"run_id": run_id, "source": "none", "events": []})

    events = await asyncio.to_thread(_reconstruct_trace_for_run, run_dir, document)
    return web.json_response({"run_id": run_id, "source": "saved_artifacts", "events": events})


def _reconstruct_trace_for_run(run_dir: Path, document: str) -> list[dict[str, Any]]:
    """Build a Pipeline Trace event sequence from a saved run directory when SQLite has no events."""
    now = datetime.now(timezone.utc).isoformat()
    events: list[dict[str, Any]] = []
    seq = 0

    def emit(ev_type: str, **extra: Any) -> None:
        nonlocal seq
        seq += 1
        events.append({"type": ev_type, "seq": seq, "at": now, **extra})

    config = DEMO_DOCUMENTS.get(document, {})
    title = config.get("title", run_dir.parent.name)
    emit("agent_started", document=document, title=title, run_id=run_dir.name, source="saved_artifacts")

    pages_dir = run_dir / "pages"
    page_dirs = sorted(pages_dir.glob("page-[0-9][0-9][0-9]")) if pages_dir.is_dir() else []
    image_only: list[int] = []
    for pdir in page_dirs:
        if (pdir / "iteration-00.html").is_file():
            image_only.append(int(pdir.name.rsplit("-", 1)[-1]))
    emit(
        "split_complete",
        page_count=len(page_dirs),
        image_only_pages=image_only,
        split_cache_hit=True,
        run=str(run_dir),
    )

    for pdir in page_dirs:
        page = int(pdir.name.rsplit("-", 1)[-1])
        final_html = pdir / "final.html"
        initial_html = pdir / "iteration-00.html"
        if not final_html.is_file():
            continue
        regions_path = pdir / "segments" / "regions.json"
        if regions_path.is_file():
            try:
                seg = json.loads(regions_path.read_text(encoding="utf-8"))
                emit(
                    "page_segmented",
                    page=page,
                    tool=seg.get("tool_id", "vision_layout_segmentation"),
                    region_count=len(seg.get("regions", [])),
                    latency_ms=0,
                    reason=seg.get("reason", "Saved segmentation loaded"),
                )
            except (json.JSONDecodeError, OSError):
                pass
        if initial_html.is_file():
            emit(
                "initial_generation_complete",
                page=page,
                html_chars=initial_html.stat().st_size,
            )
            emit("before_ready", page=page, mode="vision")
            history_path = pdir / "review-history.json"
            reviews: list[dict[str, Any]] = []
            if history_path.is_file():
                try:
                    loaded = json.loads(history_path.read_text(encoding="utf-8"))
                    if isinstance(loaded, list):
                        reviews = [item for item in loaded if isinstance(item, dict)]
                except (json.JSONDecodeError, OSError):
                    pass
            for idx, rev in enumerate(reviews):
                emit(
                    "review",
                    page=page,
                    iteration=int(rev.get("iteration", idx)),
                    verdict=str(rev.get("verdict", "match")),
                    errors=list(rev.get("errors") or []),
                )
            md_path = pdir / "page.md"
            emit(
                "after_ready",
                page=page,
                mode="vision",
                iterations=max(1, len(reviews)),
                markdown_chars=md_path.stat().st_size if md_path.is_file() else 0,
            )
        else:
            emit(
                "native_page_ready",
                page=page,
                mode="native",
                html_chars=final_html.stat().st_size,
            )

    qc_path = run_dir / "qc-report.json"
    qc = None
    if qc_path.is_file():
        try:
            qc = json.loads(qc_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    emit("agent_finished", run=str(run_dir), qc=qc)
    return events


async def stream_events(request: web.Request) -> web.StreamResponse:
    run_id = request.match_info["run_id"]
    store: RunStore = request.app["run_store"]
    if await asyncio.to_thread(store.get, run_id) is None:
        raise web.HTTPNotFound(text="Unknown demo run")
    try:
        offset = int(request.headers.get("Last-Event-ID", request.query.get("after", "0")))
    except ValueError as exc:
        raise web.HTTPBadRequest(text="Last-Event-ID and after must be integers") from exc
    response = web.StreamResponse(headers={
        "Content-Type": "text/event-stream",
        "Cache-Control": "no-cache",
        "Connection": "keep-alive",
        "X-Accel-Buffering": "no",
    })
    await response.prepare(request)
    try:
        while True:
            events, complete = await asyncio.to_thread(store.snapshot, run_id, offset)
            for event in events:
                offset = int(event["seq"])
                await response.write(
                    f"id: {offset}\ndata: {json.dumps(event)}\n\n".encode()
                )
            if complete and not events:
                await response.write(b"event: end\ndata: {}\n\n")
                break
            await asyncio.sleep(0.2)
    except (ConnectionResetError, asyncio.CancelledError):
        pass
    return response


def _artifact_path(value: str) -> Path:
    candidate = Path(value).expanduser().resolve()
    if not any(candidate == root or root in candidate.parents for root in ALLOWED_ARTIFACT_ROOTS):
        raise web.HTTPForbidden(text="Artifact path is outside crawl_dir/raw and crawl_dir/runs")
    if not candidate.is_file():
        raise web.HTTPNotFound(text="Artifact does not exist")
    return candidate


async def artifact(request: web.Request) -> web.FileResponse:
    path = _artifact_path(request.query.get("path", ""))
    response = web.FileResponse(path)
    response.headers["Cache-Control"] = "no-store"
    if path.suffix.lower() == ".html":
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:"
        )
    return response


async def bill_of_lading_layout_pdf(request: web.Request) -> web.Response:
    """Serve a Bill of Lading source PDF with the selected layout's block/cell lines drawn onto it."""
    path = _artifact_path(request.query.get("path", ""))
    if path.suffix.lower() != ".pdf":
        raise web.HTTPBadRequest(text="Layout overlay requires a PDF artifact")
    layout = request.query.get("layout", BILL_OF_LADING_LAYOUTS[0])
    if layout not in BILL_OF_LADING_LAYOUTS:
        raise web.HTTPBadRequest(text=f"Unknown bill-of-lading layout: {layout}")
    pdf_bytes = await asyncio.to_thread(draw_bill_of_lading_layout_on_pdf, path, layout)
    return web.Response(
        body=pdf_bytes,
        content_type="application/pdf",
        headers={"Cache-Control": "no-store"},
    )


async def bendamustine_code_spec(_: web.Request) -> web.Response:
    """Return the Docling Python extraction code and Docling JSON spec for Bendamustine."""
    pdf_conv = ROOT / "src" / "pipeline" / "pdf_conversion.py"
    scanned = ROOT / "src" / "pipeline" / "scanned_ingestion.py"
    docling_spec = ROOT / "coverage_tables" / "specs" / "docling" / "geha-coverage-policy-bendamustine.json"

    parts: list[str] = []
    if pdf_conv.is_file():
        parts.append(f"# === {pdf_conv.relative_to(ROOT.parent)} ===\n" + pdf_conv.read_text(encoding="utf-8"))
    if scanned.is_file():
        lines = scanned.read_text(encoding="utf-8").splitlines()
        snippet = "\n".join(lines[511:575])
        parts.append(f"# === {scanned.relative_to(ROOT.parent)} (lines 512-575) ===\n" + snippet)

    spec_text = docling_spec.read_text(encoding="utf-8") if docling_spec.is_file() else "{}"
    return web.json_response({
        "python_path": "crawl_dir/src/pipeline/pdf_conversion.py + scanned_ingestion.py",
        "python_code": "\n\n".join(parts),
        "spec_path": "crawl_dir/coverage_tables/specs/docling/geha-coverage-policy-bendamustine.json",
        "spec_json": spec_text,
    })


async def index(_: web.Request) -> web.FileResponse:
    if not (UI_DIST / "index.html").exists():
        raise web.HTTPServiceUnavailable(text="Build the UI first with: npm run build")
    return web.FileResponse(UI_DIST / "index.html")


def create_app() -> web.Application:
    app = web.Application(client_max_size=1024 * 1024)
    app["run_store"] = RunStore()
    app["job_queue"] = ElasticJobQueue()
    app.router.add_get("/api/health", health)
    app.router.add_get("/api/documents", documents)
    app.router.add_get("/api/previous-run", previous_run)
    app.router.add_post("/api/runs", start_run)
    app.router.add_get("/api/runs/{run_id}/events", stream_events)
    app.router.add_get("/api/runs/{run_id}/trace", run_trace)
    app.router.add_get("/api/artifact", artifact)
    app.router.add_get("/api/bill-of-lading/layout-pdf", bill_of_lading_layout_pdf)
    app.router.add_get("/api/bendamustine-code-spec", bendamustine_code_spec)
    if UI_DIST.exists():
        app.router.add_static("/assets", UI_DIST / "assets", show_index=False)
    app.router.add_get("/{tail:.*}", index)
    return app


if __name__ == "__main__":
    web.run_app(
        create_app(),
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "8510")),
    )
