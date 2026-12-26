"""The Chunk Review tab: a run's chunks beside the pages they came from, with a verdict per chunk.

The verdicts are notes for improving the chunking. They don't approve a run; the Pipeline tab does.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from aiohttp import web

from ..pipeline.docling_chunks import CHUNKER
from ..pipeline.masking import read_chunks
from ..pipeline.plan_indexes import is_contents
from .api import DB, ROOTS, read_body, username
from .auth import PERMISSIONS, visible_labels
from .database import now_iso
from .hidden import hidden_documents
from .pii import mask, mask_json
from .workflow import open_run, page_number, page_sizes, render_page, sees_original

VERDICTS = ("good", "problem", None)


def _list(app: web.Application, role: str) -> list[dict[str, Any]]:
    db, runs_root = app[DB], app[ROOTS][1]
    hidden, visible = hidden_documents(db, app[ROOTS][0]), visible_labels(role)
    newest: dict[str, dict[str, Any]] = {}
    for row in db.rows(
        "SELECT r.id, d.sha256, d.title, d.family, d.label FROM runs r JOIN documents d USING (sha256) ORDER BY r.created_at, r.id"
    ):
        path = runs_root / row["id"] / "candidate" / "chunks.jsonl"
        if row["sha256"] not in hidden and (row["label"] or "unlabeled") in visible and path.is_file():
            newest[row["sha256"]] = row
    counts = {
        row["run_id"]: row
        for row in db.rows("SELECT run_id, count(*) AS done, sum(verdict = 'problem') AS problems FROM chunk_reviews GROUP BY run_id")
    }
    result = []
    for row in newest.values():
        with (runs_root / row["id"] / "candidate" / "chunks.jsonl").open("rb") as lines:
            chunks = sum(1 for line in lines if line.strip())
        count = counts.get(row["id"], {"done": 0, "problems": 0})
        result.append({**row, "chunks": chunks, "reviewed": count["done"], "problems": count["problems"]})
    return sorted(result, key=lambda row: (row["family"], row["title"]))


async def get_list(request: web.Request) -> web.Response:
    return web.json_response(await asyncio.to_thread(_list, request.app, request["user"]["role"]))


def _chunks(run_dir: Path) -> list[dict[str, Any]]:
    path = run_dir / "candidate" / "chunks.jsonl"
    if not path.is_file():
        raise web.HTTPNotFound(text="This run has no chunks.")
    return read_chunks(path)


def _made(run_dir: Path) -> dict[str, Any]:
    """When a run was made, where its chunks are, and whether today's chunking code made them."""
    path = run_dir / "run-manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    return {"created_at": manifest.get("created_at"), "current": manifest.get("chunker") == CHUNKER,
            "file": f"runs/{'/'.join(run_dir.parts[-3:])}/candidate/chunks.jsonl"}


async def get_run(request: web.Request) -> web.Response:
    run_dir, row = open_run(request, request.query.get("id"))
    chunks = await asyncio.to_thread(_chunks, run_dir)
    if row["label"] != "public":
        chunks = [mask_json(chunk) for chunk in chunks]
    reviews = {
        review["chunk_id"]: review
        for review in request.app[DB].rows("SELECT * FROM chunk_reviews WHERE run_id = ?", (row["id"],))
    }
    shown = []
    for chunk in chunks:
        review = reviews.get(chunk["chunk_id"], {})
        shown.append({
            "id": chunk["chunk_id"], "pages": chunk.get("pages") or [], "section": chunk.get("section", ""), "text": chunk["text"],
            "words": len(chunk["text"].split()), "contents": is_contents(chunk["text"]),
            "verdict": review.get("verdict"), "note": review.get("note", ""), "reviewer": review.get("reviewer"),
        })
    return web.json_response({
        "id": row["id"], "title": row["title"], "label": row["label"], "chunks": shown, "made": _made(run_dir),
        "page_sizes": await asyncio.to_thread(page_sizes, run_dir / "input" / "source.pdf"),
        "sees_original": sees_original(request, row), "can_review": "review.write" in PERMISSIONS[request["user"]["role"]],
    })


async def get_image(request: web.Request) -> web.Response:
    """A page as printed. It can't be masked, so only a public one is shown to everyone."""
    run_dir, row = open_run(request, request.query.get("id"))
    if not sees_original(request, row):
        raise web.HTTPForbidden(text="The page image can't be masked. Only an admin can open it.")
    try:
        image = await asyncio.to_thread(render_page, run_dir / "input" / "source.pdf", page_number(request))
    except (ValueError, IndexError) as error:
        raise web.HTTPNotFound(text="No such page.") from error
    if row["label"] != "public":
        request.app[DB].audit(username(request), "pii.reveal_page", f"{row['id']} page {page_number(request)}")
    return web.Response(body=image, content_type="image/png")


async def post_review(request: web.Request) -> web.Response:
    """Set or clear the verdict on some chunks. ``note`` says what is wrong and is masked like any text."""
    body = await read_body(request)
    run_dir, row = open_run(request, body.get("id"))
    verdict, note, ids = body.get("verdict"), mask(str(body.get("note") or "").strip()[:1000])[0], body.get("chunk_ids")
    if verdict not in VERDICTS:
        raise web.HTTPUnprocessableEntity(text="The verdict must be good, problem or null.")
    known = {chunk["chunk_id"] for chunk in await asyncio.to_thread(_chunks, run_dir)}
    if not isinstance(ids, list) or not ids or not all(isinstance(item, str) and item in known for item in ids):
        raise web.HTTPUnprocessableEntity(text="No such chunk in this run.")
    who = username(request)
    with request.app[DB].connect() as conn:
        for chunk_id in dict.fromkeys(ids):
            if verdict is None:
                conn.execute("DELETE FROM chunk_reviews WHERE run_id = ? AND chunk_id = ?", (row["id"], chunk_id))
            else:
                conn.execute(
                    "INSERT OR REPLACE INTO chunk_reviews (run_id, chunk_id, verdict, note, reviewer, at) VALUES (?, ?, ?, ?, ?, ?)",
                    (row["id"], chunk_id, verdict, note, who, now_iso()),
                )
    return web.json_response({"reviewer": who, "note": note})


def add_chunk_review(app: web.Application) -> None:
    app.router.add_get("/api/chunk-review", get_list)
    app.router.add_post("/api/chunk-review", post_review)
    app.router.add_get("/api/chunk-review/run", get_run)
    app.router.add_get("/api/chunk-review/image", get_image)
