from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pymupdf as fitz
from aiohttp import web


APP_DIR = Path(__file__).resolve().parent
REPO_DIR = APP_DIR.parents[1]
BOUNDING_BOX_DIR = APP_DIR.parent
CRAWL_DIR = REPO_DIR / "crawl_dir"
DOCUMENT_ID = "ey-limra-workforce-benefits-study-final-2025"
SOURCE_RELATIVE = Path("raw/research") / f"{DOCUMENT_ID}.pdf"
SOURCE_PDF = CRAWL_DIR / SOURCE_RELATIVE
CRAWL_RUNS = CRAWL_DIR / "runs" / "research" / DOCUMENT_ID
ANNOTATIONS_DIR = BOUNDING_BOX_DIR / "annotations"
ANNOTATION_DIR = ANNOTATIONS_DIR / "research" / DOCUMENT_ID
ANNOTATION_PATH = ANNOTATION_DIR / "figure-bounding-boxes.json"
PROMPTS_PATH = ANNOTATION_DIR / "figure-reconstruction-prompts.json"
SPECS_DIR = ANNOTATION_DIR / "figure-specs"
SPEC_STATUS_PATH = ANNOTATION_DIR / "spec-generation-status.json"
CACHE_DIR = APP_DIR / ".page-cache" / f"{DOCUMENT_ID}-{hashlib.sha256(str(SOURCE_PDF).encode()).hexdigest()[:10]}"
UI_DIST = APP_DIR / "ui" / "dist"
COORDINATE_MAX = 1000
TITLE = "EY + LIMRA 2025 Workforce Benefits Study"
EXPECTED_PAGES: int | None = 29
PAGES_DIR: Path | None = None
PAGE_PATHS: list[Path] = []


def configure(pdf: Path, annotation_dir: Path | None = None) -> None:
    """Point the app at any PDF instead of the default EY study."""
    global DOCUMENT_ID, SOURCE_RELATIVE, SOURCE_PDF, ANNOTATION_DIR, ANNOTATION_PATH
    global PROMPTS_PATH, SPECS_DIR, SPEC_STATUS_PATH, CRAWL_RUNS, CACHE_DIR, TITLE, EXPECTED_PAGES
    global PAGES_DIR, PAGE_PATHS
    PAGES_DIR = None
    PAGE_PATHS = []
    SOURCE_PDF = pdf.resolve()
    if not SOURCE_PDF.is_file():
        raise RuntimeError(f"Source PDF not found: {SOURCE_PDF}")
    DOCUMENT_ID = SOURCE_PDF.stem
    try:
        SOURCE_RELATIVE = SOURCE_PDF.relative_to(CRAWL_DIR)
    except ValueError:
        SOURCE_RELATIVE = SOURCE_PDF
    ANNOTATION_DIR = (annotation_dir or ANNOTATIONS_DIR / "other" / DOCUMENT_ID).resolve()
    ANNOTATION_PATH = ANNOTATION_DIR / "figure-bounding-boxes.json"
    PROMPTS_PATH = ANNOTATION_DIR / "figure-reconstruction-prompts.json"
    SPECS_DIR = ANNOTATION_DIR / "figure-specs"
    SPEC_STATUS_PATH = ANNOTATION_DIR / "spec-generation-status.json"
    CRAWL_RUNS = CRAWL_DIR / "runs" / "research" / DOCUMENT_ID
    CACHE_DIR = APP_DIR / ".page-cache" / f"{DOCUMENT_ID}-{hashlib.sha256(str(SOURCE_PDF).encode()).hexdigest()[:10]}"
    TITLE = DOCUMENT_ID
    EXPECTED_PAGES = None


def configure_pages(pages_dir: Path, annotation_dir: Path | None = None) -> None:
    """Point the app at an existing run's page-NNN/source.png artifacts."""
    global DOCUMENT_ID, SOURCE_RELATIVE, SOURCE_PDF, ANNOTATION_DIR, ANNOTATION_PATH
    global PROMPTS_PATH, SPECS_DIR, SPEC_STATUS_PATH, CRAWL_RUNS, CACHE_DIR, TITLE, EXPECTED_PAGES
    global PAGES_DIR, PAGE_PATHS
    PAGES_DIR = pages_dir.resolve()
    if not PAGES_DIR.is_dir():
        raise RuntimeError(f"Pages directory not found: {PAGES_DIR}")
    PAGE_PATHS = [path for path in sorted(PAGES_DIR.glob("page-*")) if (path / "source.png").is_file()]
    if not PAGE_PATHS:
        raise RuntimeError(f"No page-NNN/source.png files found under: {PAGES_DIR}")
    DOCUMENT_ID = PAGES_DIR.parent.name
    SOURCE_PDF = Path()
    SOURCE_RELATIVE = PAGES_DIR
    ANNOTATION_DIR = (annotation_dir or PAGES_DIR.parent).resolve()
    ANNOTATION_PATH = ANNOTATION_DIR / "human-bounding-boxes.json"
    PROMPTS_PATH = ANNOTATION_DIR / "figure-reconstruction-prompts.json"
    SPECS_DIR = ANNOTATION_DIR / "figure-specs"
    SPEC_STATUS_PATH = ANNOTATION_DIR / "spec-generation-status.json"
    CRAWL_RUNS = PAGES_DIR.parent
    CACHE_DIR = APP_DIR / ".page-cache" / DOCUMENT_ID
    TITLE = f"{PAGES_DIR.parent.name} · human bounding-box review"
    EXPECTED_PAGES = None


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def pdf_page_count() -> int:
    if PAGES_DIR is not None:
        return len(PAGE_PATHS)
    if not SOURCE_PDF.is_file():
        raise RuntimeError(f"Source PDF not found: {SOURCE_PDF}")
    with fitz.open(SOURCE_PDF) as document:
        return document.page_count


def empty_annotations() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "document_id": DOCUMENT_ID,
        "source_pdf": SOURCE_RELATIVE.as_posix(),
        "page_count": pdf_page_count(),
        "coordinate_system": "normalized_0_1000",
        "updated_at": utc_now(),
        "pages": {},
    }


def annotations_from_run_pages() -> dict[str, Any]:
    """Import current pipeline regions without modifying their source JSON files."""
    payload = empty_annotations()
    pages: dict[str, list[dict[str, Any]]] = {}
    for page_number, page_dir in enumerate(PAGE_PATHS, start=1):
        regions_path = page_dir / "segments" / "regions.json"
        if not regions_path.is_file():
            continue
        try:
            source = json.loads(regions_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        imported: list[dict[str, Any]] = []
        for index, region in enumerate(source.get("regions", []), start=1):
            if not isinstance(region, dict):
                continue
            try:
                coordinates = {name: float(region[name]) for name in ("x1", "y1", "x2", "y2")}
            except (KeyError, TypeError, ValueError):
                continue
            kind = str(region.get("kind", "figure")).lower()
            if kind not in {"figure", "chart", "table", "image", "other"}:
                kind = "figure"
            source_id = str(region.get("id", index)).strip() or str(index)
            imported.append({
                "id": f"page-{page_number:03d}-region-{source_id}",
                "kind": kind,
                "label": str(region.get("title") or region.get("label") or f"Region {index}")[:160],
                **coordinates,
            })
        if imported:
            pages[str(page_number)] = imported
    payload["pages"] = pages
    payload["updated_at"] = utc_now()
    return validate_annotations(payload)


def load_annotations() -> dict[str, Any]:
    if not ANNOTATION_PATH.exists():
        return empty_annotations()
    return json.loads(ANNOTATION_PATH.read_text(encoding="utf-8"))


def _finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate_annotations(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("Annotation payload must be an object")
    page_count = pdf_page_count()
    if payload.get("document_id") != DOCUMENT_ID:
        raise ValueError("document_id does not match the configured PDF")
    pages = payload.get("pages")
    if not isinstance(pages, dict):
        raise ValueError("pages must be an object keyed by 1-based page number")

    cleaned_pages: dict[str, list[dict[str, Any]]] = {}
    seen_ids: set[str] = set()
    for page_key, raw_boxes in pages.items():
        try:
            page_number = int(page_key)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid page key: {page_key!r}") from exc
        if str(page_number) != str(page_key) or not 1 <= page_number <= page_count:
            raise ValueError(f"Page {page_key!r} is outside 1..{page_count}")
        if not isinstance(raw_boxes, list) or len(raw_boxes) > 64:
            raise ValueError(f"Page {page_number} boxes must be a list of at most 64 items")

        cleaned_boxes: list[dict[str, Any]] = []
        for index, raw_box in enumerate(raw_boxes, start=1):
            if not isinstance(raw_box, dict):
                raise ValueError(f"Page {page_number} box {index} must be an object")
            box_id = str(raw_box.get("id", "")).strip()
            if not box_id or len(box_id) > 100 or box_id in seen_ids:
                raise ValueError(f"Page {page_number} box {index} has an invalid or duplicate id")
            seen_ids.add(box_id)
            label = str(raw_box.get("label", "")).strip()[:160]
            kind = str(raw_box.get("kind", "figure")).strip()
            if kind not in {"figure", "chart", "table", "image", "other"}:
                raise ValueError(f"Page {page_number} box {index} has invalid kind {kind!r}")
            coords: dict[str, float] = {}
            for name in ("x1", "y1", "x2", "y2"):
                value = raw_box.get(name)
                if not _finite_number(value) or not 0 <= float(value) <= COORDINATE_MAX:
                    raise ValueError(f"Page {page_number} box {index} has invalid {name}")
                coords[name] = round(float(value), 3)
            if coords["x2"] - coords["x1"] < 2 or coords["y2"] - coords["y1"] < 2:
                raise ValueError(f"Page {page_number} box {index} is too small")
            cleaned_boxes.append(
                {
                    "id": box_id,
                    "kind": kind,
                    "label": label,
                    **coords,
                }
            )
        if cleaned_boxes:
            cleaned_pages[str(page_number)] = cleaned_boxes

    return {
        "schema_version": 1,
        "document_id": DOCUMENT_ID,
        "source_pdf": SOURCE_RELATIVE.as_posix(),
        "page_count": page_count,
        "coordinate_system": "normalized_0_1000",
        "updated_at": utc_now(),
        "pages": cleaned_pages,
    }


def save_annotations(payload: Any) -> dict[str, Any]:
    cleaned = validate_annotations(payload)
    ANNOTATION_DIR.mkdir(parents=True, exist_ok=True)
    file_descriptor, temporary_name = tempfile.mkstemp(
        prefix="figure-bounding-boxes.", suffix=".json", dir=ANNOTATION_DIR
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(file_descriptor, "w", encoding="utf-8") as handle:
            json.dump(cleaned, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        temporary_path.replace(ANNOTATION_PATH)
    finally:
        temporary_path.unlink(missing_ok=True)
    return cleaned


def render_page(page_number: int) -> Path:
    count = pdf_page_count()
    if not 1 <= page_number <= count:
        raise web.HTTPNotFound(text=f"Page must be between 1 and {count}")
    if PAGES_DIR is not None:
        return PAGE_PATHS[page_number - 1] / "source.png"
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    output = CACHE_DIR / f"page-{page_number:03d}.png"
    if output.exists() and output.stat().st_mtime_ns >= SOURCE_PDF.stat().st_mtime_ns:
        return output
    with fitz.open(SOURCE_PDF) as document:
        page = document.load_page(page_number - 1)
        pixmap = page.get_pixmap(matrix=fitz.Matrix(2.25, 2.25), alpha=False)
        pixmap.save(output)
    return output


async def get_document(_request: web.Request) -> web.Response:
    if PAGES_DIR is not None:
        first = fitz.Pixmap(str(PAGE_PATHS[0] / "source.png"))
        page_count = len(PAGE_PATHS)
        aspect_ratio = first.width / first.height
        source = str(PAGES_DIR)
    else:
        with fitz.open(SOURCE_PDF) as document:
            first_page = document.load_page(0)
            page_count = document.page_count
            aspect_ratio = first_page.rect.width / first_page.rect.height
        source = str(SOURCE_PDF)
    metadata = {
        "document_id": DOCUMENT_ID,
        "title": TITLE,
        "source_pdf": source,
        "page_count": page_count,
        "page_aspect_ratio": aspect_ratio,
        "annotation_path": str(ANNOTATION_PATH),
        "prompt_path": str(PROMPTS_PATH),
        "specs_path": str(SPECS_DIR),
        "run_pages_mode": PAGES_DIR is not None,
    }
    return web.json_response(metadata)


async def get_annotations(_request: web.Request) -> web.Response:
    return web.json_response(load_annotations())


async def get_neon_overlay(request: web.Request) -> web.Response:
    """Return isolated Gemini Neon pilot boxes without changing human annotations."""
    if PAGES_DIR is None:
        return web.json_response({"page": 0, "status": "unavailable", "regions": []})
    try:
        page = int(request.match_info["page"])
    except ValueError as exc:
        raise web.HTTPNotFound(text="Invalid page number") from exc
    if not 1 <= page <= len(PAGE_PATHS):
        raise web.HTTPNotFound(text=f"Page must be between 1 and {len(PAGE_PATHS)}")
    segment_dir = (
        PAGES_DIR.parent / "model-pilots" / "gemini-4-neon-model-geometry" /
        "pages" / f"page-{page:03d}" / "segments"
    )
    regions_path = segment_dir / "regions.json"
    audit_path = segment_dir / "segmentation-verification.json"
    status = "not_tested"
    source = None
    regions: list[dict[str, Any]] = []
    if regions_path.is_file():
        payload = json.loads(regions_path.read_text(encoding="utf-8"))
        regions = payload.get("regions", [])
        status = payload.get("segmentation_verification", {}).get("status", "passed")
        source = str(regions_path)
    elif audit_path.is_file():
        payload = json.loads(audit_path.read_text(encoding="utf-8"))
        regions = payload.get("verified_regions") or payload.get("last_corrected_regions") or []
        status = payload.get("status", "unknown")
        source = str(audit_path)
    cleaned = [{
        "id": f"neon-page-{page:03d}-{index}",
        "kind": str(region.get("kind", "figure")),
        "label": str(region.get("title") or f"Neon region {index}"),
        **{name: float(region[name]) for name in ("x1", "y1", "x2", "y2")},
    } for index, region in enumerate(regions, start=1)]
    return web.json_response({
        "page": page,
        "model": "google/gemini-4-neon",
        "status": status,
        "source": source,
        "regions": cleaned,
    })


async def get_prompts(_request: web.Request) -> web.Response:
    if not PROMPTS_PATH.is_file():
        return web.json_response({
            "schema_version": 1,
            "document_id": DOCUMENT_ID,
            "region_count": 0,
            "pages": {},
        })
    return web.json_response(json.loads(PROMPTS_PATH.read_text(encoding="utf-8")))


def spec_status() -> dict[str, Any]:
    annotations = load_annotations()
    existing = {int(path.stem.split("-")[1]) for path in SPECS_DIR.glob("page-*.json")}
    if SPEC_STATUS_PATH.is_file():
        payload = json.loads(SPEC_STATUS_PATH.read_text(encoding="utf-8"))
    else:
        payload = {"schema_version": 1, "document_id": DOCUMENT_ID, "running": False,
                   "updated_at": utc_now(), "pages": {}}
    for key, boxes in annotations.get("pages", {}).items():
        page = int(key)
        payload.setdefault("pages", {}).setdefault(key, {
            "page": page, "state": "saved" if page in existing else "boxed", "attempt": 0,
            "region_count": len(boxes), "message": "Reviewed spec exists" if page in existing else "Ready",
            "spec_path": str(SPECS_DIR / f"page-{page:03d}.json") if page in existing else None,
        })
    payload["existing_spec_count"] = len(existing)
    payload["boxed_page_count"] = len(annotations.get("pages", {}))
    return payload


async def get_specs(_request: web.Request) -> web.Response:
    return web.json_response(spec_status())


async def get_page_spec(request: web.Request) -> web.Response:
    try:
        page = int(request.match_info["page"])
    except ValueError as exc:
        raise web.HTTPNotFound(text="Invalid page number") from exc
    path = SPECS_DIR / f"page-{page:03d}.json"
    if not path.is_file():
        raise web.HTTPNotFound(text=f"No saved spec for page {page}")
    return web.json_response(json.loads(path.read_text(encoding="utf-8")))


async def _watch_generator(process: asyncio.subprocess.Process) -> None:
    stdout, stderr = await process.communicate()
    if process.returncode == 0:
        return
    payload = spec_status()
    payload["running"] = False
    payload["error"] = (stderr or stdout or b"spec generator failed").decode("utf-8", errors="replace")[-2000:]
    save_json_atomic(SPEC_STATUS_PATH, payload)


def save_json_atomic(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


async def generate_specs(request: web.Request) -> web.Response:
    if PAGES_DIR is not None:
        raise web.HTTPBadRequest(text="Spec generation is unavailable in run-pages review mode")
    current = spec_status()
    if current.get("running"):
        raise web.HTTPConflict(text="Spec generation is already running")
    body = await request.json() if request.can_read_body else {}
    pages = str(body.get("pages", "")).strip()
    command = [sys.executable, "-m", "bounding_box.figure_bbox_app.generate_figure_specs",
               "--pdf", str(SOURCE_PDF), "--annotations", str(ANNOTATION_PATH),
               "--specs-dir", str(SPECS_DIR), "--status", str(SPEC_STATUS_PATH),
               "--crawl-runs", str(CRAWL_RUNS)]
    if pages:
        command += ["--pages", pages]
    if body.get("overwrite") is True:
        command.append("--overwrite")
    current["running"] = True
    current.pop("error", None)
    save_json_atomic(SPEC_STATUS_PATH, current)
    process = await asyncio.create_subprocess_exec(*command, cwd=REPO_DIR,
                                                    stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.PIPE)
    asyncio.create_task(_watch_generator(process))
    return web.json_response({"started": True, "pid": process.pid, "pages": pages or "all missing"}, status=202)


async def put_annotations(request: web.Request) -> web.Response:
    try:
        payload = await request.json()
        saved = save_annotations(payload)
    except (json.JSONDecodeError, ValueError) as exc:
        raise web.HTTPBadRequest(text=str(exc)) from exc
    return web.json_response(saved)


async def get_page(request: web.Request) -> web.FileResponse:
    try:
        page_number = int(request.match_info["page"])
    except ValueError as exc:
        raise web.HTTPNotFound(text="Invalid page number") from exc
    return web.FileResponse(render_page(page_number), headers={"Cache-Control": "no-cache"})


async def index(_request: web.Request) -> web.StreamResponse:
    index_path = UI_DIST / "index.html"
    if not index_path.exists():
        raise web.HTTPServiceUnavailable(
            text="UI is not built. Run `cd ui && npm install && npm run build`."
        )
    return web.FileResponse(index_path)


def create_app() -> web.Application:
    app = web.Application(client_max_size=2 * 1024 * 1024)
    app.router.add_get("/api/document", get_document)
    app.router.add_get("/api/annotations", get_annotations)
    app.router.add_get("/api/model-overlays/gemini-neon/{page}", get_neon_overlay)
    app.router.add_get("/api/prompts", get_prompts)
    app.router.add_get("/api/specs", get_specs)
    app.router.add_get("/api/specs/pages/{page}", get_page_spec)
    app.router.add_post("/api/specs/generate", generate_specs)
    app.router.add_put("/api/annotations", put_annotations)
    app.router.add_get("/api/pages/{page}.png", get_page)
    if UI_DIST.exists():
        assets = UI_DIST / "assets"
        if assets.exists():
            app.router.add_static("/assets", assets)
    app.router.add_get("/{tail:.*}", index)
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="Manual figure bounding-box annotation app")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8511)
    parser.add_argument("--pdf", type=Path, help="annotate this PDF instead of the EY study")
    parser.add_argument("--pages-dir", type=Path, help="review page-NNN/source.png and segments/regions.json artifacts")
    parser.add_argument("--out-dir", type=Path, help="where figure-bounding-boxes.json is written (with --pdf)")
    args = parser.parse_args()
    if args.pdf and args.pages_dir:
        parser.error("--pdf and --pages-dir are mutually exclusive")
    if args.pages_dir:
        configure_pages(args.pages_dir, args.out_dir)
    elif args.pdf:
        configure(args.pdf, args.out_dir)
    count = pdf_page_count()
    if EXPECTED_PAGES is not None and count != EXPECTED_PAGES:
        raise RuntimeError(f"Expected {EXPECTED_PAGES} pages for {DOCUMENT_ID}; found {count}")
    if not ANNOTATION_PATH.exists():
        save_annotations(annotations_from_run_pages() if PAGES_DIR is not None else empty_annotations())
    web.run_app(create_app(), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
