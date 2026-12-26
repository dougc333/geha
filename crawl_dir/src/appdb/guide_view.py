"""The Guide Footnotes tab: each benefits guide's tables with their footnotes, beside the PDF page.

``guide_tables/guide_harness.py`` makes the specs this module reads, without an LLM. Approvals are
kept in ``guide_tables/approvals/`` and stop counting when the PDF or the spec changes.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from aiohttp import web

from ..pipeline.artifact_io import atomic_json
from .api import DB, ROOTS, read_body, username
from .database import now_iso
from .workflow import page_number, render_page, sees_original

BUILD_LOCK = web.AppKey("guide_build_lock", asyncio.Lock)
BUILD_TIMEOUT = 5 * 60


def _home(app: web.Application) -> Path:
    return app[ROOTS][0] / "guide_tables"


def _load(path: Path) -> dict[str, Any] | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def _documents(app: web.Application) -> list[dict[str, Any]]:
    rows = app[DB].rows(
        "SELECT f.rel_path, d.sha256, d.label FROM raw_files f JOIN documents d USING (sha256) WHERE f.rel_path LIKE '%-guide.pdf'"
    )
    found = []
    for row in rows:
        spec = _load(_home(app) / "specs" / f"{Path(row['rel_path']).stem}.json")
        if spec and spec["source"]["file"] == f"raw/{row['rel_path']}":
            found.append({"id": spec["document_id"], **row, "spec": spec})
    return sorted(found, key=lambda item: item["id"], reverse=True)


def _hash(item: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(item["spec"]["pages"], sort_keys=True).encode()).hexdigest()


def _stale(item: dict[str, Any]) -> bool:
    return item["spec"]["source"]["sha256"] != item["sha256"]


def _approval(app: web.Application, item: dict[str, Any]) -> dict[str, Any] | None:
    approval = _load(_home(app) / "approvals" / f"{item['id']}.json")
    if approval:
        approval["current"] = not _stale(item) and approval["source_sha256"] == item["sha256"] and approval["spec_sha256"] == _hash(item)
    return approval


def _problems(spec: dict[str, Any]) -> int:
    return sum(len(page["problems"]) + sum(not note["used"] for note in page["notes"]) for page in spec["pages"])


def _open(request: web.Request, document_id: Any) -> dict[str, Any]:
    item = next((item for item in _documents(request.app) if item["id"] == document_id), None)
    if item is None:
        raise web.HTTPNotFound(text="There is no footnote spec for this guide.")
    if not sees_original(request, item):
        raise web.HTTPForbidden(text="This document isn't public, so only an admin can open it.")
    return item


async def get_guides(request: web.Request) -> web.Response:
    def load() -> list[dict[str, Any]]:
        found = []
        for item in _documents(request.app):
            pages, approval = item["spec"]["pages"], _approval(request.app, item)
            tables = [table for page in pages for table in page["tables"]]
            found.append({
                "id": item["id"], "approved": bool(approval and approval["current"]), "problems": _problems(item["spec"]),
                "tables": len(tables), "with_footnotes": sum(bool(table["footnotes"]) for table in tables),
                "amounts_fixed": sum(len(page["amounts_fixed"]) for page in pages),
            })
        return found
    return web.json_response(await asyncio.to_thread(load))


async def get_guide(request: web.Request) -> web.Response:
    item = await asyncio.to_thread(_open, request, request.query.get("id"))
    if item["label"] != "public":
        request.app[DB].audit(username(request), "pii.reveal_page", f"guide {item['id']}")
    return web.json_response({
        "id": item["id"], "source": item["spec"]["source"], "made_by": item["spec"]["made_by"], "pages": item["spec"]["pages"],
        "spec_sha256": _hash(item), "stale": _stale(item), "approval": _approval(request.app, item),
    })


async def get_image(request: web.Request) -> web.Response:
    item = await asyncio.to_thread(_open, request, request.query.get("id"))
    try:
        image = await asyncio.to_thread(render_page, request.app[ROOTS][0] / "raw" / item["rel_path"], page_number(request))
    except (RuntimeError, ValueError, IndexError) as error:
        raise web.HTTPNotFound(text="The source PDF has no such page.") from error
    return web.Response(body=image, content_type="image/png")


async def post_approve(request: web.Request) -> web.Response:
    body = await read_body(request)
    item, approve = await asyncio.to_thread(_open, request, body.get("id")), body.get("approved")
    if not isinstance(approve, bool):
        raise web.HTTPUnprocessableEntity(text="approved must be true or false.")
    if approve and _stale(item):
        raise web.HTTPConflict(text="The PDF changed after this spec was made. Run “Rebuild” first.")
    path, who = _home(request.app) / "approvals" / f"{item['id']}.json", username(request)
    # The page says which spec the reviewer saw, so a rebuild in between can't be approved unseen.
    if approve and body.get("spec_sha256") != _hash(item):
        raise web.HTTPConflict(text="The spec changed while you were reading it. Refresh the page.")
    if approve:
        atomic_json(path, {
            "document_id": item["id"], "approved_by": who, "approved_at": now_iso(),
            "source_sha256": item["sha256"], "spec_sha256": _hash(item),
        })
    else:
        path.unlink(missing_ok=True)
    request.app[DB].audit(who, "guides.approve" if approve else "guides.unapprove", item["id"])
    return web.json_response({})


async def post_build(request: web.Request) -> web.Response:
    """Read every guide again and rewrite the specs that differ."""
    lock = request.app[BUILD_LOCK]
    if lock.locked():
        raise web.HTTPConflict(text="The rebuild is already running.")
    async with lock:
        process = await asyncio.create_subprocess_exec(
            sys.executable, "guide_harness.py", "build", cwd=_home(request.app),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(), BUILD_TIMEOUT)
        except asyncio.TimeoutError as error:
            raise web.HTTPInternalServerError(text="Stopped: the rebuild took more than 5 minutes.") from error
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
    if process.returncode:
        lines = stderr.decode(errors="replace").strip().splitlines()
        raise web.HTTPInternalServerError(text=f"The rebuild failed: {lines[-1] if lines else process.returncode}")
    states = [line.split()[0] for line in stdout.decode(errors="replace").splitlines() if line.startswith(("same ", "new ", "changed "))]
    summary = f"{len(states)} guides read: {states.count('same')} the same as before, {len(states) - states.count('same')} changed."
    request.app[DB].audit(username(request), "guides.build", summary=summary)
    return web.json_response({"summary": summary})


def add_guides(app: web.Application) -> None:
    app[BUILD_LOCK] = asyncio.Lock()
    app.router.add_get("/api/guides", get_guides)
    app.router.add_get("/api/guides/document", get_guide)
    app.router.add_get("/api/guides/image", get_image)
    app.router.add_post("/api/guides/build", post_build)
    app.router.add_post("/api/guides/approve", post_approve)
