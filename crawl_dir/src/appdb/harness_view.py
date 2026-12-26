"""The Harness / Spec tab: HTML that coverage_tables/ made from a PDF's own text, beside the PDF.

``coverage_tables/record_provenance.py`` rebuilds the HTML and writes the provenance records that
this module reads. No LLM made the HTML, except for image-only pages: those come from an earlier
pipeline run and are marked as LLM-made. Approvals are kept in ``coverage_tables/approvals/`` for
the HTML, ``box-approvals/`` for the boxes in the harness specs and ``docling-approvals/`` for the
boxes that ``docling_specs.py`` saved in ``specs/docling/``.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from aiohttp import web

from ..pipeline.artifact_io import atomic_json
from .api import DB, ROOTS, read_body, username
from .database import now_iso
from .workflow import NO_LOADING, page_number, render_page, sees_original

CHECK_LOCK = web.AppKey("harness_check_lock", asyncio.Lock)
CHECK_TIMEOUT = 10 * 60
DOCLING_JOB = web.AppKey("docling_job", dict)
PREFIX = "geha-coverage-policy-"
_ASSET = re.compile(r'src="assets/([\w.\-]+)"')


def _home(app: web.Application) -> Path:
    return app[ROOTS][0] / "coverage_tables"


def _load(path: Path) -> dict[str, Any] | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def _html_files(home: Path, document_id: str) -> dict[int, Path]:
    folder = home / "out-fullpage" / document_id.removeprefix(PREFIX)
    return {int(path.stem.split("-")[1]): path for path in sorted(folder.glob("page-[0-9][0-9][0-9].html"))}


def _documents(app: web.Application) -> list[dict[str, Any]]:
    home = _home(app)
    rows = {
        Path(row["rel_path"]).stem: row for row in app[DB].rows(
            "SELECT f.rel_path, d.sha256, d.label FROM raw_files f JOIN documents d USING (sha256) "
            "WHERE f.rel_path LIKE 'coverage-policies/%'"
        )
    }
    found = []
    for spec in [*sorted((home / "specs").glob("*.json")), *sorted((home / "specs" / "untuned").glob("*.json"))]:
        row, files = rows.get(spec.stem), _html_files(home, spec.stem)
        if row and files:
            record = _load(home / "provenance" / spec.name)
            for page in record["pages"] if record else []:
                if page["method"] == "llm":  # an image-only page: the pipeline's own HTML stands in for it
                    files[page["page"]] = app[ROOTS][0] / page["html"]["file"]
            found.append({"id": spec.stem, **row, "files": files, "record": record})
    return found


def _hashes(item: dict[str, Any]) -> dict[str, str]:
    return {str(number): hashlib.sha256(path.read_bytes()).hexdigest() for number, path in sorted(item["files"].items())}


def _spec(app: web.Application, item: dict[str, Any], number: int) -> dict[str, Any] | None:
    return _load(_home(app) / "specs" / "fullpage" / item["id"] / f"page-{number:03d}-fullpage.json")


def _box_hashes(app: web.Application, item: dict[str, Any]) -> dict[str, str]:
    """A hash of each page's bounding boxes. An image-only page has no spec, so it has no boxes."""
    found = {}
    for number in sorted(item["files"]):
        if boxes := (_spec(app, item, number) or {}).get("boxes"):
            found[str(number)] = hashlib.sha256(json.dumps(boxes, sort_keys=True).encode()).hexdigest()
    return found


def _docling(app: web.Application, item: dict[str, Any]) -> dict[str, Any] | None:
    """Docling's spec for this exact PDF."""
    spec = _load(_home(app) / "specs" / "docling" / f"{item['id']}.json")
    return spec if spec and spec["source"]["sha256"] == item["sha256"] else None


def _docling_hashes(app: web.Application, item: dict[str, Any]) -> dict[str, str]:
    return {
        str(page["page"]): hashlib.sha256(json.dumps([page["boxes"], page["tables"]], sort_keys=True).encode()).hexdigest()
        for page in (_docling(app, item) or {"pages": []})["pages"] if page["boxes"]
    }


# What can be approved: the folder for its approvals, and what each approval covers.
APPROVALS = {
    "html": ("approvals", lambda app, item: _hashes(item)),
    "boxes": ("box-approvals", _box_hashes),
    "docling": ("docling-approvals", _docling_hashes),
}


def _approval(app: web.Application, item: dict[str, Any], what: str) -> dict[str, Any] | None:
    """The approval, with ``current`` false when the PDF or any page changed after it."""
    folder, hashes = APPROVALS[what]
    approval = _load(_home(app) / folder / f"{item['id']}.json")
    if approval:
        approval["current"] = approval["source_sha256"] == item["sha256"] and approval["pages"] == hashes(app, item)
    return approval


def _cannot_approve(item: dict[str, Any]) -> str:
    record = item["record"]
    if record is None:
        return "Run “Rebuild and check” first, so the approval has a provenance record."
    recorded = {str(page["page"]): page["html"]["sha256"] for page in record["pages"] if page["html"]}
    if record["source"]["sha256"] != item["sha256"] or recorded != _hashes(item):
        return "The pages changed after they were recorded. Run “Rebuild and check” again."
    missing = [str(page["page"]) for page in record["pages"] if page["needs_ocr"] and page["method"] != "llm"]
    return f"No HTML exists for image-only page {', '.join(missing)}." if missing else ""


def _open(request: web.Request, document_id: Any) -> dict[str, Any]:
    item = next((item for item in _documents(request.app) if item["id"] == document_id), None)
    if item is None:
        raise web.HTTPNotFound(text="There is no harness HTML for this document.")
    if not sees_original(request, item):
        raise web.HTTPForbidden(text="This document isn't public, so only an admin can open its harness pages.")
    return item


def _open_page(request: web.Request) -> tuple[dict[str, Any], int]:
    item, number = _open(request, request.query.get("id")), page_number(request)
    if number not in item["files"]:
        raise web.HTTPNotFound(text="No such page.")
    return item, number


async def get_harness(request: web.Request) -> web.Response:
    def load() -> list[dict[str, Any]]:
        documents = []
        for item in _documents(request.app):
            pages = item["record"]["pages"] if item["record"] else None
            approvals = {what: _approval(request.app, item, what) for what in APPROVALS}
            documents.append({
                "id": item["id"], "label": item["label"], "pages": len(item["files"]),
                "approved": [what for what, approval in approvals.items() if approval and approval["current"]],
                "problems": sum(page["reproduced"] is False or page["check"] == "failed" for page in pages) if pages else None,
            })
        return documents
    return web.json_response(await asyncio.to_thread(load))


async def get_document(request: web.Request) -> web.Response:
    item = _open(request, request.query.get("id"))
    if item["record"]:
        item["record"]["source"]["matches_raw"] = item["record"]["source"]["sha256"] == item["sha256"]
    docling = await asyncio.to_thread(_docling, request.app, item)
    return web.json_response({
        "id": item["id"], "provenance": item["record"], "cannot_approve": await asyncio.to_thread(_cannot_approve, item),
        "approvals": {what: await asyncio.to_thread(_approval, request.app, item, what) for what in APPROVALS},
        "box_pages": {
            "boxes": len(await asyncio.to_thread(_box_hashes, request.app, item)),
            "docling": len(await asyncio.to_thread(_docling_hashes, request.app, item)),
        },
        "docling": {**docling["made_by"], "made_at": docling["made_at"]} if docling else None,
    })


async def post_approve(request: web.Request) -> web.Response:
    """Approve a document's HTML or its bounding boxes, or take the approval back."""
    body = await read_body(request)
    item, approve, what = _open(request, body.get("id")), body.get("approved"), body.get("what", "html")
    if not isinstance(approve, bool) or what not in APPROVALS:
        raise web.HTTPUnprocessableEntity(text="approved must be true or false, and what must be html, boxes or docling.")
    if approve and what == "html" and (reason := await asyncio.to_thread(_cannot_approve, item)):
        raise web.HTTPConflict(text=reason)
    folder, hashes = APPROVALS[what]
    covered = await asyncio.to_thread(hashes, request.app, item)
    if approve and not covered:
        raise web.HTTPConflict(text="There are no bounding boxes to approve.")
    path, who = _home(request.app) / folder / f"{item['id']}.json", username(request)
    if approve:
        atomic_json(path, {
            "document_id": item["id"], "approved_by": who, "approved_at": now_iso(),
            "source_sha256": item["sha256"], "pages": covered,
        })
    else:
        path.unlink(missing_ok=True)
    request.app[DB].audit(who, "harness.approve" if approve else "harness.unapprove", item["id"], what=what)
    return web.json_response({})


async def get_page(request: web.Request) -> web.Response:
    item, number = _open_page(request)

    def load() -> dict[str, Any]:
        path = item["files"][number]
        content = path.read_bytes()

        def inline(match: re.Match[str]) -> str:
            asset = path.parent / "assets" / match.group(1)
            if not asset.is_file():
                return 'src=""'
            return f'src="data:image/png;base64,{base64.b64encode(asset.read_bytes()).decode()}"'

        return {
            "html": NO_LOADING + _ASSET.sub(inline, content.decode("utf-8", errors="replace")),
            "sha256": hashlib.sha256(content).hexdigest(),
            "spec": _spec(request.app, item, number),
            "docling": next((page for page in (_docling(request.app, item) or {"pages": []})["pages"] if page["page"] == number), None),
        }
    if item["label"] != "public":
        request.app[DB].audit(username(request), "pii.reveal_page", f"harness {item['id']} page {number}")
    return web.json_response(await asyncio.to_thread(load))


async def get_image(request: web.Request) -> web.Response:
    item, number = _open_page(request)
    path = request.app[ROOTS][0] / "raw" / item["rel_path"]
    try:
        image = await asyncio.to_thread(render_page, path, number)
    except (RuntimeError, ValueError, IndexError) as error:
        raise web.HTTPNotFound(text="The source PDF has no such page.") from error
    return web.Response(body=image, content_type="image/png")


async def post_check(request: web.Request) -> web.Response:
    """Rebuild every page with the harness and rewrite the provenance records."""
    home, lock = _home(request.app), request.app[CHECK_LOCK]
    if lock.locked():
        raise web.HTTPConflict(text="The check is already running.")
    async with lock:
        process = await asyncio.create_subprocess_exec(
            sys.executable, "record_provenance.py", cwd=home,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(), CHECK_TIMEOUT)
        except asyncio.TimeoutError as error:
            raise web.HTTPInternalServerError(text="Stopped: the check took more than 10 minutes.") from error
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
    if process.returncode:
        lines = stderr.decode(errors="replace").strip().splitlines()
        raise web.HTTPInternalServerError(text=f"The check failed: {lines[-1] if lines else process.returncode}")
    summary = stdout.decode(errors="replace").strip().splitlines()[-1]
    request.app[DB].audit(username(request), "harness.check", summary=summary)
    return web.json_response({"summary": summary})


async def _run_docling(job: dict[str, Any], home: Path, app: web.Application, who: str) -> None:
    process = await asyncio.create_subprocess_exec(
        sys.executable, "docling_specs.py", cwd=home, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    errors = asyncio.create_task(process.stderr.read())  # read as it runs, so a full pipe can't block it
    try:
        async for line in process.stdout:
            text = line.decode(errors="replace").strip()
            if text.startswith("PROGRESS "):
                job["progress"] = text.removeprefix("PROGRESS ")
            elif text:
                job["summary"] = text
        code, detail = await process.wait(), (await errors).decode(errors="replace").strip().splitlines()
        if code:
            job["error"] = f"Docling stopped: {detail[-1] if detail else f'code {code}'}"
        app[DB].audit(who, "harness.docling", summary=job["error"] or job["summary"])
    except Exception as error:
        job["error"] = f"Docling stopped: {error}"
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
        job["running"] = False


async def post_docling(request: web.Request) -> web.Response:
    """Start Docling over all the policies. It takes minutes, so the page asks for its progress."""
    job = request.app[DOCLING_JOB]
    if job["running"]:
        raise web.HTTPConflict(text="Docling is already running.")
    job.update(running=True, progress="", summary="", error="")
    job["task"] = asyncio.create_task(_run_docling(job, _home(request.app), request.app, username(request)))
    return web.json_response({}, status=202)


async def get_docling(request: web.Request) -> web.Response:
    return web.json_response({key: value for key, value in request.app[DOCLING_JOB].items() if key != "task"})


async def _stop_docling(app: web.Application) -> AsyncIterator[None]:
    yield
    if task := app[DOCLING_JOB].get("task"):
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def add_harness(app: web.Application) -> None:
    app[DOCLING_JOB] = {"running": False, "progress": "", "summary": "", "error": ""}
    app.cleanup_ctx.append(_stop_docling)
    app.router.add_get("/api/harness/docling", get_docling)
    app.router.add_post("/api/harness/docling", post_docling)
    app[CHECK_LOCK] = asyncio.Lock()
    app.router.add_get("/api/harness", get_harness)
    app.router.add_get("/api/harness/document", get_document)
    app.router.add_get("/api/harness/page", get_page)
    app.router.add_get("/api/harness/image", get_image)
    app.router.add_post("/api/harness/check", post_check)
    app.router.add_post("/api/harness/approve", post_approve)
