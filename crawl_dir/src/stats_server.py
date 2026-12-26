"""API for the crawl_dir raw-corpus analysis React app.

  - GET  /api/raw-analysis              (load cached 5-tier analysis + decisions + schedule)
  - POST /api/raw-analysis/scan         (recompute 5-tier dedup, shingling, Pareto & schedule)
  - POST /api/raw-analysis/schedule     (recompute 6-queue LPT ingestion schedule)
  - PATCH /api/raw-analysis/review      (persist directory/file review markings & download tags)
  - GET  /api/raw-analysis/json/{name}  (raw JSON inspector for analysis & download manifests)

Every /api route needs a signed-in account with the right role, and text from any document
that isn't labeled public is masked before it is sent. Both live in ``appdb/api.py``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from aiohttp import web

from .appdb.api import DB, add_access_control, mask_corpus, run_sync, username
from .appdb.database import Database, write_audit
from .appdb.chunk_review import add_chunk_review
from .appdb.guide_view import add_guides
from .appdb.harness_view import add_harness
from .appdb.plan_search import add_plan_search
from .appdb.hidden import hidden_patterns, is_hidden
from .appdb.workflow import Extractor, add_pipeline, extract_with_command
from .pipeline.artifact_io import atomic_json
from .pipeline.raw_analysis import (
    build_ingestion_schedule,
    load_cached_raw_analysis,
    load_review_decisions,
    run_raw_corpus_analysis,
    save_review_decisions,
    without_hidden,
)

CRAWL_DIR = Path(__file__).resolve().parents[1]
CRAWL_ROOT = web.AppKey("crawl_root", Path)
RUNS_ROOT = web.AppKey("runs_root", Path)
REPORTS_ROOT = web.AppKey("reports_root", Path)
REVIEWED_ROOT = web.AppKey("reviewed_root", Path)
UI_DIST = CRAWL_DIR / "stats_app" / "dist"


# --------------------------------------------------------------------------- raw-analysis API


def _shown(app: web.Application, bundle: dict[str, Any]) -> dict[str, Any]:
    """The analysis without hidden files, masked. The saved reports still cover every file."""
    patterns = hidden_patterns(app[CRAWL_ROOT])
    if patterns:
        bundle = without_hidden(bundle, lambda path: is_hidden(path, patterns))
    return mask_corpus(app[DB], bundle)


async def get_raw_analysis(request: web.Request) -> web.Response:
    cached = load_cached_raw_analysis(request.app[REPORTS_ROOT])
    if cached is None:
        return web.Response(status=204)
    return web.json_response(await asyncio.to_thread(_shown, request.app, cached))


async def post_raw_analysis_scan(request: web.Request) -> web.Response:
    body: dict[str, Any] = {}
    if request.can_read_body:
        try:
            body = await request.json()
        except Exception:
            body = {}
    shingle_k = max(2, min(10, int(body.get("shingle_k", 5))))
    min_jaccard = max(0.05, min(1.0, float(body.get("min_jaccard", 0.25))))
    min_containment = max(0.10, min(1.0, float(body.get("min_containment", 0.60))))

    result = await asyncio.to_thread(
        run_raw_corpus_analysis,
        request.app[CRAWL_ROOT],
        request.app[REPORTS_ROOT],
        shingle_k=shingle_k,
        min_jaccard=min_jaccard,
        min_containment=min_containment,
    )
    request.app[DB].audit(username(request), "corpus.scan", shingle_k=shingle_k)
    return web.json_response(await asyncio.to_thread(_shown, request.app, result))


async def post_raw_schedule(request: web.Request) -> web.Response:
    reports_root = request.app[REPORTS_ROOT]
    cached = load_cached_raw_analysis(reports_root)
    if cached is None:
        raise web.HTTPNotFound(text="Run raw analysis scan first.")
    body = await request.json()
    schedule = build_ingestion_schedule(
        cached["analysis"]["files"],
        cached["decisions"],
        workers=int(body.get("workers", 4)),
        shard_size=int(body.get("shard_size", 20)),
        shard_threshold=int(body.get("shard_threshold", 41)),
        sec_native_page=float(body.get("sec_native_page", 0.35)),
        sec_ocr_page=float(body.get("sec_ocr_page", 4.5)),
    )
    atomic_json(reports_root / "ingestion_schedule.json", schedule)
    shown = await asyncio.to_thread(_shown, request.app, {**cached, "schedule": schedule})
    return web.json_response(shown["schedule"])


async def patch_raw_review(request: web.Request) -> web.Response:
    reports_root = request.app[REPORTS_ROOT]
    body = await request.json()
    items = body.get("updates")
    if not isinstance(items, list):
        items = [body]

    decisions = load_review_decisions(reports_root)
    now = datetime.now(timezone.utc).isoformat()
    for item in items:
        rel = str(item.get("rel_path", "")).strip()
        if not rel:
            continue
        prev = dict(decisions.get(rel, {}))
        for field in ("status", "canonical_of", "download_source", "note"):
            if field in item and item[field] is not None:
                prev[field] = str(item[field])
        prev["updated_at"] = now
        decisions[rel] = prev

    save_review_decisions(reports_root, decisions)
    # review_decisions.json keeps only the latest marking. The audit log keeps who set each one.
    with request.app[DB].connect() as conn:
        for item in items:
            if rel := str(item.get("rel_path", "")).strip():
                write_audit(conn, username(request), "review.mark", rel, status=decisions[rel].get("status"))

    # Refresh ingestion schedule with updated review markings if analysis exists
    schedule = None
    cached = load_cached_raw_analysis(reports_root)
    if cached is not None:
        params = cached["schedule"].get("params", {})
        schedule = build_ingestion_schedule(
            cached["analysis"]["files"],
            decisions,
            workers=int(params.get("workers", 4)),
            shard_size=int(params.get("shard_size", 20)),
            shard_threshold=int(params.get("shard_threshold", 41)),
            sec_native_page=float(params.get("sec_native_page", 0.35)),
            sec_ocr_page=float(params.get("sec_ocr_page", 4.5)),
        )
        atomic_json(reports_root / "ingestion_schedule.json", schedule)

    if cached is None:
        return web.json_response(mask_corpus(request.app[DB], {"decisions": decisions, "schedule": None}))
    shown = await asyncio.to_thread(_shown, request.app, {**cached, "decisions": decisions, "schedule": schedule})
    return web.json_response({"decisions": shown["decisions"], "schedule": shown["schedule"]})


async def get_raw_json_artifact(request: web.Request) -> web.Response:
    name = request.match_info["name"]
    crawl_root = request.app[CRAWL_ROOT]
    reports_root = request.app[REPORTS_ROOT]
    allowed: dict[str, Path] = {
        "corpus_analysis": reports_root / "corpus_analysis.json",
        "duplicate_clusters": reports_root / "duplicate_clusters.json",
        "shingle_pairs": reports_root / "shingle_pairs.json",
        "download_audit": reports_root / "download_audit.json",
        "review_decisions": reports_root / "review_decisions.json",
        "ingestion_schedule": reports_root / "ingestion_schedule.json",
        "documents_manifest": crawl_root / "src" / "documents.json",
        "download_run": crawl_root / "download_run.json",
        "download_catalog_run": crawl_root / "download_catalog_run.json",
    }
    target = allowed.get(name)
    if target is None:
        raise web.HTTPBadRequest(text=f"Unknown JSON artifact: {name}")
    if not target.is_file():
        return web.json_response({"_note": f"{target.name} has not been generated yet."})
    content = json.loads(target.read_text(encoding="utf-8"))
    cached = load_cached_raw_analysis(reports_root)
    if cached is not None and target.parent == reports_root:
        shown = await asyncio.to_thread(_shown, request.app, cached)
        parts = {
            "corpus_analysis": shown["analysis"],
            "duplicate_clusters": {**content, "clusters": shown["duplicate_clusters"]},
            "shingle_pairs": {**content, "pairs": shown["shingle_pairs"]},
            "download_audit": shown["download_audit"],
            "ingestion_schedule": shown["schedule"],
        }
        if name in parts:
            return web.json_response(parts[name])
        patterns = hidden_patterns(crawl_root)
        content = {
            key: {path: item for path, item in value.items() if not is_hidden(path, patterns)} if isinstance(value, dict) else value
            for key, value in content.items() if not is_hidden(key, patterns)
        }
    return web.json_response(mask_corpus(request.app[DB], content))


async def index(_request: web.Request) -> web.StreamResponse:
    return web.FileResponse(UI_DIST / "index.html")


async def favicon(_request: web.Request) -> web.StreamResponse:
    return web.FileResponse(UI_DIST / "favicon.svg")


async def _sync_in_background(app: web.Application) -> AsyncIterator[None]:
    """Load new files into the database without holding up the server's start."""
    task = asyncio.create_task(run_sync(app))
    task.add_done_callback(
        lambda done: done.cancelled() or not done.exception() or print(f"Database sync failed: {done.exception()!r}")
    )
    yield
    task.cancel()


def create_app(
    runs_root: Path,
    *,
    crawl_root: Path | None = None,
    reports_root: Path | None = None,
    db_path: Path | None = None,
    secure_cookie: bool = False,
    extractor: Extractor = extract_with_command,
) -> web.Application:
    resolved_crawl = (crawl_root or runs_root.parent).resolve()
    resolved_reports = (reports_root or (resolved_crawl / "reports" / "raw-analysis")).resolve()
    app = web.Application()
    app[CRAWL_ROOT] = resolved_crawl
    app[RUNS_ROOT] = runs_root.resolve()
    app[REPORTS_ROOT] = resolved_reports
    app[REVIEWED_ROOT] = (resolved_crawl / "reviewed").resolve()
    add_access_control(
        app,
        Database(db_path or resolved_crawl / "data" / "app.db"),
        (resolved_crawl, app[RUNS_ROOT], app[REVIEWED_ROOT]),
        secure_cookie=secure_cookie,
    )
    add_pipeline(app, extractor)
    add_harness(app)
    add_guides(app)
    add_plan_search(app)
    add_chunk_review(app)

    app.router.add_get("/api/raw-analysis", get_raw_analysis)
    app.router.add_post("/api/raw-analysis/scan", post_raw_analysis_scan)
    app.router.add_post("/api/raw-analysis/schedule", post_raw_schedule)
    app.router.add_patch("/api/raw-analysis/review", patch_raw_review)
    app.router.add_get("/api/raw-analysis/json/{name}", get_raw_json_artifact)

    if UI_DIST.exists():
        app.router.add_get("/", index)
        app.router.add_static("/assets", UI_DIST / "assets")
        app.router.add_get("/favicon.svg", favicon)
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--crawl-root", type=Path, default=CRAWL_DIR)
    parser.add_argument("--runs-root", type=Path, default=CRAWL_DIR / "runs")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8520)
    parser.add_argument("--db", type=Path, default=None, help="default: CRAWL_ROOT/data/app.db")
    parser.add_argument(
        "--behind-https", action="store_true", help="an HTTPS proxy is in front, so mark the session cookie Secure"
    )
    args = parser.parse_args()
    if args.host not in ("127.0.0.1", "localhost", "::1") and not args.behind_https:
        parser.error("Passwords would cross the network unencrypted. Put an HTTPS proxy in front and add --behind-https.")
    app = create_app(
        args.runs_root, crawl_root=args.crawl_root, db_path=args.db, secure_cookie=args.behind_https
    )
    app.cleanup_ctx.append(_sync_in_background)
    web.run_app(
        app,
        host=args.host,
        port=args.port,
    )


if __name__ == "__main__":
    main()
