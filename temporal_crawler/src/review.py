"""Local artifact review API and approved extraction controls."""
from asyncio import Lock
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import json
import mimetypes
import re
from typing import Literal
from uuid import uuid4

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from temporalio.client import Client
from temporalio.service import RPCError

from approval_gate import document_approval_status, file_digest
from code_refs import mark_current, read_code
from common import (ADDRESS, OUTPUT, PDF, QUEUE, ROOT, active_documents,
                    doc_dir, document_pdf_artifact, document_pdf_dir,
                    extraction_dir, page_dir, read_json, source_pdf,
                    write_json)
from export_document_verification import convert_document_to_markdown
from extraction_runs import (extraction_progress, extraction_status,
                             latest_completed_extraction, start_extraction)
from contextual_chunks import CHUNK_INSTRUCTION, DOCUMENT_TEXT, MANIFEST as CONTEXT_MANIFEST, OUTPUT as CONTEXT_OUTPUT, estimate_tokens, initialize_catalog
from pipeline_workflows import (ContextualizeChunkWorkflow, ContextualizeFirstTenWorkflow,
                                ContextualizeRangeWorkflow,
                                DurableDocumentPipelineV2Workflow, PipelineStageWorkflow)
from table_specs import SPECS, failed as spec_failed, saved as saved_specs
from compare_parsers import PARSERS as COMPARISON_PARSERS
from compare_parsers.common import (normalized_result as comparison_result,
                                    page_catalog as comparison_pages,
                                    run as run_comparison_parser,
                                    status as comparison_parser_status,
                                    write_result as write_comparison_result)

TITLES = {"alphabet": "Alphabet · FY2024", "microsoft": "Microsoft · FY2026", "airbnb": "Airbnb · FY2024", "meta": "Meta · Q4 2024",
          "financial-statements": "Financial statements fixture", "small-business": "Small business fixture"}
LOCK = Lock()
MICROSOFT_PDF_DIR = document_pdf_dir("microsoft")
VERIFICATION_MAP = document_pdf_artifact("microsoft", "page-map.json")
VERIFICATION_APPROVALS = document_pdf_artifact("microsoft", "approvals.json")
CHUNK_WORKFLOW_RUN = document_pdf_artifact("microsoft", "chunk-workflow.json")
PIPELINE_STAGE_RUNS = document_pdf_artifact("microsoft", "pipeline-stage-runs.json")
CONTEXT_WORKFLOW_RUN = MICROSOFT_PDF_DIR / "chunks_contextembeddings" / "preprocess-workflow.json"


@asynccontextmanager
async def connection(app):
    app.state.temporal = await Client.connect(ADDRESS)
    yield


app = FastAPI(lifespan=connection)


class Box(BaseModel):
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    kind: Literal["table", "figure"]
    bbox: tuple[float, float, float, float]
    evidence: str = Field(default="manual", max_length=120)


class Revision(BaseModel):
    revision: int = Field(ge=0)


class ExtractionRequest(Revision):
    verification_mode: Literal["both"] = "both"


class Review(Revision):
    boxes: list[Box] = Field(max_length=80)


class PageApproval(BaseModel):
    approved: bool


class ContextReprocess(BaseModel):
    force: bool = True


class ContextRange(BaseModel):
    start: int = Field(ge=1, le=590)
    end: int = Field(ge=1, le=590)


class PipelineRun(BaseModel):
    index_backend: Literal["local", "cohere"] = "local"
    retrieval_method: Literal["bm25", "vector", "hybrid"] = "hybrid"


def path_for(document, page):
    try:
        folder = page_dir(document, page)
    except ValueError as error:
        raise HTTPException(404, str(error)) from error
    if not (folder / "detected.json").is_file():
        raise HTTPException(404, "Page detection is not available")
    return folder


def current(folder):
    detected = read_json(folder / "detected.json")
    draft = folder / "review.json"
    review = read_json(draft) if draft.is_file() else dict(revision=0, boxes=detected["boxes"], approved=False)
    return detected, review


@app.get("/api/documents")
def documents():
    rows = []
    for key in active_documents():
        manifest = doc_dir(key) / "detection.json"
        detection = read_json(manifest) if manifest.is_file() else {"pages": 0}
        page_summaries = []
        for file in sorted((doc_dir(key) / "pages").glob("*/detected.json")):
            page, review = current(file.parent)
            page_summaries.append({"page": page["page"], "boxes": len(review["boxes"]),
                                   "table_boxes": sum(box["kind"] == "table" for box in review["boxes"]),
                                   "approved": review["approved"], "width": page["width"], "height": page["height"]})
        rows.append({**detection, "id": key, "title": TITLES.get(key, key), "page_summaries": page_summaries})
    return rows


def same_table(first, second) -> bool:
    """Two boxes are around the same table when they share more than half of the smaller one."""
    width = min(first[2], second[2]) - max(first[0], second[0])
    height = min(first[3], second[3]) - max(first[1], second[1])
    smaller = min((box[2] - box[0]) * (box[3] - box[1]) for box in (first, second))
    return width > 0 and height > 0 and width * height > smaller / 2


@app.get("/api/documents/{document}/docling-candidates")
def docling_candidates(document: str):
    """Every table that Docling found, from the table specs. One counts as added while a table box on the page covers it."""
    if document not in active_documents():
        raise HTTPException(404)
    candidates, reviews = [], {}
    for spec in saved_specs(document):
        page = spec["page"]
        if page not in reviews:
            reviews[page] = current(path_for(document, page))
        detected, review = reviews[page]
        left, top, right, bottom = spec["bbox"]
        bbox = [max(0, left), max(0, top), min(detected["width"], right), min(detected["height"], bottom)]
        if not (bbox[0] < bbox[2] and bbox[1] < bbox[3]):
            continue
        added = any(box["kind"] == "table" and same_table(box["bbox"], bbox) for box in review["boxes"])
        candidates.append({
            "id": f"docling-{spec['id']}", "page": page, "bbox": bbox, "rows": spec["rows"], "columns": spec["columns"],
            "samples": [cell["text"] for cell in spec["cells"] if cell["text"]][:10],
            "spec": spec["id"], "table": spec["table"], "title": spec["title"],
            "issues": [issue for check in spec["checks"] if check["status"] == "failed" for issue in check["issues"]],
            "state": ("approved" if review["approved"] else "added") if added else "candidate",
        })
    return candidates


@app.get("/api/documents/{document}/pages/{page}/specs")
def page_specs(document: str, page: int):
    """The specs of the tables on a page, as saved by table_specs.py."""
    if document not in active_documents():
        raise HTTPException(404)
    path_for(document, page)
    specs = saved_specs(document, page)
    digest = file_digest(source_pdf(document)) if specs else None
    return [{"spec": spec, "file": (SPECS / document / f"{spec['id']}.json").relative_to(ROOT).as_posix(),
             "to_review": spec_failed(spec), "pdf_changed": spec["source"]["sha256"] != digest} for spec in specs]


def detector(evidence: str) -> str:
    return {"manual": "Manual", "docling": "Docling"}.get(evidence, "PyMuPDF")


@app.get("/api/documents/{document}/source")
def original(document: str):
    if document not in active_documents():
        raise HTTPException(404)
    return FileResponse(source_pdf(document), media_type="application/pdf")


@app.get("/api/documents/{document}/pages/{page}")
async def page_state(document: str, page: int, request: Request):
    folder = path_for(document, page)
    detected, review = current(folder)
    extraction, reports = await extraction_status(request.app.state.temporal, folder, review)
    extraction["progress"] = extraction_progress(folder, review, extraction["attempt"])
    displayed_run = None
    if not reports:
        displayed_run, reports = latest_completed_extraction(folder)
        if displayed_run:
            extraction["displaying_previous"] = displayed_run
    results = {}
    for output in reports:
        report = read_json(output)
        mark_current(report.get("provenance"))
        report["assets"] = [f.name for f in sorted(output.parent.iterdir())
                            if f.suffix in {".png", ".html", ".md", ".json", ".py"}]
        results[output.parent.name] = report
    if displayed_run and results:
        approval_path = folder / "approvals" / f"{displayed_run['revision']}.json"
        old_boxes = read_json(approval_path).get("boxes", []) if approval_path.is_file() else []
        aliases = {}
        for box in review.get("boxes", []):
            if box["id"] in results:
                continue
            match = next((old for old in old_boxes if old.get("bbox") == box.get("bbox")
                          and old.get("id") in results), None)
            if match:
                aliases[box["id"]] = {**results[match["id"]], "source_box_id": match["id"]}
        if len(review.get("boxes", [])) == 1 and len(results) == 1 and not aliases:
            box_id = review["boxes"][0]["id"]
            source_id, report = next(iter(results.items()))
            if box_id != source_id:
                aliases[box_id] = {**report, "source_box_id": source_id}
        results.update(aliases)
    partial_results = {}
    if extraction.get("attempt"):
        attempt_dir = extraction_dir(folder, review["revision"], extraction["attempt"])
        for child in attempt_dir.iterdir() if attempt_dir.is_dir() else ():
            if not child.is_dir():
                continue
            assets = [file.name for file in sorted(child.iterdir())
                      if file.suffix in {".png", ".html", ".md", ".json", ".py"}]
            if assets:
                partial_results[child.name] = {
                    "path": str(child.relative_to(OUTPUT)), "assets": assets,
                    "status": "extracting" if extraction["state"] == "running" else "incomplete",
                }
    return {**detected, **review, "extraction": extraction, "results": results,
            "partial_results": partial_results,
            "source": str((folder / "source.png").relative_to(OUTPUT))}


@app.get("/api/code")
def code(file: str, function: str):
    """The source of a function that a result names. Only the files in code_refs.FILES can be opened."""
    try:
        return read_code(file, function)
    except KeyError as error:
        raise HTTPException(404, "This file can't be opened here") from error


def check_origin(request):
    host = request.url.netloc
    if host not in {"localhost:4190", "127.0.0.1:4190"} or request.headers.get("origin") != f"http://{host}":
        raise HTTPException(403, "Use the local review app to edit boxes")


def verification_paths(document: str) -> tuple:
    return (
        document_pdf_artifact(document, "page-map.json"),
        document_pdf_artifact(document, "approvals.json"),
        document_pdf_artifact(document, "markdown"),
        document_pdf_artifact(document, "conversion.json"),
    )


def run_document_conversion(document: str) -> None:
    _, _, _, status_path = verification_paths(document)
    started_at = datetime.now(timezone.utc).isoformat()
    write_json(status_path, {"document": document, "state": "running", "started_at": started_at})
    try:
        result = convert_document_to_markdown(document)
        write_json(status_path, {
            "document": document, "state": "completed", "started_at": started_at,
            "completed_at": datetime.now(timezone.utc).isoformat(), "result": result,
        })
    except Exception as error:
        write_json(status_path, {
            "document": document, "state": "failed", "started_at": started_at,
            "completed_at": datetime.now(timezone.utc).isoformat(), "error": str(error),
        })


@app.get("/api/document-verification")
def document_verification(document: Literal["microsoft", "alphabet", "airbnb"] = "microsoft"):
    page_map_path, approvals_path, markdown_path, status_path = verification_paths(document)
    detection_path = doc_dir(document) / "detection.json"
    if not detection_path.is_file():
        raise HTTPException(503, f"{TITLES[document]} page artifacts have not been generated")
    detection = read_json(detection_path)
    page_map = read_json(page_map_path) if page_map_path.is_file() else {
        "document": document, "title": TITLES[document], "source": source_pdf(document).name,
        "markdown": markdown_path.name,
        "pages": [{"page": page, "markdown": ""} for page in range(1, detection["pages"] + 1)],
    }
    approvals = read_json(approvals_path) if approvals_path.is_file() else {"pages": []}
    approval_by_page = {row["page"]: row for row in approvals.get("pages", [])}
    pages = []
    for row in page_map["pages"]:
        page = row["page"]
        folder = path_for(document, page)
        detected = read_json(folder / "detected.json")
        pages.append({
            **row,
            **approval_by_page.get(page, {"approved": False, "approved_at": None}),
            "width": detected["width"],
            "height": detected["height"],
            "source": str((folder / "source.png").relative_to(OUTPUT)),
        })
    return {
        "document": page_map["document"],
        "title": page_map["title"],
        "source": page_map["source"],
        "markdown": page_map["markdown"],
        "document_approval": document_approval_status(document),
        "conversion": read_json(status_path) if status_path.is_file() else {"document": document, "state": "not-started"},
        "pages": pages,
    }


@app.get("/api/document-verification/markdown")
def document_markdown(document: Literal["microsoft", "alphabet", "airbnb"] = "microsoft"):
    path = document_pdf_artifact(document, "markdown")
    if not path.is_file():
        raise HTTPException(404, "Full-document Markdown is not available")
    return FileResponse(path, media_type="text/markdown", headers={"Cache-Control": "no-cache"})


@app.post("/api/document-verification/pages/{page}/approval")
async def approve_document_page(page: int, decision: PageApproval, request: Request,
                                document: Literal["microsoft", "alphabet", "airbnb"] = "microsoft"):
    check_origin(request)
    async with LOCK:
        approvals_path = document_pdf_artifact(document, "approvals.json")
        if not approvals_path.is_file():
            detection_path = doc_dir(document) / "detection.json"
            if not detection_path.is_file():
                raise HTTPException(503, "Document page detection metadata has not been generated")
            page_count = int(read_json(detection_path).get("pages", 0))
            if not page_count:
                raise HTTPException(503, "Document page detection metadata is empty")
            now = datetime.now(timezone.utc).isoformat()
            write_json(approvals_path, {
                "document": document,
                "source": source_pdf(document).name,
                "markdown": document_pdf_artifact(document, "markdown").name,
                "source_sha256": file_digest(source_pdf(document)),
                "updated_at": now,
                "pages": [
                    {"page": number, "approved": False, "approved_at": None}
                    for number in range(1, page_count + 1)
                ],
            })
        metadata = read_json(approvals_path)
        match = next((row for row in metadata["pages"] if row["page"] == page), None)
        if match is None:
            raise HTTPException(404, "Unknown PDF page")
        now = datetime.now(timezone.utc).isoformat()
        match["approved"] = decision.approved
        match["approved_at"] = now if decision.approved else None
        metadata["updated_at"] = now
        write_json(approvals_path, metadata)
        return {**match, "approved_pages": sum(row["approved"] for row in metadata["pages"]),
                "document_approval": document_approval_status(document)}


@app.post("/api/document-verification/approval")
async def approve_document_markdown(decision: PageApproval, request: Request,
                                    document: Literal["microsoft", "alphabet", "airbnb"] = "microsoft"):
    check_origin(request)
    async with LOCK:
        status = document_approval_status(document)
        if not status["markdown_available"]:
            raise HTTPException(409, f"The complete {TITLES[document]} Markdown file is not available")
        now = datetime.now(timezone.utc).isoformat()
        write_json(document_pdf_artifact(document, "md-approval.json"), {
            "document": document,
            "source": source_pdf(document).name,
            "markdown": document_pdf_artifact(document, "markdown").name,
            "approved": decision.approved,
            "approved_at": now if decision.approved else None,
            "source_sha256": status["source_sha256"],
            "markdown_sha256": status["markdown_sha256"],
        })
        return document_approval_status(document)


@app.post("/api/document-verification/convert", status_code=202)
async def start_document_conversion(background_tasks: BackgroundTasks, request: Request,
                                    document: Literal["microsoft", "alphabet", "airbnb"] = "microsoft"):
    check_origin(request)
    _, _, _, status_path = verification_paths(document)
    status = read_json(status_path) if status_path.is_file() else {}
    if status.get("state") == "running":
        return status
    queued = {
        "document": document, "state": "queued",
        "queued_at": datetime.now(timezone.utc).isoformat(),
    }
    write_json(status_path, queued)
    background_tasks.add_task(run_document_conversion, document)
    return queued


async def current_chunk_workflow(client) -> dict:
    approval = document_approval_status("microsoft")
    if not CHUNK_WORKFLOW_RUN.is_file():
        return {"workflow_id": None, "state": "not-started", "phase": "not-started",
                "approval": approval}
    run = read_json(CHUNK_WORKFLOW_RUN)
    handle = client.get_workflow_handle(run["workflow_id"])
    pipeline = None
    try:
        description = await handle.describe(
            rpc_timeout=timedelta(seconds=3)
        )
        state = description.status.name.lower().replace("_", "-")
        try:
            pipeline = await handle.query(
                DurableDocumentPipelineV2Workflow.state,
                rpc_timeout=timedelta(seconds=3),
            )
        except Exception:
            # Older recorded workflow IDs do not expose the durable pipeline query.
            pipeline = None
    except RPCError:
        state = "unavailable"
    if pipeline and pipeline.get("current_stage"):
        stage = pipeline["stages"][pipeline["current_stage"] - 1]
        child_id = stage.get("child_workflow_id")
        if child_id:
            try:
                child = await client.get_workflow_handle(child_id).query(
                    PipelineStageWorkflow.state,
                    rpc_timeout=timedelta(seconds=3),
                )
                stage.update(child)
            except Exception:
                pass
    phase = pipeline.get("phase") if pipeline else state
    return {**run, "state": state, "phase": phase, "approval": approval, "pipeline": pipeline}


async def current_stage_workflows(client) -> list[dict]:
    saved = read_json(PIPELINE_STAGE_RUNS) if PIPELINE_STAGE_RUNS.is_file() else {"stages": {}}
    rows = []
    for number in range(1, 6):
        run = saved.get("stages", {}).get(str(number))
        if not run:
            rows.append({"stage": number, "workflow_id": None, "state": "not-started", "pipeline": None})
            continue
        handle = client.get_workflow_handle(run["workflow_id"])
        pipeline = None
        try:
            description = await handle.describe(rpc_timeout=timedelta(seconds=3))
            state = description.status.name.lower().replace("_", "-")
            try:
                pipeline = await handle.query(PipelineStageWorkflow.state, rpc_timeout=timedelta(seconds=3))
            except Exception:
                pipeline = None
        except RPCError:
            state = "unavailable"
        rows.append({**run, "stage": number, "state": state, "pipeline": pipeline})
    return rows


@app.get("/api/workflows/chunk")
async def chunk_workflow_status(request: Request):
    return await current_chunk_workflow(request.app.state.temporal)


@app.get("/api/workflow-pipeline")
async def workflow_pipeline(request: Request):
    """Describe the Microsoft PDF -> Markdown -> approval -> chunks pipeline."""
    approval = document_approval_status("microsoft")
    source = PDF / "microsoft.pdf"
    markdown = document_pdf_artifact("microsoft", "markdown")
    chunk_folder = MICROSOFT_PDF_DIR / "docling_hierarchial"
    manifest_path = chunk_folder / "manifest.json"
    manifest = read_json(manifest_path) if manifest_path.is_file() else {}
    section_manifest_path = MICROSOFT_PDF_DIR / "section_chunks" / "manifest.json"
    section_manifest = read_json(section_manifest_path) if section_manifest_path.is_file() else {}
    source_matches = bool(
        manifest.get("source_sha256")
        and manifest.get("source_sha256") == approval["source_sha256"]
    )
    local_index_path = OUTPUT / "indexes" / "local-docling-hierarchical" / "manifest.json"
    cohere_index_path = OUTPUT / "indexes" / "cohere-docling-hierarchical" / "manifest.json"
    local_index = read_json(local_index_path) if local_index_path.is_file() else {}
    cohere_index = read_json(cohere_index_path) if cohere_index_path.is_file() else {}
    return {
        "document": "microsoft",
        "title": "Microsoft · FY2026",
        "source": {
            "name": source.name,
            "available": source.is_file(),
            "bytes": source.stat().st_size if source.is_file() else 0,
            "pages": approval["expected_pages"],
            "sha256": approval["source_sha256"],
        },
        "markdown": {
            "name": markdown.name,
            "available": markdown.is_file(),
            "bytes": markdown.stat().st_size if markdown.is_file() else 0,
            "sha256": approval["markdown_sha256"],
        },
        "approval": approval,
        "chunks": {
            "folder": "docling_hierarchial",
            "available": manifest_path.is_file() and (chunk_folder / "chunks.jsonl").is_file(),
            "count": manifest.get("chunk_count", 0),
            "pages": manifest.get("pdf_pages", 0),
            "chunkifier": manifest.get("chunkifier"),
            "generated_at": manifest.get("generated_at"),
            "source_matches": source_matches,
            "up_to_date": bool(manifest_path.is_file() and source_matches),
        },
        "section_chunks": {
            "folder": "section_chunks",
            "available": section_manifest_path.is_file(),
            "count": section_manifest.get("chunk_count", 0),
            "source_count": section_manifest.get("source_chunk_count", 0),
            "source_matches": section_manifest.get("source_sha256") == approval["source_sha256"],
        },
        "indexes": {
            "local": {
                "available": local_index_path.is_file(),
                "manifest": local_index,
                "source_matches": local_index.get("source_sha256") == approval["source_sha256"],
                "retrieval_methods": local_index.get("retrieval_methods", ["bm25", "vector", "hybrid"]),
            },
            "cohere": {
                "available": cohere_index_path.is_file(),
                "manifest": cohere_index,
                "source_matches": cohere_index.get("source_sha256") == approval["source_sha256"],
                "retrieval_methods": ["bm25", "vector", "hybrid"],
            },
        },
        "stage_runs": await current_stage_workflows(request.app.state.temporal),
        "workflow": await current_chunk_workflow(request.app.state.temporal),
    }


@app.get("/api/chunk-annotations")
def chunk_annotations(chunk_set: Literal["docling", "section"] = "docling"):
    folder = "section_chunks" if chunk_set == "section" else "docling_hierarchial"
    chunks_path = MICROSOFT_PDF_DIR / folder / "chunks.jsonl"
    if not chunks_path.is_file():
        raise HTTPException(503, "Canonical Docling chunks are not available")
    annotations = {}
    chunk_ids = set()
    for line in chunks_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        chunk_ids.add(row["id"])
        start = int(row.get("source_chunk_start", row["id"].rsplit("-", 1)[1]))
        end = int(row.get("source_chunk_end", start))
        label = f"{start:05}–{end:05}" if start != end else f"{start:05}"
        for page, bbox in row.get("page_bounds", {}).items():
            annotations.setdefault(int(page), []).append({
                "chunk": start, "chunk_end": end, "label": label, "id": row["id"], "bbox": bbox,
            })
    pages = []
    for page in range(1, 89):
        detected = read_json(path_for("microsoft", page) / "detected.json")
        pages.append({
            "page": page,
            "width": detected["width"],
            "height": detected["height"],
            "source": f"/artifacts/microsoft/pages/page-{page:04}/source.png",
            "annotations": annotations.get(page, []),
        })
    return {"document": "microsoft", "chunk_set": chunk_set, "chunks": len(chunk_ids),
            "annotations": sum(len(row["annotations"]) for row in pages), "pages": pages}


def context_summary() -> dict:
    manifest = initialize_catalog()
    chunks = []
    counts = {"unprocessed": 0, "processing": 0, "completed": 0, "failed": 0}
    for number in range(1, manifest["chunk_count"] + 1):
        record = read_json(CONTEXT_OUTPUT / f"chunk-{number:05}.json")
        status = record.get("context_status", "unprocessed")
        counts[status] = counts.get(status, 0) + 1
        chunks.append({
            "number": number,
            "id": record["id"],
            "pages": record["pages"],
            "page_start": record.get("page_start", record["pages"][0]),
            "page_end": record.get("page_end", record["pages"][-1]),
            "section": record.get("section", ""),
            "status": status,
            "estimated_chunk_tokens": estimate_tokens(record["text"]),
            "processed_at": record.get("processed_at"),
            "usage": record.get("usage"),
            "cost": record.get("cost"),
            "error": record.get("error"),
        })
    return {**manifest, "counts": counts, "chunks": chunks}


@app.get("/api/contextassy")
def contextual_chunks_status():
    return context_summary()


@app.get("/api/contextassy/chunks/{number}")
def contextual_chunk(number: int):
    manifest = initialize_catalog()
    if not 1 <= number <= manifest["chunk_count"]:
        raise HTTPException(404, "Unknown chunk")
    record = read_json(CONTEXT_OUTPUT / f"chunk-{number:05}.json")
    chunk_prompt = CHUNK_INSTRUCTION.format(chunk=record["text"].strip())
    return {**record, "number": number, "estimate": {
        "document_tokens": manifest["document_estimated_tokens"],
        "chunk_tokens": estimate_tokens(chunk_prompt),
        "total_input_tokens": manifest["document_estimated_tokens"] + estimate_tokens(chunk_prompt),
        "method": "characters divided by four; actual provider usage is saved after processing",
    }}


@app.post("/api/contextassy/preprocess", status_code=202)
async def preprocess_contextual_chunks(request: Request):
    check_origin(request)
    initialize_catalog()
    async with LOCK:
        workflow_id = f"contextassy-first-ten-{uuid4().hex[:16]}"
        try:
            handle = await request.app.state.temporal.start_workflow(
                ContextualizeFirstTenWorkflow.run,
                id=workflow_id,
                task_queue=QUEUE,
                execution_timeout=timedelta(hours=2),
                rpc_timeout=timedelta(seconds=5),
            )
        except RPCError as error:
            raise HTTPException(503, "Temporal could not start contextual preprocessing") from error
        write_json(CONTEXT_WORKFLOW_RUN, {"workflow_id": handle.id, "started_at": datetime.now(timezone.utc).isoformat()})
        return {"workflow_id": handle.id, "status": "started", "chunks": list(range(1, 11))}


@app.post("/api/contextassy/preprocess/11-100", status_code=202)
async def preprocess_contextual_chunks_11_100(request: Request):
    check_origin(request)
    initialize_catalog()
    async with LOCK:
        workflow_id = f"contextassy-11-100-{uuid4().hex[:16]}"
        try:
            handle = await request.app.state.temporal.start_workflow(
                ContextualizeRangeWorkflow.run,
                args=[11, 100],
                id=workflow_id,
                task_queue=QUEUE,
                execution_timeout=timedelta(hours=8),
                rpc_timeout=timedelta(seconds=5),
            )
        except RPCError as error:
            raise HTTPException(503, "Temporal could not start chunks 11–100 preprocessing") from error
        return {"workflow_id": handle.id, "status": "started", "range": [11, 100],
                "force": False, "protected_completed_range": [1, 10]}


@app.post("/api/contextassy/preprocess-range", status_code=202)
async def preprocess_contextual_chunk_range(body: ContextRange, request: Request):
    check_origin(request)
    manifest = initialize_catalog()
    if body.start > body.end or body.end > manifest["chunk_count"]:
        raise HTTPException(422, f"Range must be ordered and within 1–{manifest['chunk_count']}")
    workflow_id = f"contextassy-{body.start}-{body.end}-{uuid4().hex[:16]}"
    try:
        handle = await request.app.state.temporal.start_workflow(
            ContextualizeRangeWorkflow.run,
            args=[body.start, body.end],
            id=workflow_id,
            task_queue=QUEUE,
            execution_timeout=timedelta(hours=12),
            rpc_timeout=timedelta(seconds=5),
        )
    except RPCError as error:
        raise HTTPException(503, "Temporal could not start contextual range preprocessing") from error
    return {"workflow_id": handle.id, "status": "started", "range": [body.start, body.end],
            "force": False, "completed_chunks_are_skipped": True}


@app.post("/api/contextassy/chunks/{number}/reprocess", status_code=202)
async def reprocess_contextual_chunk(number: int, body: ContextReprocess, request: Request):
    check_origin(request)
    manifest = initialize_catalog()
    if not 1 <= number <= manifest["chunk_count"]:
        raise HTTPException(404, "Unknown chunk")
    workflow_id = f"contextassy-{number:05}-{uuid4().hex[:12]}"
    try:
        handle = await request.app.state.temporal.start_workflow(
            ContextualizeChunkWorkflow.run,
            args=[number, body.force],
            id=workflow_id,
            task_queue=QUEUE,
            execution_timeout=timedelta(minutes=15),
            rpc_timeout=timedelta(seconds=5),
        )
    except RPCError as error:
        raise HTTPException(503, "Temporal could not start contextual reprocessing") from error
    return {"workflow_id": handle.id, "status": "started", "chunk": number}


@app.post("/api/workflows/chunk", status_code=202)
async def start_chunk_workflow(request: Request, body: PipelineRun | None = None):
    check_origin(request)
    config = (body or PipelineRun()).model_dump()
    async with LOCK:
        current_run = await current_chunk_workflow(request.app.state.temporal)
        if current_run["state"] == "running":
            return current_run
        stage_runs = await current_stage_workflows(request.app.state.temporal)
        if any(row["state"] == "running" for row in stage_runs):
            raise HTTPException(409, "An individual pipeline stage is currently running")
        workflow_id = f"sec-durable-microsoft-{uuid4().hex[:16]}"
        try:
            handle = await request.app.state.temporal.start_workflow(
                DurableDocumentPipelineV2Workflow.run,
                args=[config],
                id=workflow_id,
                task_queue=QUEUE,
                execution_timeout=timedelta(days=7),
                rpc_timeout=timedelta(seconds=5),
            )
        except RPCError as error:
            raise HTTPException(503, "Temporal could not start the chunk workflow") from error
        write_json(CHUNK_WORKFLOW_RUN, {
            "workflow_id": handle.id,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "documents": ["microsoft"],
            "config": config,
        })
        return await current_chunk_workflow(request.app.state.temporal)


async def start_pipeline_stage(stage: int, request: Request, body: PipelineRun | None) -> dict:
    if stage not in range(1, 6):
        raise HTTPException(404, "Pipeline stage must be between 1 and 5")
    check_origin(request)
    config = (body or PipelineRun()).model_dump()
    async with LOCK:
        parent = await current_chunk_workflow(request.app.state.temporal)
        if parent["state"] == "running":
            raise HTTPException(409, "The full durable pipeline is currently running")
        stage_runs = await current_stage_workflows(request.app.state.temporal)
        active = next((row for row in stage_runs if row["state"] == "running"), None)
        if active:
            if active["stage"] == stage:
                return active
            raise HTTPException(409, f"Pipeline stage {active['stage']} is currently running")
        workflow_id = f"sec-microsoft-stage-{stage}-{uuid4().hex[:16]}"
        stage_request = {"stage": stage, "document": "microsoft", **config}
        try:
            handle = await request.app.state.temporal.start_workflow(
                PipelineStageWorkflow.run,
                args=[stage_request],
                id=workflow_id,
                task_queue=QUEUE,
                execution_timeout=timedelta(days=7 if stage == 3 else 1),
                rpc_timeout=timedelta(seconds=5),
            )
        except RPCError as error:
            raise HTTPException(503, f"Temporal could not start pipeline stage {stage}") from error
        saved = read_json(PIPELINE_STAGE_RUNS) if PIPELINE_STAGE_RUNS.is_file() else {"stages": {}}
        saved.setdefault("stages", {})[str(stage)] = {
            "workflow_id": handle.id,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "config": config,
        }
        saved["updated_at"] = datetime.now(timezone.utc).isoformat()
        write_json(PIPELINE_STAGE_RUNS, saved)
        return next(row for row in await current_stage_workflows(request.app.state.temporal)
                    if row["stage"] == stage)


@app.post("/api/workflow-pipeline/stages/{stage}/run", status_code=202)
async def run_pipeline_stage(stage: int, request: Request, body: PipelineRun | None = None):
    return await start_pipeline_stage(stage, request, body)


@app.post("/api/workflow-pipeline/stages/{stage}/restart", status_code=202)
async def restart_pipeline_stage(stage: int, request: Request, body: PipelineRun | None = None):
    return await start_pipeline_stage(stage, request, body)


@app.get("/verify")
def verification_view():
    return FileResponse(ROOT / "src" / "ui" / "dist" / "index.html",
                        headers={"Cache-Control": "no-store"})


@app.get("/workflow")
def workflow_view():
    return RedirectResponse("/chunkingreview", status_code=307)


@app.get("/chunkingreview")
def chunking_review_view():
    return FileResponse(ROOT / "src" / "ui" / "dist" / "index.html",
                        headers={"Cache-Control": "no-store"})


@app.get("/durableworkflow")
def durable_workflow_view():
    return FileResponse(ROOT / "src" / "ui" / "dist" / "index.html",
                        headers={"Cache-Control": "no-store"})


@app.get("/contextassy")
def contextassy_view():
    return FileResponse(ROOT / "src" / "ui" / "dist" / "index.html",
                        headers={"Cache-Control": "no-store"})


@app.get("/compare")
def compare_view():
    return FileResponse(ROOT / "src" / "ui" / "dist" / "index.html",
                        headers={"Cache-Control": "no-store"})


@app.get("/api/compare")
def compare_status():
    parser_results = {name: comparison_parser_status(name) for name in COMPARISON_PARSERS}
    boxes_by_page = {}
    for name, result in parser_results.items():
        for row in result.get("pages", []):
            for box in row.get("boxes", []):
                boxes_by_page.setdefault(int(row["page"]), []).append({
                    **box,
                    "parser": name,
                    "parser_label": COMPARISON_PARSERS[name]["label"],
                    "color": COMPARISON_PARSERS[name]["color"],
                })
    pages = []
    for row in comparison_pages():
        page = row["page"]
        pages.append({
            **row,
            "source": f"/artifacts/microsoft/pages/page-{page:04}/source.png",
            "boxes": boxes_by_page.get(page, []),
        })
    summaries = [{
        "id": name,
        **COMPARISON_PARSERS[name],
        **{key: result.get(key) for key in (
            "status", "message", "generated_at", "box_count", "table_count", "figure_count"
        )},
    } for name, result in parser_results.items()]
    return {"document": "microsoft", "title": "Microsoft · FY2026 parser comparison",
            "page_count": len(pages), "parsers": summaries, "pages": pages}


@app.post("/api/compare/{parser}/run", status_code=202)
def start_compare_parser(parser: str, background_tasks: BackgroundTasks, request: Request):
    check_origin(request)
    if parser not in COMPARISON_PARSERS:
        raise HTTPException(404, "Unknown comparison parser")
    previous = comparison_parser_status(parser)
    if previous.get("status") == "running":
        raise HTTPException(409, f"{COMPARISON_PARSERS[parser]['label']} is already running")
    write_comparison_result(parser, comparison_result(
        parser, [], status="running", message="Detection is queued in the API process"
    ))
    background_tasks.add_task(run_comparison_parser, parser)
    return {"parser": parser, "status": "running"}


@app.get("/context-chunk-viewer")
def context_chunk_viewer():
    return FileResponse(ROOT / "src" / "ui" / "context-viewer.html",
                        headers={"Cache-Control": "no-store",
                                 "Content-Security-Policy": "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'"})


@app.get("/chunk-pdf-viewer")
def chunk_pdf_viewer():
    return FileResponse(ROOT / "src" / "ui" / "chunk-viewer.html",
                        headers={"Cache-Control": "no-store",
                                 "Content-Security-Policy": "default-src 'self'; img-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'"})


@app.get("/compare-viewer")
def compare_viewer():
    return FileResponse(ROOT / "src" / "ui" / "compare-viewer.html",
                        headers={"Cache-Control": "no-store",
                                 "Content-Security-Policy": "default-src 'self'; img-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'"})


@app.post("/api/documents/{document}/pages/{page}/extract", status_code=202)
async def extract(document: str, page: int, expected: ExtractionRequest, request: Request):
    check_origin(request)
    folder = path_for(document, page)
    async with LOCK:
        try:
            return await start_extraction(request.app.state.temporal, folder, document, page,
                                          expected.revision, expected.verification_mode)
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
        except RPCError as error:
            raise HTTPException(503, "Temporal could not start extraction. Try again.") from error
        except RuntimeError as error:
            raise HTTPException(503, str(error)) from error


async def figure_output(document: str, page: int, box_id: str, request: Request):
    folder = path_for(document, page)
    _, review = current(folder)
    box = next((item for item in review["boxes"] if item["id"] == box_id), None)
    if box is None:
        raise HTTPException(404, "Unknown box")
    _, reports = await extraction_status(request.app.state.temporal, folder, review)
    report_path = next((item for item in reports if item.parent.name == box_id), None)
    if report_path is None:
        raise HTTPException(409, "Extract this approved figure before reviewing it")
    if read_json(report_path).get("content_type") != "figure":
        raise HTTPException(409, "This box does not have a figure reconstruction")
    return report_path.parent, box


@app.post("/api/documents/{document}/pages/{page}/figures/{box_id}/reconstruction-approval")
async def approve_figure_reconstruction(document: str, page: int, box_id: str,
                                        decision: PageApproval, request: Request):
    check_origin(request)
    from figure_reconstruction import approve_reconstruction
    async with LOCK:
        out, box = await figure_output(document, page, box_id, request)
        try:
            return approve_reconstruction(out, document, page, box, decision.approved)
        except ValueError as error:
            raise HTTPException(409, str(error)) from error


@app.post("/api/documents/{document}/pages/{page}/figures/{box_id}/spec-approval")
async def approve_figure_spec(document: str, page: int, box_id: str,
                              decision: PageApproval, request: Request):
    check_origin(request)
    from figure_reconstruction import approve_spec
    async with LOCK:
        out, _ = await figure_output(document, page, box_id, request)
        try:
            return approve_spec(out, decision.approved)
        except (ValueError, FileNotFoundError) as error:
            raise HTTPException(409, str(error)) from error


@app.get("/api/documents/{document}/pages/{page}/figures/{box_id}/viewer")
def annotated_figure_page(document: str, page: int, box_id: str):
    folder = path_for(document, page)
    detected, review = current(folder)
    box = next((item for item in review["boxes"] if item["id"] == box_id), None)
    if box is None:
        raise HTTPException(404, "Unknown figure box")
    left, top, right, bottom = box["bbox"]
    style = (f"left:{left/detected['width']*100:.6f}%;top:{top/detected['height']*100:.6f}%;"
             f"width:{(right-left)/detected['width']*100:.6f}%;"
             f"height:{(bottom-top)/detected['height']*100:.6f}%")
    source = str((folder / "source.png").relative_to(OUTPUT))
    markup = f"""<!doctype html><meta charset='utf-8'><style>
html,body{{margin:0;background:#34434a;height:100%;overflow:auto}}main{{position:relative;width:min(100%,900px);margin:auto}}
img{{display:block;width:100%}}.box{{position:absolute;{style};border:3px solid #10b95b;background:#25d36718;box-sizing:border-box}}
.tag{{position:absolute;left:-3px;top:-3px;transform:translateY(-100%);background:#186135;color:white;padding:3px 7px;font:14px system-ui}}
</style><main><img src='/artifacts/{source}' alt='PDF page {page}'><div class='box'><span class='tag'>figure</span></div></main>"""
    return HTMLResponse(markup, headers={"Cache-Control": "no-store",
        "Content-Security-Policy": "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; sandbox"})


@app.post("/api/documents/{document}/pages/{page}/{action}")
async def record_review(document: str, page: int, action: Literal["save","approve"], review: Review, request: Request):
    check_origin(request)
    folder = path_for(document, page)
    async with LOCK:
        detected, previous = current(folder)
        if review.revision != previous["revision"]:
            raise HTTPException(409, "This review changed. Reload before editing.")
        boxes = [
            {**box.model_dump(mode="json"), "detector": detector(box.evidence)}
            for box in review.boxes
        ]
        if len({box["id"] for box in boxes}) != len(boxes):
            raise HTTPException(422, "Duplicate box IDs")
        for box in review.boxes:
            left, top, right, bottom = box.bbox
            if not (0 <= left < right <= detected["width"] and 0 <= top < bottom <= detected["height"]):
                raise HTTPException(422, "Every box must fit on the source page")
        approved = action == "approve"
        revision = previous["revision"] + 1
        result = {"revision": revision, "boxes": boxes, "approved": approved}
        if approved:
            snapshot = folder / "approvals" / f"{revision}.json"
            if snapshot.is_file():
                saved = read_json(snapshot)
                for box in saved["boxes"]:
                    box.setdefault("detector", detector(box.get("evidence", "manual")))
                if saved != result:
                    raise HTTPException(409, "Retry the pending approval with the original boxes.")
            else:
                write_json(snapshot, result)
        write_json(folder / "review.json", result)
        return result


@app.get("/artifacts/{artifact:path}")
def artifact(artifact: str):
    candidate = (OUTPUT / artifact).resolve()
    if (not candidate.is_relative_to(OUTPUT) or not candidate.is_file()
        or candidate.suffix not in {".pdf", ".png", ".html", ".md", ".json", ".py"}
        or not re.fullmatch(r"(?:airbnb|alphabet|microsoft|meta|financial-statements|small-business)/pages/page-\d{4}/.+", artifact)):
        raise HTTPException(404)
    media = mimetypes.guess_type(candidate)[0]
    return FileResponse(candidate, media_type=media,
                        headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
                                 "X-Content-Type-Options": "nosniff", "Cache-Control": "no-cache"})


app.mount("/", StaticFiles(directory=ROOT / "src" / "ui" / "dist", html=True), name="review-ui")
