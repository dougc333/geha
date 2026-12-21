"""API for the crawl_dir stats & raw-corpus analysis React app.

Preserves existing /api/runs and /api/stats routes and adds:
  - GET  /api/raw-analysis              (load cached 5-tier analysis + decisions + schedule)
  - POST /api/raw-analysis/scan         (recompute 5-tier dedup, shingling, Pareto & schedule)
  - POST /api/raw-analysis/schedule     (recompute 6-queue LPT ingestion schedule)
  - PATCH /api/raw-analysis/review      (persist directory/file review markings & download tags)
  - GET  /api/raw-analysis/json/{name}  (raw JSON inspector for analysis & download manifests)
"""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from aiohttp import web

from .openapi_spec import DOCS_HTML, build_spec
from .pipeline.artifact_io import atomic_json
from .pipeline.chunk_noise import compute_run_stats, list_runs, load_run_stats, resolve_run
from .pipeline.promotion import promote_run, promotion_blockers
from .pipeline.raw_analysis import (
    build_ingestion_schedule,
    load_cached_raw_analysis,
    load_review_decisions,
    run_raw_corpus_analysis,
    save_review_decisions,
)

CRAWL_DIR = Path(__file__).resolve().parents[1]
CRAWL_ROOT = web.AppKey("crawl_root", Path)
RUNS_ROOT = web.AppKey("runs_root", Path)
STATS_ROOT = web.AppKey("stats_root", Path)
REPORTS_ROOT = web.AppKey("reports_root", Path)
REVIEWED_ROOT = web.AppKey("reviewed_root", Path)
UI_DIST = CRAWL_DIR / "stats_app" / "dist"


async def get_runs(request: web.Request) -> web.Response:
    runs_root, stats_root = request.app[RUNS_ROOT], request.app[STATS_ROOT]
    runs = list_runs(runs_root)
    for run in runs:
        run["has_stats"] = (stats_root / run["id"] / "chunk-noise.json").is_file()
    return web.json_response(runs)


def _run_id(request: web.Request) -> str:
    run_id = request.query.get("run", "")
    if not run_id:
        raise web.HTTPBadRequest(text="Missing ?run=family/document/run")
    return run_id


async def get_stats(request: web.Request) -> web.Response:
    try:
        stats = load_run_stats(request.app[RUNS_ROOT], request.app[STATS_ROOT], _run_id(request))
    except ValueError as error:
        raise web.HTTPNotFound(text=str(error)) from error
    if stats is None:
        return web.Response(status=204)
    return web.json_response(stats)


async def post_stats(request: web.Request) -> web.Response:
    run_id = _run_id(request)
    try:
        stats = await asyncio.to_thread(
            compute_run_stats, request.app[RUNS_ROOT], request.app[STATS_ROOT], run_id
        )
    except ValueError as error:
        raise web.HTTPNotFound(text=str(error)) from error
    return web.json_response(stats)


# --------------------------------------------------------------------------- raw-analysis API


async def get_raw_analysis(request: web.Request) -> web.Response:
    cached = load_cached_raw_analysis(request.app[REPORTS_ROOT])
    if cached is None:
        return web.Response(status=204)
    return web.json_response(cached)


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
    return web.json_response(result)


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
    return web.json_response(schedule)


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

    return web.json_response({"decisions": decisions, "schedule": schedule})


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
    return web.json_response(json.loads(target.read_text(encoding="utf-8")))


def _promoted_destination(reviewed_root: Path, run_dir: Path) -> Path | None:
    manifest_path = run_dir / "run-manifest.json"
    if not manifest_path.is_file():
        return None
    m = json.loads(manifest_path.read_text(encoding="utf-8"))
    try:
        return reviewed_root / m["family"] / m["document_id"] / m["document_version"]
    except KeyError:
        return None


async def get_promotion(request: web.Request) -> web.Response:
    runs_root, reviewed_root = request.app[RUNS_ROOT], request.app[REVIEWED_ROOT]
    rows = []
    for run in list_runs(runs_root):
        run_dir = runs_root / run["id"]
        dest = _promoted_destination(reviewed_root, run_dir)
        blockers = promotion_blockers(run_dir)
        rows.append({
            **run,
            "blockers": blockers,
            "promoted": bool(dest and dest.exists()),
            "destination": dest.relative_to(reviewed_root).as_posix() if dest else None,
        })
    return web.json_response(rows)


async def post_promotion(request: web.Request) -> web.Response:
    body = await request.json()
    try:
        run_dir = resolve_run(request.app[RUNS_ROOT], str(body.get("run", "")))
    except ValueError as error:
        raise web.HTTPNotFound(text=str(error)) from error
    try:
        dest = await asyncio.to_thread(promote_run, run_dir, request.app[REVIEWED_ROOT])
    except FileExistsError as error:
        raise web.HTTPConflict(text=f"Already promoted: {error}") from error
    except (ValueError, OSError, json.JSONDecodeError) as error:
        raise web.HTTPUnprocessableEntity(text=str(error)) from error
    return web.json_response({"destination": str(dest.relative_to(request.app[REVIEWED_ROOT]))})


async def openapi_json(_request: web.Request) -> web.Response:
    return web.json_response(build_spec())


async def swagger_docs(_request: web.Request) -> web.Response:
    return web.Response(text=DOCS_HTML, content_type="text/html")


async def index(_request: web.Request) -> web.StreamResponse:
    return web.FileResponse(UI_DIST / "index.html")


def create_app(
    runs_root: Path,
    stats_root: Path,
    *,
    crawl_root: Path | None = None,
    reports_root: Path | None = None,
) -> web.Application:
    resolved_crawl = (crawl_root or runs_root.parent).resolve()
    resolved_reports = (reports_root or (resolved_crawl / "reports" / "raw-analysis")).resolve()
    app = web.Application()
    app[CRAWL_ROOT] = resolved_crawl
    app[RUNS_ROOT] = runs_root.resolve()
    app[STATS_ROOT] = stats_root.resolve()
    app[REPORTS_ROOT] = resolved_reports
    app[REVIEWED_ROOT] = (resolved_crawl / "reviewed").resolve()

    app.router.add_get("/openapi.json", openapi_json)
    app.router.add_get("/docs", swagger_docs)

    app.router.add_get("/api/runs", get_runs)
    app.router.add_get("/api/stats", get_stats)
    app.router.add_post("/api/stats", post_stats)

    app.router.add_get("/api/promotion", get_promotion)
    app.router.add_post("/api/promotion", post_promotion)

    app.router.add_get("/api/raw-analysis", get_raw_analysis)
    app.router.add_post("/api/raw-analysis/scan", post_raw_analysis_scan)
    app.router.add_post("/api/raw-analysis/schedule", post_raw_schedule)
    app.router.add_patch("/api/raw-analysis/review", patch_raw_review)
    app.router.add_get("/api/raw-analysis/json/{name}", get_raw_json_artifact)

    if UI_DIST.exists():
        app.router.add_get("/", index)
        app.router.add_static("/assets", UI_DIST / "assets")
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--crawl-root", type=Path, default=CRAWL_DIR)
    parser.add_argument("--runs-root", type=Path, default=CRAWL_DIR / "runs")
    parser.add_argument("--stats-root", type=Path, default=CRAWL_DIR / "stats")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8520)
    args = parser.parse_args()
    web.run_app(
        create_app(args.runs_root, args.stats_root, crawl_root=args.crawl_root),
        host=args.host,
        port=args.port,
    )


if __name__ == "__main__":
    main()
