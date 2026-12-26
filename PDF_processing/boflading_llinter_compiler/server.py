#!/usr/bin/env python3
"""Backend API + interactive LHS iframe viewer + run manager + static React UI server
for the 3-Layer Bill of Lading Linter & Compiler Inspector.

Run:
    /Users/dc/geha/.venv/bin/python server.py --port 8530
Open:
    http://127.0.0.1:8530/
"""

from __future__ import annotations

import argparse
import asyncio
import html
import json
import re
import threading
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import quote

from aiohttp import web

from bol_extractor import detect_ocr_engines, detect_vlm_provider
from export_results import DEFAULT_RUNS_DIR, export_run, rebuild_runs_index

HERE = Path(__file__).resolve().parent
RUNS_DIR = DEFAULT_RUNS_DIR
LEGACY_RESULTS_DIR = HERE / "results"
UI_DIST = HERE / "ui" / "dist"
SAFE_NAME = re.compile(r"^[A-Za-z0-9_.\-]+$")

_JOBS_LOCK = threading.Lock()
_JOBS: dict[str, dict[str, Any]] = {}


def _safe(segment: str) -> str:
    if not SAFE_NAME.match(segment) or ".." in segment:
        raise web.HTTPBadRequest(text="Invalid path segment")
    return segment


def _load_json(path: Path) -> Any:
    if not path.is_file():
        raise web.HTTPNotFound(text=f"Not found: {path.name}")
    return json.loads(path.read_text(encoding="utf-8"))


def _resolve_run_dir(run_param: str | None) -> tuple[str | None, Path]:
    """Resolve ?run=<run_id> to runs/<run_id>/, else latest run in runs/, else legacy results/."""
    if run_param:
        rid = _safe(run_param)
        cand = RUNS_DIR / rid
        if cand.is_dir() and (cand / "index.json").is_file():
            return rid, cand
        raise web.HTTPNotFound(text=f"Run not found: {rid}")
    runs_idx = rebuild_runs_index(RUNS_DIR)
    latest = runs_idx.get("latest_run_id")
    if latest and (RUNS_DIR / latest / "index.json").is_file():
        return latest, RUNS_DIR / latest
    if (LEGACY_RESULTS_DIR / "index.json").is_file():
        return None, LEGACY_RESULTS_DIR
    raise web.HTTPNotFound(text="No exported runs found. Click Rerun or run export_results.py.")


async def api_runs(_request: web.Request) -> web.Response:
    idx = rebuild_runs_index(RUNS_DIR)
    return web.json_response({
        **idx,
        "vlm_provider": detect_vlm_provider(),
        "ocr_engines": detect_ocr_engines(),
    })


def _friendly_pipeline_label(run_id: str, idx: dict[str, Any]) -> tuple[str, bool]:
    """Return (human_label, uses_regexes) for a saved run."""
    eng = str(idx.get("ocr_engine", "tesseract"))
    dpi = idx.get("ocr_dpi", 144)
    t2_on = bool(idx.get("tier2_vlm_enabled", False))
    t2_model = str(idx.get("tier2_model") or "")
    short_model = t2_model.split("/")[-1] if t2_model else "VLM"
    if "fullpage" in run_id or eng == "mlx-vlm":
        return f"{short_model} 1-Call Full-Page (native PNG)", False
    base = f"RapidOCR PP-OCRv6 @ {dpi} DPI" if eng == "rapidocr" else f"Tesseract @ {dpi} DPI"
    if t2_on:
        return f"{base} + {short_model} Tier-2", True
    return f"{base} (Tier-1 $0)", True


async def api_runs_compare(_request: web.Request) -> web.Response:
    """Return rich side-by-side comparison metrics for every saved run (for the Benchmark Runs tab)."""
    rows: list[dict[str, Any]] = []
    if RUNS_DIR.is_dir():
        for sub in sorted(RUNS_DIR.iterdir(), key=lambda p: p.name, reverse=True):
            idx_path = sub / "index.json"
            if not sub.is_dir() or not idx_path.is_file():
                continue
            try:
                idx = json.loads(idx_path.read_text(encoding="utf-8"))
            except Exception:
                continue
            ov = idx.get("overall", {})
            docs = idx.get("documents", [])
            label, uses_regexes = _friendly_pipeline_label(sub.name, idx)
            perfect_crit = sum(1 for d in docs if d.get("critical_matched") == d.get("critical_total") and d.get("critical_total", 0) > 0)
            perfect_all = sum(
                1
                for d in docs
                if d.get("critical_matched") == d.get("critical_total")
                and d.get("core_scalar_matched") == d.get("core_scalar_total")
                and d.get("container_fields_matched") == d.get("container_fields_total")
                and d.get("critical_total", 0) > 0
            )
            tot_cells = sum(int(d.get("cell_count", 0)) for d in docs)
            tot_flagged = sum(int(d.get("escalate_to_vlm_count", 0)) for d in docs)
            rows.append({
                "run_id": sub.name,
                "label": label,
                "uses_regexes": uses_regexes,
                "generated_at": idx.get("generated_at"),
                "ocr_engine": idx.get("ocr_engine", "tesseract"),
                "ocr_dpi": idx.get("ocr_dpi", 144),
                "tier2_vlm_enabled": bool(idx.get("tier2_vlm_enabled", False)),
                "tier2_provider": idx.get("tier2_provider"),
                "tier2_model": idx.get("tier2_model"),
                "tier2_cells_escalated": idx.get("tier2_cells_escalated", 0),
                "tier2_cells_updated": idx.get("tier2_cells_updated", 0),
                "flagged_cells": tot_flagged,
                "total_cells": tot_cells,
                "duration_s": idx.get("duration_s"),
                "pdf_count": len(docs),
                "perfect_critical_pdfs": perfect_crit,
                "perfect_all_pdfs": perfect_all,
                "critical_matched": ov.get("critical_matched", 0),
                "critical_total": ov.get("critical_total", 0),
                "critical_accuracy": ov.get("critical_accuracy", 0.0),
                "core_scalar_matched": ov.get("core_scalar_matched", 0),
                "core_scalar_total": ov.get("core_scalar_total", 0),
                "core_scalar_accuracy": ov.get("core_scalar_accuracy", 0.0),
                "container_fields_matched": ov.get("container_fields_matched", 0),
                "container_fields_total": ov.get("container_fields_total", 0),
                "documents": docs,
            })
    return web.json_response({"run_count": len(rows), "runs": rows})


async def api_rerun(request: web.Request) -> web.Response:
    try:
        body = await request.json()
    except Exception:
        body = {}
    enable_tier2 = bool(body.get("tier2_vlm", False))
    conf_threshold = float(body.get("conf_threshold", 90.0))
    ocr_engine = str(body.get("ocr_engine", "tesseract")).strip().lower()
    ocr_dpi = int(body.get("ocr_dpi", 144))
    if ocr_engine not in ("tesseract", "rapidocr"):
        return web.json_response({"error": f"Unsupported ocr_engine: {ocr_engine}"}, status=400)
    if ocr_dpi not in (144, 200, 300):
        return web.json_response({"error": f"Unsupported ocr_dpi: {ocr_dpi} (choose 144, 200, or 300)"}, status=400)
    engines = detect_ocr_engines()
    if not engines.get(ocr_engine, {}).get("available"):
        return web.json_response({"error": f"OCR engine '{ocr_engine}' is not available in this server environment."}, status=400)

    if enable_tier2 and not detect_vlm_provider()["available"]:
        return web.json_response(
            {
                "error": (
                    "Tier-2 Vision LLM escalation requires an API key in the server environment. "
                    "Export NOUS_API_KEY, OPENAI_API_KEY, or ANTHROPIC_API_KEY and restart server.py."
                )
            },
            status=400,
        )

    # Prevent overlapping reruns so CPU/OCR stays crisp
    with _JOBS_LOCK:
        active = next((j for j in _JOBS.values() if j["status"] == "running"), None)
        if active is not None:
            return web.json_response(active, status=202)
        job_id = uuid.uuid4().hex[:10]
        job: dict[str, Any] = {
            "job_id": job_id,
            "status": "running",
            "ocr_engine": ocr_engine,
            "ocr_dpi": ocr_dpi,
            "tier2_vlm": enable_tier2,
            "done": 0,
            "total": 9,
            "message": f"Starting {ocr_engine} @ {ocr_dpi} DPI run...",
            "run_id": None,
            "error": None,
        }
        _JOBS[job_id] = job

    def _progress(done: int, total: int, msg: str) -> None:
        with _JOBS_LOCK:
            _JOBS[job_id]["done"] = done
            _JOBS[job_id]["total"] = total
            _JOBS[job_id]["message"] = msg

    def _worker() -> None:
        try:
            payload = export_run(
                runs_dir=RUNS_DIR,
                ocr_engine=ocr_engine,
                ocr_dpi=ocr_dpi,
                enable_tier2_vlm=enable_tier2,
                conf_threshold=conf_threshold,
                progress_cb=_progress,
            )
            with _JOBS_LOCK:
                _JOBS[job_id]["status"] = "done"
                _JOBS[job_id]["done"] = payload["pdf_count"]
                _JOBS[job_id]["total"] = payload["pdf_count"]
                _JOBS[job_id]["run_id"] = payload["run_id"]
                ov = payload["overall"]
                _JOBS[job_id]["message"] = (
                    f"Completed {payload['run_id']}: "
                    f"{ov['critical_matched']}/{ov['critical_total']} ({ov['critical_accuracy'] * 100:.1f}%)"
                )
        except Exception as exc:  # noqa: BLE001
            with _JOBS_LOCK:
                _JOBS[job_id]["status"] = "error"
                _JOBS[job_id]["error"] = str(exc)
                _JOBS[job_id]["message"] = f"Failed: {exc}"

    threading.Thread(target=_worker, daemon=True).start()
    return web.json_response(job, status=202)


async def api_job_status(request: web.Request) -> web.Response:
    job_id = _safe(request.match_info["job_id"])
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
    if job is None:
        raise web.HTTPNotFound(text="Job not found")
    return web.json_response(job)


async def api_docs(request: web.Request) -> web.Response:
    rid, base = _resolve_run_dir(request.query.get("run"))
    data = _load_json(base / "index.json")
    data.setdefault("run_id", rid)
    return web.json_response(data)


async def api_doc_detail(request: web.Request) -> web.Response:
    _, base = _resolve_run_dir(request.query.get("run"))
    stem = _safe(request.match_info["stem"])
    return web.json_response(_load_json(base / stem / "result.json"))


async def api_doc_critical(request: web.Request) -> web.Response:
    _, base = _resolve_run_dir(request.query.get("run"))
    stem = _safe(request.match_info["stem"])
    fname = _safe(request.match_info["filename"])
    return web.json_response(_load_json(base / stem / "critical" / fname))


async def api_doc_cell(request: web.Request) -> web.Response:
    _, base = _resolve_run_dir(request.query.get("run"))
    stem = _safe(request.match_info["stem"])
    fname = _safe(request.match_info["filename"])
    return web.json_response(_load_json(base / stem / "cells" / fname))


async def api_doc_pdf(request: web.Request) -> web.StreamResponse:
    _, base = _resolve_run_dir(request.query.get("run"))
    stem = _safe(request.match_info["stem"])
    res = _load_json(base / stem / "result.json")
    pdf_path = Path(res["source_pdf"])
    if not pdf_path.is_file():
        raise web.HTTPNotFound(text="Source PDF missing")
    return web.FileResponse(
        pdf_path,
        headers={
            "Content-Type": "application/pdf",
            "Content-Disposition": f'inline; filename="{pdf_path.name}"',
        },
    )


async def api_doc_image(request: web.Request) -> web.StreamResponse:
    _, base = _resolve_run_dir(request.query.get("run"))
    stem = _safe(request.match_info["stem"])
    kind = request.match_info["kind"]
    if kind not in ("page.png", "overlay.png"):
        raise web.HTTPNotFound()
    p = base / stem / kind
    if not p.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(p, headers={"Cache-Control": "no-cache"})


async def api_doc_viewer(request: web.Request) -> web.Response:
    """Self-contained interactive zoom/scroll/box-highlight page rendered inside the LHS <iframe>."""
    rid, base = _resolve_run_dir(request.query.get("run"))
    stem = _safe(request.match_info["stem"])
    res = _load_json(base / stem / "result.json")
    canvas = res["canvas"]
    w, h = int(canvas["width"]), int(canvas["height"])
    cells_payload = [
        {
            "id": c["id"],
            "box_px": c["box_px"],
            "mapped_fields": c.get("mapped_fields", []),
            "min_conf": c.get("tier1_ocr", c.get("ocr", {})).get("min_conf", 0),
        }
        for c in res.get("cells", [])
    ]
    init_zoom = request.query.get("zoom", "52")
    try:
        zoom_pct = max(25, min(350, int(init_zoom)))
    except ValueError:
        zoom_pct = 52
    run_qs = f"?run={quote(rid)}" if rid else ""
    img_url = f"/api/docs/{html.escape(stem)}/page.png{run_qs}"

    page_html = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>{html.escape(stem)} viewer</title>
<style>
  * {{ box-sizing: border-box; }}
  html, body {{
    margin: 0; padding: 0; width: 100%; height: 100%;
    background: #0d1117; color: #e6edf3; font-family: -apple-system, BlinkMacSystemFont, sans-serif;
    overflow: auto;
  }}
  #stage {{
    padding: 20px;
    display: flex;
    justify-content: center;
    align-items: flex-start;
    min-width: fit-content;
  }}
  #frame {{
    position: relative;
    background: #fff;
    box-shadow: 0 12px 40px rgba(0,0,0,0.55);
    border-radius: 4px;
    overflow: hidden;
    flex-shrink: 0;
  }}
  #page-img {{
    display: block;
    width: 100%;
    height: 100%;
    user-select: none;
    pointer-events: none;
  }}
  #svg-overlay {{
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
  }}
  .cell-box {{
    fill: rgba(56, 189, 248, 0.03);
    stroke: rgba(239, 68, 68, 0.52);
    stroke-width: 2;
    cursor: pointer;
    transition: fill 120ms ease, stroke 120ms ease;
  }}
  .cell-box:hover {{
    fill: rgba(56, 189, 248, 0.16);
    stroke: #38bdf8;
    stroke-width: 4;
  }}
  .cell-box.hidden-boxes {{
    stroke: transparent;
    fill: transparent;
  }}
  .active-box {{
    fill: rgba(56, 189, 248, 0.18);
    stroke: #00e5ff;
    stroke-width: 7;
    pointer-events: none;
  }}
  .active-box.fail {{
    fill: rgba(248, 81, 73, 0.20);
    stroke: #f85149;
    stroke-width: 7;
  }}
  .active-box.pass {{
    fill: rgba(63, 185, 80, 0.18);
    stroke: #2ea043;
    stroke-width: 7;
  }}
  .active-tag {{
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-weight: 700;
    font-size: 26px;
    fill: #ffffff;
    pointer-events: none;
  }}
</style>
</head>
<body>
<div id="stage">
  <div id="frame">
    <img id="page-img" src="{img_url}" alt="{html.escape(stem)}" />
    <svg id="svg-overlay" viewBox="0 0 {w} {h}" preserveAspectRatio="none"></svg>
  </div>
</div>
<script>
const W = {w};
const H = {h};
const CELLS = {json.dumps(cells_payload)};
const frame = document.getElementById("frame");
const svg = document.getElementById("svg-overlay");

let state = {{
  zoom: {zoom_pct},
  showAllBoxes: true,
  activeBox: null,
  activeLabel: "",
  activeStatus: "neutral"
}};

function applyZoom() {{
  const scale = state.zoom / 100;
  frame.style.width = Math.round(W * scale) + "px";
  frame.style.height = Math.round(H * scale) + "px";
}}

function renderBoxes(scrollToActive) {{
  svg.innerHTML = "";
  const ns = "http://www.w3.org/2000/svg";
  for (const c of CELLS) {{
    const [x0, y0, x1, y1] = c.box_px;
    const r = document.createElementNS(ns, "rect");
    r.setAttribute("x", x0);
    r.setAttribute("y", y0);
    r.setAttribute("width", Math.max(1, x1 - x0));
    r.setAttribute("height", Math.max(1, y1 - y0));
    r.setAttribute("class", state.showAllBoxes ? "cell-box" : "cell-box hidden-boxes");
    const title = document.createElementNS(ns, "title");
    title.textContent = c.id + (c.mapped_fields.length ? " -> " + c.mapped_fields.join(", ") : "") + " (min_conf " + c.min_conf + ")";
    r.appendChild(title);
    r.addEventListener("click", () => {{
      window.parent.postMessage({{ type: "selectCell", cellId: c.id }}, "*");
    }});
    svg.appendChild(r);
  }}
  if (state.activeBox && state.activeBox.length === 4) {{
    const [x0, y0, x1, y1] = state.activeBox;
    const ar = document.createElementNS(ns, "rect");
    ar.setAttribute("x", x0);
    ar.setAttribute("y", y0);
    ar.setAttribute("width", Math.max(4, x1 - x0));
    ar.setAttribute("height", Math.max(4, y1 - y0));
    ar.setAttribute("class", "active-box " + state.activeStatus);
    svg.appendChild(ar);

    if (state.activeLabel) {{
      const bg = document.createElementNS(ns, "rect");
      const tagW = Math.min(W - x0, Math.max(180, state.activeLabel.length * 17 + 28));
      const tagY = Math.max(4, y0 - 40);
      bg.setAttribute("x", x0);
      bg.setAttribute("y", tagY);
      bg.setAttribute("width", tagW);
      bg.setAttribute("height", 36);
      bg.setAttribute("rx", 6);
      bg.setAttribute("fill", state.activeStatus === "fail" ? "#da3633" : state.activeStatus === "pass" ? "#238636" : "#0284c7");
      svg.appendChild(bg);

      const tx = document.createElementNS(ns, "text");
      tx.setAttribute("x", x0 + 12);
      tx.setAttribute("y", tagY + 27);
      tx.setAttribute("class", "active-tag");
      tx.textContent = state.activeLabel;
      svg.appendChild(tx);
    }}

    if (scrollToActive) {{
      const scale = state.zoom / 100;
      const cx = ((x0 + x1) / 2) * scale + 20;
      const cy = ((y0 + y1) / 2) * scale + 20;
      window.scrollTo({{
        left: Math.max(0, cx - window.innerWidth / 2),
        top: Math.max(0, cy - window.innerHeight / 2),
        behavior: "smooth"
      }});
    }}
  }}
}}

window.addEventListener("message", (ev) => {{
  const d = ev.data || {{}};
  if (d.type !== "viewerState") return;
  const boxChanged = JSON.stringify(d.activeBox) !== JSON.stringify(state.activeBox);
  if (typeof d.zoom === "number") state.zoom = d.zoom;
  if (typeof d.showAllBoxes === "boolean") state.showAllBoxes = d.showAllBoxes;
  state.activeBox = d.activeBox || null;
  state.activeLabel = d.activeLabel || "";
  state.activeStatus = d.activeStatus || "neutral";
  applyZoom();
  renderBoxes(Boolean(d.scrollToActive || boxChanged));
}});

applyZoom();
renderBoxes(false);
window.parent.postMessage({{ type: "viewerReady", stem: "{html.escape(stem)}" }}, "*");
</script>
</body>
</html>
"""
    return web.Response(text=page_html, content_type="text/html")


@web.middleware
async def cors_middleware(request: web.Request, handler):
    if request.method == "OPTIONS":
        resp = web.Response(status=204)
    else:
        resp = await handler(request)
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    return resp


def create_app() -> web.Application:
    app = web.Application(middlewares=[cors_middleware])
    app.router.add_get("/api/runs", api_runs)
    app.router.add_get("/api/runs/compare", api_runs_compare)
    app.router.add_post("/api/runs/rerun", api_rerun)
    app.router.add_get("/api/runs/jobs/{job_id}", api_job_status)
    app.router.add_get("/api/docs", api_docs)
    app.router.add_get("/api/docs/{stem}", api_doc_detail)
    app.router.add_get("/api/docs/{stem}/critical/{filename}", api_doc_critical)
    app.router.add_get("/api/docs/{stem}/cells/{filename}", api_doc_cell)
    app.router.add_get("/api/docs/{stem}/pdf", api_doc_pdf)
    app.router.add_get("/api/docs/{stem}/viewer", api_doc_viewer)
    app.router.add_get("/api/docs/{stem}/{kind}", api_doc_image)

    if (UI_DIST / "index.html").is_file():
        if (UI_DIST / "assets").is_dir():
            app.router.add_static("/assets", UI_DIST / "assets")

        async def spa(request: web.Request) -> web.StreamResponse:
            if request.path.startswith("/api/"):
                return web.json_response({"error": f"Unknown API endpoint: {request.path}"}, status=404)
            return web.FileResponse(UI_DIST / "index.html", headers={"Cache-Control": "no-cache"})

        app.router.add_get("/", spa)
        app.router.add_get("/{tail:.*}", spa)

    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="Bill of Lading 3-Layer Inspector Server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8530)
    args = parser.parse_args()
    vlm = detect_vlm_provider()
    print(
        f"Serving BoL 3-Layer Inspector at http://{args.host}:{args.port}/ | "
        f"Tier-2 VLM: {vlm['provider'] + '/' + vlm['model'] if vlm['available'] else 'unavailable (no API key in env)'}"
    )
    web.run_app(create_app(), host=args.host, port=args.port, print=None)


if __name__ == "__main__":
    main()
