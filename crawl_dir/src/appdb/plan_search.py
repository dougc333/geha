"""The BM25 Indexes and BM25 Search tabs: one index per plan group and year."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from aiohttp import web

from ..pipeline import plan_indexes
from .api import DB, ROOTS, username
from .auth import PERMISSIONS
from .database import now_iso
from .hidden import hidden_documents
from .workflow import AFTER_JOB, queue_run

BUILD_LOCK = web.AppKey("plan_index_lock", asyncio.Lock)


def _root(app: web.Application) -> Path:
    return app[ROOTS][0] / "index" / "plans"


def _files(app: web.Application) -> list[dict[str, Any]]:
    """Every PDF in raw/ with its label and its newest run that has chunks."""
    hidden, runs_root = hidden_documents(app[DB], app[ROOTS][0]), app[ROOTS][1]
    newest = {}
    for run in app[DB].rows("SELECT id, sha256 FROM runs WHERE sha256 IS NOT NULL ORDER BY created_at, id"):
        if (runs_root / run["id"] / "candidate" / "chunks.jsonl").is_file():
            newest[run["sha256"]] = run["id"]
    rows = app[DB].rows("SELECT f.rel_path, f.sha256, d.label FROM raw_files f JOIN documents d USING (sha256)")
    return [{**row, "run": newest.get(row["sha256"])} for row in rows if row["sha256"] not in hidden]


def _missing(files: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [file for documents in plan_indexes.plan(files).values() for file in documents.values() if not file["run"]]


def _waiting(app: web.Application) -> list[dict[str, Any]]:
    """Plan documents that are queued or being chunked now."""
    jobs = app[DB].rows("SELECT rel_path, status FROM jobs WHERE status IN ('queued', 'running') ORDER BY id")
    return [job for job in jobs if plan_indexes.index_key(job["rel_path"])]


def _overview(app: web.Application) -> dict[str, Any]:
    files = _files(app)
    missing, waiting = _missing(files), _waiting(app)
    failed = {}
    for job in app[DB].rows("SELECT sha256, rel_path, status, error FROM jobs ORDER BY id"):
        failed[job["sha256"]] = job
    return {
        "indexes": plan_indexes.describe(_root(app), files),
        "no_year": sorted(
            file["rel_path"] for file in files
            if "/".join(file["rel_path"].split("/")[:2]) in plan_indexes.GROUPS and not plan_indexes.index_key(file["rel_path"])
        ),
        "chunking": {
            "missing": len(missing), "waiting": len(waiting),
            "now": next((job["rel_path"] for job in waiting if job["status"] == "running"), None),
            "failed": [
                {"rel_path": job["rel_path"], "error": job["error"]} for file in missing
                if (job := failed.get(file["sha256"])) and job["status"] == "failed"
            ],
        },
        "long_pdf_pages": plan_indexes.LONG_PDF_PAGES,
    }


async def get_indexes(request: web.Request) -> web.Response:
    return web.json_response(await asyncio.to_thread(_overview, request.app))


async def _build(app: web.Application, who: str) -> dict[str, int]:
    async with app[BUILD_LOCK]:
        files = await asyncio.to_thread(_files, app)
        result = await asyncio.to_thread(
            plan_indexes.build, _root(app), app[ROOTS][1], files, built_at=now_iso(), built_by=who
        )
    app[DB].audit(who, "plan_indexes.build", **result)
    return result


async def post_indexes(request: web.Request) -> web.Response:
    if request.app[BUILD_LOCK].locked():
        raise web.HTTPConflict(text="The indexes are already being built.")
    return web.json_response(await _build(request.app, username(request)))


async def post_chunk(request: web.Request) -> web.Response:
    """Queue every plan document that has no Docling chunks yet."""
    app = request.app
    missing = _missing(await asyncio.to_thread(_files, app))
    queued = [file for file in missing if queue_run(app, file["sha256"], file["rel_path"], username(request))]
    return web.json_response({"queued": len(queued)}, status=202)


async def _rebuild_when_done(app: web.Application, job: dict[str, Any]) -> None:
    if plan_indexes.index_key(job["rel_path"]) and not _waiting(app):
        await _build(app, job["created_by"])


async def get_search(request: web.Request) -> web.Response:
    keys = list(dict.fromkeys(request.query.get("in", "").split(",")))[:30]
    labels = {file["sha256"]: file["label"] for file in await asyncio.to_thread(_files, request.app)}
    query = request.query.get("q", "")
    return web.json_response({
        key: await asyncio.to_thread(plan_indexes.search, _root(request.app), key, query, labels) for key in keys
    })


async def get_pdf(request: web.Request) -> web.StreamResponse:
    """A plan document's PDF. It can't be masked, so one that isn't public is for admins only."""
    digest = request.query.get("sha256", "")
    file = next((f for f in _files(request.app) if f["sha256"] == digest and plan_indexes.index_key(f["rel_path"])), None)
    path = request.app[ROOTS][0] / "raw" / file["rel_path"] if file else None
    if path is None or not path.is_file():
        raise web.HTTPNotFound(text="No such plan document.")
    if file["label"] != "public":
        if "pii.reveal" not in PERMISSIONS[request["user"]["role"]]:
            raise web.HTTPForbidden(text="The PDF can't be masked. Only an admin can open it.")
        request.app[DB].audit(username(request), "pii.reveal_pdf", file["rel_path"])
    return web.FileResponse(path, headers={"Content-Type": "application/pdf"})


def add_plan_search(app: web.Application) -> None:
    app[BUILD_LOCK] = asyncio.Lock()
    app[AFTER_JOB].append(_rebuild_when_done)
    app.router.add_get("/api/plan-indexes", get_indexes)
    app.router.add_post("/api/plan-indexes", post_indexes)
    app.router.add_post("/api/plan-indexes/chunk", post_chunk)
    app.router.add_get("/api/plan-indexes/search", get_search)
    app.router.add_get("/api/plan-indexes/pdf", get_pdf)
