from __future__ import annotations

import json
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles


DEFAULT_RUN_ROOT = Path(
    "/Users/dc/geha/crawl_dir/runs/coverage-policies/"
    "aa_source_not_consistent--geha-coverage-policy-infertility-services/"
    "batch-20261009-token-safe"
)
APP_ROOT = Path(__file__).resolve().parent
RUN_ROOT = Path(os.environ.get("NOLLM_RUN_ROOT", DEFAULT_RUN_ROOT)).resolve()


def require_run_root() -> None:
    required = (
        RUN_ROOT / "input" / "source.pdf",
        RUN_ROOT / "run-manifest.json",
        RUN_ROOT / "qc-report.json",
        RUN_ROOT / "pages",
    )
    missing = [str(path) for path in required if not path.exists()]
    if missing:
        raise RuntimeError(f"Invalid token-safe run; missing: {', '.join(missing)}")


require_run_root()
manifest = json.loads((RUN_ROOT / "run-manifest.json").read_text(encoding="utf-8"))
qc = json.loads((RUN_ROOT / "qc-report.json").read_text(encoding="utf-8"))
page_directories = sorted((RUN_ROOT / "pages").glob("page-[0-9][0-9][0-9]"))
page_count = len(page_directories)
if page_count != int(qc["page_count"]):
    raise RuntimeError(
        f"Page directory count {page_count} does not match QC page count {qc['page_count']}"
    )

app = FastAPI(title="No-LLM token-safe review API", version="0.1.0")


def page_directory(page: int) -> Path:
    if page < 1 or page > page_count:
        raise HTTPException(status_code=404, detail=f"Page must be between 1 and {page_count}")
    directory = RUN_ROOT / "pages" / f"page-{page:03d}"
    if not directory.is_dir():
        raise HTTPException(status_code=404, detail=f"Page directory not found: {page}")
    return directory


@app.get("/api/config")
def review_config() -> dict[str, object]:
    return {
        "documentId": manifest["document_id"],
        "runId": manifest["run_id"],
        "pageCount": page_count,
        "sourcePdf": "input/source.pdf",
        "pagesPath": "pages",
        "qcStatus": qc["status"],
    }


@app.get("/api/source.pdf", response_class=FileResponse)
def source_pdf() -> FileResponse:
    return FileResponse(
        RUN_ROOT / "input" / "source.pdf",
        media_type="application/pdf",
        filename="source.pdf",
        content_disposition_type="inline",
    )


@app.get("/api/pages/{page}/source.pdf", response_class=FileResponse)
def source_page_pdf(page: int) -> FileResponse:
    path = page_directory(page) / "source.pdf"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Source page PDF not found")
    return FileResponse(path, media_type="application/pdf", content_disposition_type="inline")


@app.get("/api/pages/{page}/markdown", response_class=PlainTextResponse)
def page_markdown(page: int) -> PlainTextResponse:
    path = page_directory(page) / "page.md"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Extracted page Markdown not found")
    return PlainTextResponse(path.read_text(encoding="utf-8"), media_type="text/markdown")


dist = APP_ROOT / "dist"
if dist.is_dir():
    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/viewer.html", include_in_schema=False)
    def viewer_page() -> FileResponse:
        return FileResponse(dist / "viewer.html")

    @app.get("/{path:path}", include_in_schema=False)
    def react_app(path: str) -> FileResponse:
        return FileResponse(dist / "index.html")
