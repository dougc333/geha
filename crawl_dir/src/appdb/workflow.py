"""The Pipeline tab: extract, chunk, mask PII, review, approve, index.

Extraction runs the same ``process_document`` command as the terminal, one document at a time.
"""

from __future__ import annotations

import asyncio
import json
import statistics
import sys
import threading
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pymupdf
from aiohttp import web

from ..pipeline import bm25_index, plan_indexes
from ..pipeline.artifact_io import FAMILIES, run_id as new_run_id
from ..pipeline.docling_chunks import CHUNKER
from ..pipeline.chunk_noise import resolve_run
from ..pipeline.masking import mask_run_chunks, masking_report
from ..pipeline.page_approvals import approve_page, approved_pages, page_files
from ..pipeline.promotion import promote_run, promotion_blockers
from .api import DB, ROOTS, read_body, run_sync, username
from .auth import PERMISSIONS, visible_labels
from .database import now_iso
from .hidden import documents_hidden_by_path, removed_documents
from .pii import mask

Extractor = Callable[[Path, dict[str, Any]], Awaitable[None]]
EXTRACTOR = web.AppKey("extractor", object)
QUEUE = web.AppKey("job_queue", asyncio.Queue)
# Called with (app, job) after each extraction, whether it worked or not.
AFTER_JOB = web.AppKey("after_job", list)
REVIEW_LOCK = web.AppKey("review_lock", asyncio.Lock)
EXTRACT_TIMEOUT = 60 * 60
PDF_LOCK = threading.Lock()  # PyMuPDF can't be used by two threads at once
# Reviewed HTML is shown in a sandboxed frame. This also stops it from loading anything.
NO_LOADING = (
    '<meta http-equiv="Content-Security-Policy" '
    "content=\"default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:\">"
)


async def extract_with_command(crawl_root: Path, job: dict[str, Any]) -> None:
    family, document = job["rel_path"].split("/", 1)
    key = plan_indexes.index_key(job["rel_path"])
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "crawl_dir.src.process_document", family, document,
        *(("--plan-year", key.split("-")[1]) if key else ()),
        "--document-version", job["version"], "--run-id", job["run_id"].rsplit("/", 1)[1], "--root", str(crawl_root),
        cwd=crawl_root.parent, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, stderr = await asyncio.wait_for(process.communicate(), EXTRACT_TIMEOUT)
    except asyncio.TimeoutError as error:
        raise RuntimeError("Stopped: extraction took more than an hour.") from error
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    if process.returncode:
        lines = stderr.decode(errors="replace").strip().splitlines()
        raise RuntimeError(lines[-1] if lines else f"Extraction stopped with code {process.returncode}.")


async def _work(app: web.Application) -> None:
    db = app[DB]
    while True:
        number = await app[QUEUE].get()
        with db.connect() as conn:
            started = conn.execute(
                "UPDATE jobs SET status = 'running', started_at = ? WHERE id = ? AND status = 'queued'", (now_iso(), number)
            )
        if not started.rowcount:  # taken out of the queue
            continue
        job = db.row("SELECT * FROM jobs WHERE id = ?", (number,))
        status, error = "done", ""
        try:
            await app[EXTRACTOR](app[ROOTS][0], job)
            await asyncio.to_thread(mask_run_chunks, resolve_run(app[ROOTS][1], job["run_id"]))
            await run_sync(app)
        except Exception as problem:  # one bad document must not stop the queue
            status, error = "failed", mask(str(problem))[0][:500] or type(problem).__name__
        with db.connect() as conn:
            conn.execute(
                "UPDATE jobs SET status = ?, error = ?, finished_at = ? WHERE id = ?",
                (status, error, now_iso(), job["id"]),
            )
        for hook in app[AFTER_JOB]:
            try:
                await hook(app, job)
            except Exception as problem:  # the queue goes on
                print(f"After {job['run_id']}: {problem!r}")


async def _worker(app: web.Application) -> AsyncIterator[None]:
    with app[DB].connect() as conn:
        conn.execute(
            "UPDATE jobs SET status = 'failed', error = 'The server stopped before this finished.', finished_at = ? "
            "WHERE status IN ('queued', 'running')", (now_iso(),),
        )
    task = asyncio.create_task(_work(app))
    yield
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


# ------------------------------------------------------------------- where each document is


def _labels(app: web.Application) -> dict[str, str | None]:
    return {row["sha256"]: row["label"] for row in app[DB].rows("SELECT sha256, label FROM documents")}


def _index_path(app: web.Application) -> Path:
    return app[ROOTS][0] / "index" / "bm25.sqlite"


def _load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def _run_state(run_dir: Path) -> dict[str, Any]:
    """The step a run is at, and what stops it."""
    qc, report = _load(run_dir / "qc-report.json"), masking_report(run_dir)
    pages = [path.name for path in (run_dir / "pages").glob("page-*")]
    errors = qc.get("structural_errors") or []
    state = {
        "step": "review" if report else "mask", "problem": "", "pages": len(pages),
        "pages_approved": len(approved_pages(run_dir)),
        "values_masked": sum(report["values_masked"].values()) if report else None,
    }
    if errors or (qc.get("visual_verification") or {}).get("status") == "failed":
        state.update(step="failed", problem=f"Failed its checks: {len(errors)} errors" if errors else "Failed the visual check")
    elif qc.get("status") not in ("passed", "needs_visual_review") or not pages:
        state.update(step="failed", problem="Has no usable check report")
    return state


def _overview(app: web.Application) -> dict[str, Any]:
    db, (_, runs_root, reviewed_root) = app[DB], app[ROOTS]
    labels = _labels(app)
    index = bm25_index.describe(_index_path(app))
    in_index = index["documents"] if index else {}
    approved: dict[str, dict[str, Any]] = {}
    for entry in bm25_index.newest_approved(reviewed_root).values():
        if entry["sha256"] not in approved or entry["full"]:
            approved[entry["sha256"]] = entry
    jobs: dict[str, dict[str, Any]] = {}
    starters = {}
    for job in db.rows("SELECT * FROM jobs ORDER BY id"):
        jobs[job["sha256"]] = job
        starters[job["run_id"]] = job["created_by"]
    newest: dict[str, str] = {}
    for run in db.rows("SELECT id, sha256 FROM runs WHERE sha256 IS NOT NULL ORDER BY created_at, id"):
        if (runs_root / run["id"] / "candidate" / "chunks.jsonl").is_file():
            newest[run["sha256"]] = run["id"]
    paths: dict[str, str] = {}
    for file in db.rows("SELECT rel_path, sha256 FROM raw_files ORDER BY rel_path"):
        # The same PDF can sit in two folders. Use one that the pipeline accepts.
        if paths.get(file["sha256"], "").split("/")[0] not in FAMILIES:
            paths[file["sha256"]] = file["rel_path"]
    no_text = {row["sha256"] for row in db.rows("SELECT sha256 FROM raw_scans WHERE NOT has_text")}

    documents, hidden, removed = [], documents_hidden_by_path(db, app[ROOTS][0]), removed_documents(db)
    for row in db.rows("SELECT sha256, title, family, label FROM documents ORDER BY family, title"):
        digest = row["sha256"]
        if digest in hidden:
            continue
        path, run, done, job = paths.get(digest), newest.get(digest), approved.get(digest), jobs.get(digest)
        cannot = (
            "The source PDF is not in raw/" if not path
            else f"The pipeline doesn't accept the {path.split('/')[0]} folder" if path.split("/")[0] not in FAMILIES
            else "This PDF is an image with no text, so it needs the scanned-form workflow" if digest in no_text
            else ""
        )
        item = {
            **row, "run": run, "started_by": starters.get(run), "approved_id": None, "approval": None,
            "step": "extract", "problem": cannot, "can_start": not cannot, "indexed": False,
            "pages": 0, "pages_approved": 0, "values_masked": None, "queued": bool(job and job["status"] == "queued"),
        }
        # A run started here that isn't approved yet comes before an older approval.
        if done and not (run in starters and run.rsplit("/", 1)[1] != done["run_id"]):
            item.update(
                step="approved", problem="", approved_id=done["approved_id"],
                approval="run" if done["full"] else "pages",
                indexed=in_index.get(done["approved_id"]) == row["label"] and row["label"] is not None,
            )
        elif run:
            item.update(_run_state(runs_root / run))
        if job and job["status"] in ("queued", "running"):
            item.update(step="working", problem="", can_start=False)
        elif job and job["status"] == "failed":
            item["problem"] = f"Last extraction failed: {job['error']}"
        # Chunks that today's chunking code didn't make, so they can be replaced together.
        item["old_chunks"] = bool(run) and item["can_start"] and (
            (_load(runs_root / run / "run-manifest.json") or {}).get("chunker") != CHUNKER)
        # A removed document keeps its place in the list, but nothing it went through counts.
        item["removed"] = digest in removed
        if item["removed"]:
            item.update(problem="Removed. Put it back first.", can_start=False, old_chunks=False)
        documents.append(item)
    if index:
        index = {**index, "documents": len(in_index), "stale": in_index != bm25_index.wanted(reviewed_root, labels)}
    return {"documents": documents, "index": index}


async def get_pipeline(request: web.Request) -> web.Response:
    return web.json_response(await asyncio.to_thread(_overview, request.app))


async def post_remove(request: web.Request) -> web.Response:
    """Take a document out of the app, or put it back. Its PDF, runs and approvals stay on disk."""
    body, db = await read_body(request), request.app[DB]
    digest, removed = str(body.get("sha256", "")), body.get("removed")
    if not isinstance(removed, bool):
        raise web.HTTPUnprocessableEntity(text="removed must be true or false.")
    row = db.row("SELECT family, title FROM documents WHERE sha256 = ?", (digest,))
    if row is None:
        raise web.HTTPNotFound(text="No such document.")
    with db.connect() as conn:
        if removed:
            if conn.execute("SELECT 1 FROM jobs WHERE sha256 = ? AND status IN ('queued', 'running')", (digest,)).fetchone():
                raise web.HTTPConflict(text="This document is in the Docling queue. Remove it from the queue first.")
            conn.execute("INSERT OR IGNORE INTO removed_documents VALUES (?, ?, ?)", (digest, username(request), now_iso()))
        else:
            conn.execute("DELETE FROM removed_documents WHERE sha256 = ?", (digest,))
    db.audit(username(request), "document.remove" if removed else "document.restore", f"{row['family']}/{row['title']}")
    return web.json_response({})


# ------------------------------------------------------------------- extract and mask


async def post_start_older(request: web.Request) -> web.Response:
    """Queue every document whose chunks were made by older code."""
    db = request.app[DB]
    overview, queued = await asyncio.to_thread(_overview, request.app), 0
    for item in overview["documents"]:
        if item["old_chunks"]:
            path = next(
                row["rel_path"] for row in db.rows("SELECT rel_path FROM raw_files WHERE sha256 = ? ORDER BY rel_path", (item["sha256"],))
                if row["rel_path"].split("/")[0] in FAMILIES
            )
            queued += queue_run(request.app, item["sha256"], path, username(request)) is not None
    return web.json_response({"queued": queued}, status=202)


async def post_start(request: web.Request) -> web.Response:
    body, db = await read_body(request), request.app[DB]
    digest = str(body.get("sha256", ""))
    overview = await asyncio.to_thread(_overview, request.app)
    item = next((item for item in overview["documents"] if item["sha256"] == digest), None)
    if item is None:
        raise web.HTTPNotFound(text="No such document.")
    if not item["can_start"]:
        raise web.HTTPConflict(text=item["problem"] or "This document is already being extracted.")
    path = next(
        row["rel_path"] for row in db.rows("SELECT rel_path FROM raw_files WHERE sha256 = ? ORDER BY rel_path", (digest,))
        if row["rel_path"].split("/")[0] in FAMILIES
    )
    run = queue_run(request.app, digest, path, username(request))
    if run is None:
        raise web.HTTPConflict(text="This document is already being extracted.")
    return web.json_response({"run": run}, status=202)


def queue_run(app: web.Application, digest: str, path: str, who: str) -> str | None:
    """Queue one extraction and return its run, or None if this document is already queued or running."""
    db = app[DB]
    family, document = path.split("/", 1)
    document_id = "--".join(Path(document).with_suffix("").parts)
    version, number = digest[:12], 1
    while (app[ROOTS][2] / family / document_id / version).exists():
        number += 1
        version = f"{digest[:12]}-{number}"
    run = f"{family}/{document_id}/{new_run_id()}"
    with db.connect() as conn:
        job = conn.execute(
            "INSERT INTO jobs (sha256, run_id, rel_path, version, status, created_by, created_at, pages) "
            "SELECT ?, ?, ?, ?, 'queued', ?, ?, ? "
            "WHERE NOT EXISTS (SELECT 1 FROM jobs WHERE sha256 = ? AND status IN ('queued', 'running'))",
            (digest, run, path, version, who, now_iso(), len(page_sizes(app[ROOTS][0] / "raw" / path)), digest),
        )
    if not job.rowcount:
        return None
    db.audit(who, "run.start", run)
    app[QUEUE].put_nowait(job.lastrowid)
    return run


# From 54 runs in October: about 10 seconds to load the models, then 0.9 seconds a page.
SECONDS_TO_START, SECONDS_PER_PAGE = 10, 0.9


def _usual_seconds(pages: int | None) -> float:
    return SECONDS_TO_START + SECONDS_PER_PAGE * (pages or 1)


def _queue(app: web.Application) -> dict[str, Any]:
    """The document being extracted, those waiting, and how long each should take."""
    db = app[DB]

    def seconds(job: dict[str, Any]) -> float:
        return (datetime.fromisoformat(job["finished_at"]) - datetime.fromisoformat(job["started_at"])).total_seconds()

    recent = db.rows(
        "SELECT * FROM jobs WHERE status = 'done' AND started_at IS NOT NULL AND finished_at IS NOT NULL ORDER BY id DESC LIMIT 9"
    )
    # How this computer's last runs compared with the usual time. The 1 keeps one odd run from deciding it.
    pace = statistics.median([1, *(seconds(job) / _usual_seconds(job["pages"]) for job in recent)])
    now, jobs = datetime.now(timezone.utc), []
    for job in db.rows(
        "SELECT j.*, d.title FROM jobs j JOIN documents d USING (sha256) WHERE status IN ('queued', 'running') ORDER BY status DESC, j.id"
    ):
        estimate = round(_usual_seconds(job["pages"]) * min(max(pace, 0.25), 6))
        elapsed = (now - datetime.fromisoformat(job["started_at"])).total_seconds() if job["started_at"] else 0
        jobs.append({
            "id": job["id"], "title": job["title"], "pages": job["pages"], "running": job["status"] == "running",
            "estimate": estimate, "remaining": round(estimate - elapsed),
        })
    return {"jobs": jobs, "learned_from": len(recent)}


async def get_queue(request: web.Request) -> web.Response:
    return web.json_response(_queue(request.app))


async def post_unqueue(request: web.Request) -> web.Response:
    """Take a waiting document out of the queue. One that has started runs to the end."""
    number = (await read_body(request)).get("id")
    db = request.app[DB]
    job = db.row("SELECT * FROM jobs WHERE id = ?", (number,)) if isinstance(number, int) else None
    with db.connect() as conn:
        gone = conn.execute("DELETE FROM jobs WHERE id = ? AND status = 'queued'", (job["id"],)).rowcount if job else 0
    if not gone:
        raise web.HTTPConflict(text="It already started, or isn't in the queue.")
    db.audit(username(request), "run.unqueue", job["run_id"])
    return web.json_response({})


async def post_mask(request: web.Request) -> web.Response:
    run_dir, _ = open_run(request, (await read_body(request)).get("id"), shows_text=False)
    report = await asyncio.to_thread(mask_run_chunks, run_dir)
    return web.json_response(report)


# ------------------------------------------------------------------- review and approve


def open_run(request: web.Request, run: Any, *, shows_text: bool = True) -> tuple[Path, dict[str, Any]]:
    """The run's folder and document. Text is only for roles that may see the document."""
    try:
        run_dir = resolve_run(request.app[ROOTS][1], str(run or ""))
    except ValueError as error:
        raise web.HTTPNotFound(text="No such run.") from error
    row = request.app[DB].row(
        "SELECT r.id, d.sha256, d.label, d.title FROM runs r JOIN documents d USING (sha256) WHERE r.id = ?",
        (run_dir.relative_to(request.app[ROOTS][1]).as_posix(),),
    )
    visible = visible_labels(request["user"]["role"])
    if row is None or (shows_text and (row["label"] or "unlabeled") not in visible):
        raise web.HTTPNotFound(text="No such run, or your role can't open it.")
    return run_dir, row


def sees_original(request: web.Request, row: dict[str, Any]) -> bool:
    return row["label"] == "public" or "pii.reveal" in PERMISSIONS[request["user"]["role"]]


def _cannot_approve(request: web.Request, row: dict[str, Any]) -> str:
    starter = request.app[DB].row("SELECT created_by FROM jobs WHERE run_id = ?", (row["id"],))
    if "runs.approve" not in PERMISSIONS[request["user"]["role"]]:
        return "Your role can't approve pages."
    if starter and starter["created_by"].casefold() == username(request).casefold():
        return "You started this run, so someone else has to approve it."
    if not sees_original(request, row):
        return "This document isn't public, and its page images can't be masked. An admin has to review it."
    return ""


def _page_dir(run_dir: Path, page: Any) -> Path:
    folder = run_dir / "pages" / f"page-{page:03d}" if isinstance(page, int) and page > 0 else None
    if folder is None or not (folder / "page-manifest.json").is_file():
        raise web.HTTPNotFound(text="No such page.")
    return folder


def page_number(request: web.Request) -> int:
    value = request.query.get("page", "")
    return int(value) if value.isascii() and value.isdigit() else 0


async def get_run(request: web.Request) -> web.Response:
    run_dir, row = open_run(request, request.query.get("id"))
    approved = await asyncio.to_thread(approved_pages, run_dir)
    pages = sorted(path.name for path in (run_dir / "pages").glob("page-*"))
    return web.json_response({
        **row, "cannot_approve": _cannot_approve(request, row), "sees_original": sees_original(request, row),
        "pages": [
            {"page": int(name.rsplit("-", 1)[1]), "approved_by": approved.get(name, {}).get("approved_by")} for name in pages
        ],
        "blockers": await asyncio.to_thread(promotion_blockers, run_dir),
        "masked": masking_report(run_dir),
    })


async def get_page(request: web.Request) -> web.Response:
    run_dir, row = open_run(request, request.query.get("id"))
    folder = _page_dir(run_dir, page_number(request))
    manifest = _load(folder / "page-manifest.json")
    try:
        names = page_files(folder)
    except ValueError as error:
        raise web.HTTPNotFound(text=str(error)) from error
    text, removed = (folder / names[1]).read_text(encoding="utf-8", errors="replace"), 0
    if row["label"] != "public":
        text, counts = mask(text)
        removed = sum(counts.values())
    html = None
    if manifest.get("html") and sees_original(request, row):
        html = NO_LOADING + (folder / names[2]).read_text(encoding="utf-8", errors="replace")
    return web.json_response({"text": text, "values_removed": removed, "html": html})


def render_page(path: Path, page: int = 1) -> bytes:
    if page < 1:
        raise ValueError("Pages start at 1.")
    with PDF_LOCK, pymupdf.open(path) as pdf:
        return pdf[page - 1].get_pixmap(dpi=110, alpha=False).tobytes("png")


def page_sizes(path: Path) -> list[tuple[float, float]]:
    with PDF_LOCK, pymupdf.open(path) as pdf:
        return [(round(page.rect.width, 1), round(page.rect.height, 1)) for page in pdf]


async def get_image(request: web.Request) -> web.Response:
    """The page as printed. An image can't be masked, so only a public one is shown to everyone."""
    run_dir, row = open_run(request, request.query.get("id"))
    folder = _page_dir(run_dir, page_number(request))
    if not sees_original(request, row):
        raise web.HTTPForbidden(text="The page image can't be masked. Only an admin can open it.")
    if not (folder / "source.pdf").is_file():
        raise web.HTTPNotFound(text="This page has no source image.")
    if row["label"] != "public":
        request.app[DB].audit(username(request), "pii.reveal_page", f"{row['id']} {folder.name}")
    return web.Response(body=await asyncio.to_thread(render_page, folder / "source.pdf"), content_type="image/png")


async def post_review(request: web.Request) -> web.Response:
    body = await read_body(request)
    run_dir, row = open_run(request, body.get("id"))
    folder = _page_dir(run_dir, body.get("page"))
    if reason := _cannot_approve(request, row):
        raise web.HTTPForbidden(text=reason)
    try:
        async with request.app[REVIEW_LOCK]:
            await asyncio.to_thread(approve_page, run_dir, folder.name, username(request))
    except ValueError as error:
        raise web.HTTPUnprocessableEntity(text=str(error)) from error
    request.app[DB].audit(username(request), "page.approve", f"{row['id']} {folder.name}")
    return web.json_response({})


async def post_approve(request: web.Request) -> web.Response:
    run_dir, row = open_run(request, (await read_body(request)).get("id"))
    if reason := _cannot_approve(request, row):
        raise web.HTTPForbidden(text=reason)
    try:
        async with request.app[REVIEW_LOCK]:
            await asyncio.to_thread(mask_run_chunks, run_dir)
            destination = await asyncio.to_thread(promote_run, run_dir, request.app[ROOTS][2], username(request))
    except FileExistsError as error:
        raise web.HTTPConflict(text="This version is already approved. Start a new run to replace it.") from error
    except (ValueError, OSError) as error:
        raise web.HTTPUnprocessableEntity(text=str(error)) from error
    approved_id = destination.relative_to(request.app[ROOTS][2]).as_posix()
    request.app[DB].audit(username(request), "run.approve", row["id"], approved_id=approved_id)
    await run_sync(request.app)
    return web.json_response({"approved_id": approved_id})


# ------------------------------------------------------------------- index


async def post_index(request: web.Request) -> web.Response:
    result = await asyncio.to_thread(
        bm25_index.build, _index_path(request.app), request.app[ROOTS][2], _labels(request.app),
        built_at=now_iso(), built_by=username(request),
    )
    request.app[DB].audit(username(request), "index.build", **result)
    return web.json_response(result)


async def get_search(request: web.Request) -> web.Response:
    path = _index_path(request.app)
    if not path.is_file():
        raise web.HTTPConflict(text="Build the index first.")
    return web.json_response(await asyncio.to_thread(
        bm25_index.search, path, request.query.get("q", ""), _labels(request.app)
    ))


def add_pipeline(app: web.Application, extractor: Extractor = extract_with_command) -> None:
    app[EXTRACTOR], app[QUEUE], app[REVIEW_LOCK] = extractor, asyncio.Queue(), asyncio.Lock()
    app[AFTER_JOB] = []
    app.cleanup_ctx.append(_worker)
    app.router.add_get("/api/pipeline", get_pipeline)
    app.router.add_get("/api/pipeline/run", get_run)
    app.router.add_get("/api/pipeline/page", get_page)
    app.router.add_get("/api/pipeline/image", get_image)
    app.router.add_get("/api/pipeline/search", get_search)
    app.router.add_post("/api/pipeline/start", post_start)
    app.router.add_post("/api/pipeline/start-older", post_start_older)
    app.router.add_get("/api/pipeline/queue", get_queue)
    app.router.add_post("/api/pipeline/unqueue", post_unqueue)
    app.router.add_post("/api/pipeline/remove", post_remove)
    app.router.add_post("/api/pipeline/mask", post_mask)
    app.router.add_post("/api/pipeline/review", post_review)
    app.router.add_post("/api/pipeline/approve", post_approve)
    app.router.add_post("/api/pipeline/index", post_index)
