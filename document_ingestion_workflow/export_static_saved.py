"""Export saved runs from /Users/dc/geha/crawl_dir/runs/ into ui/public/saved/ for zero-backend Vercel deployment.

Generates:
  - ui/public/saved/documents.json
  - ui/public/saved/previous/<doc_slug>.json
  - ui/public/saved/events/<doc_slug>.json   (simulated LLM streaming events built from real saved runs)
  - ui/public/saved/artifacts/<rel_path>     (source.pdf, iteration-00.html, final.html, and referenced assets)
"""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

WORKFLOW_DIR = Path(__file__).resolve().parent
GEHA_ROOT = WORKFLOW_DIR.parent
if str(GEHA_ROOT) not in sys.path:
    sys.path.insert(0, str(GEHA_ROOT))
CRAWL_ROOT = GEHA_ROOT / "crawl_dir"
STATE_DB = CRAWL_ROOT / "state" / "ingestion.sqlite3"
OUT_ROOT = WORKFLOW_DIR / "ui" / "public" / "saved"

DEFAULT_DOCUMENT = "coverage-policies/geha-coverage-policy-datroway.pdf"
MAX_PAGES_PER_RUN = 8  # keeps KFF / large reports fast and lightweight for Vercel static deploy
MAX_RUNS_PER_DOC = 2

DEMO_DOCUMENTS: dict[str, dict[str, Any]] = {
    DEFAULT_DOCUMENT: {
        "title": "Datroway",
        "family": "coverage-policies",
        "filename": "geha-coverage-policy-datroway.pdf",
        "layout_kind": "mixed_policy",
        "max_runs": 20,
    },
    "coverage-policies/geha-coverage-policy-elrexfio.pdf": {
        "title": "Elrexfio",
        "family": "coverage-policies",
        "filename": "geha-coverage-policy-elrexfio.pdf",
        "layout_kind": "mixed_policy",
    },
    "coverage-policies/geha-coverage-policy-bendamustine.pdf": {
        "title": "Bendamustine",
        "family": "coverage-policies",
        "filename": "geha-coverage-policy-bendamustine.pdf",
        "layout_kind": "native_text_report",
    },
    "forms/bill-of-lading.pdf": {
        "title": "Bill of lading",
        "family": "forms",
        "filename": "bill-of-lading.pdf",
        "layout_kind": "dense_form",
    },
    "forms/bill_of_lading_alt_2.pdf": {
        "title": "Bill of lading alt 2",
        "family": "forms",
        "filename": "bill_of_lading_alt_2.pdf",
        "layout_kind": "dense_form",
    },
    "research/ey-limra-workforce-benefits-study-final-2025.pdf": {
        "title": "EY workforce benefits",
        "family": "research",
        "filename": "ey-limra-workforce-benefits-study-final-2025.pdf",
        "layout_kind": "hybrid_figure_report",
        "max_runs": 2,
    },
    "benefits_research/files.kff.org/attachment/Employer-Health-Benefits-Survey-2025-Annual-Survey.pdf": {
        "title": "2025 Employer Health Benefits Survey",
        "family": "benefits_research",
        "filename": "files.kff.org/attachment/Employer-Health-Benefits-Survey-2025-Annual-Survey.pdf",
        "layout_kind": "hybrid_figure_report",
        "reuse_run_dir": True,
        "max_runs": 2,
    },
}


def doc_slug(document: str) -> str:
    return re.sub(r"[^a-zA-Z0-9._-]+", "__", document)


def copy_artifact(src: Path, rel_key: str) -> str:
    dst = OUT_ROOT / "artifacts" / rel_key
    dst.parent.mkdir(parents=True, exist_ok=True)
    if not dst.exists():
        shutil.copy2(src, dst)
    return f"/saved/artifacts/{rel_key}"


def export_run(run_dir: Path, family: str, doc_id: str) -> dict[str, dict[str, Any]]:
    pages_dir = run_dir / "pages"
    if not pages_dir.is_dir():
        return {}
    comparisons: dict[str, dict[str, Any]] = {}
    page_dirs = sorted(pages_dir.glob("page-[0-9][0-9][0-9]"))
    for page_dir in page_dirs:
        if len(comparisons) >= MAX_PAGES_PER_RUN:
            break
        source_pdf = page_dir / "source.pdf"
        final_html = page_dir / "final.html"
        if not source_pdf.is_file() or not final_html.is_file():
            continue
        page = int(page_dir.name.rsplit("-", 1)[-1])
        initial_html = page_dir / "iteration-00.html"
        mode = "vision" if initial_html.is_file() else "native"
        tool_id = "native_pdf_text_structure"
        manifest_path = page_dir / "page-manifest.json"
        if manifest_path.is_file():
            try:
                tool_id = json.loads(manifest_path.read_text(encoding="utf-8")).get("tool_id") or tool_id
            except Exception:
                pass
        regions_path = page_dir / "segments" / "regions.json"
        if regions_path.is_file():
            try:
                tool_id = json.loads(regions_path.read_text(encoding="utf-8")).get("tool_id", "bill_of_lading_named_cell_ocr")
            except Exception:
                tool_id = "bill_of_lading_named_cell_ocr"
        elif mode == "vision" and tool_id == "native_pdf_text_structure":
            tool_id = "native_pdf_visual_figures" if family == "research" else "whole_page_semantic_html"

        prefix = f"{family}/{doc_id}/{run_dir.name}/{page_dir.name}"
        pdf_url = copy_artifact(source_pdf, f"{prefix}/source.pdf")
        after_url = copy_artifact(final_html, f"{prefix}/final.html")
        before_url = copy_artifact(initial_html, f"{prefix}/iteration-00.html") if mode == "vision" else after_url

        # Copy only PNGs actually referenced inside iteration-00.html / final.html
        html_blob = final_html.read_text(encoding="utf-8", errors="ignore")
        if initial_html.is_file():
            html_blob += "\n" + initial_html.read_text(encoding="utf-8", errors="ignore")
        for img in page_dir.glob("*.png"):
            if img.name in html_blob and img.stat().st_size <= 2_500_000:
                copy_artifact(img, f"{prefix}/{img.name}")

        base = {"page": page, "mode": mode, "tool_id": tool_id, "source_pdf": pdf_url}
        comparisons[str(page)] = {
            "before": {**base, "html": before_url},
            "after": {**base, "html": after_url},
        }
    return comparisons


def sqlite_run_ids() -> set[str]:
    if not STATE_DB.is_file():
        return set()
    try:
        conn = sqlite3.connect(STATE_DB)
        rows = conn.execute("SELECT run_id FROM runs WHERE last_event_seq > 0").fetchall()
        conn.close()
        return {str(r[0]) for r in rows}
    except sqlite3.Error:
        return set()


def load_sqlite_events(run_id: str, pages: dict[str, dict[str, Any]]) -> list[dict[str, Any]] | None:
    """Load real stored trace events for ``run_id`` from SQLite and rewrite artifact URLs for static hosting."""
    if not STATE_DB.is_file():
        return None
    try:
        conn = sqlite3.connect(STATE_DB)
        rows = conn.execute(
            "SELECT payload FROM events WHERE run_id = ? ORDER BY seq",
            (run_id,),
        ).fetchall()
        conn.close()
    except sqlite3.Error:
        return None
    if not rows:
        return None

    rewritten: list[dict[str, Any]] = []
    for (payload_text,) in rows:
        ev = json.loads(payload_text)
        ev_type = ev.get("type")
        page_key = str(ev.get("page")) if ev.get("page") is not None else None
        comp = pages.get(page_key) if page_key is not None else None
        if ev_type == "before_ready":
            if comp is None:
                continue
            ev = {**ev, **comp["before"]}
        elif ev_type == "after_ready":
            if comp is None:
                continue
            ev = {**ev, **comp["after"]}
        elif ev_type == "native_page_ready":
            if comp is None:
                continue
            ev = {**ev, **comp["after"]}
        rewritten.append(ev)
    return rewritten


def build_simulated_events(document: str, title: str, run_id: str, pages: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Build a realistic simulated LLM streaming event sequence from a real saved run."""
    now = datetime.now(timezone.utc).isoformat()
    events: list[dict[str, Any]] = []
    seq = 0

    def emit(ev_type: str, **extra: Any) -> None:
        nonlocal seq
        seq += 1
        events.append({"type": ev_type, "seq": seq, "at": now, **extra})

    emit("agent_started", document=document, title=title, run_id=run_id, mode="simulated_saved_replay")
    sorted_pages = sorted(pages.items(), key=lambda kv: int(kv[0]))
    emit("document_classified", document=document, pages=len(sorted_pages), message=f"Loaded {len(sorted_pages)} pages from saved run {run_id}")

    for _, comp in sorted_pages:
        before = comp["before"]
        after = comp["after"]
        page_num = before["page"]
        mode = before["mode"]
        tool_id = before["tool_id"]
        if mode == "vision":
            emit("page_started", page=page_num, mode="vision", tool_id=tool_id, message=f"Page {page_num}: simulated LLM visual reconstruction ({tool_id})")
            emit("before_ready", **before)
            emit("vision_review", page=page_num, verdict="refined", message=f"Page {page_num}: LLM reviewer checked layout/table fidelity and applied visual fixes")
            emit("after_ready", **after)
        else:
            emit("page_started", page=page_num, mode="native", tool_id=tool_id, message=f"Page {page_num}: native PDF text structure extraction")
            emit("native_page_ready", **after)

    emit("agent_finished", run_id=run_id, document=document, pages=len(sorted_pages), message="Simulated LLM replay complete (served from saved artifacts).")
    return events


def main() -> None:
    if OUT_ROOT.exists():
        shutil.rmtree(OUT_ROOT)
    (OUT_ROOT / "previous").mkdir(parents=True, exist_ok=True)
    (OUT_ROOT / "events").mkdir(parents=True, exist_ok=True)
    (OUT_ROOT / "traces").mkdir(parents=True, exist_ok=True)
    (OUT_ROOT / "artifacts").mkdir(parents=True, exist_ok=True)
    (OUT_ROOT / "layout-overlays").mkdir(parents=True, exist_ok=True)

    valid_sqlite_runs = sqlite_run_ids()
    catalog: list[dict[str, Any]] = []
    for document, cfg in DEMO_DOCUMENTS.items():
        doc_id = "--".join(Path(cfg["filename"]).with_suffix("").parts)
        runs_dir = CRAWL_ROOT / "runs" / cfg["family"] / doc_id
        unfinished_ok = bool(cfg.get("reuse_run_dir"))
        candidates = sorted(
            (p for p in runs_dir.iterdir() if p.is_dir() and (unfinished_ok or (p / "qc-report.json").is_file())),
            key=lambda p: p.name,
            reverse=True,
        ) if runs_dir.is_dir() else []

        exported_runs: list[dict[str, Any]] = []
        max_runs = int(cfg.get("max_runs", MAX_RUNS_PER_DOC))
        for run_dir in candidates:
            if valid_sqlite_runs and run_dir.name not in valid_sqlite_runs:
                continue
            pages = export_run(run_dir, cfg["family"], doc_id)
            if not pages:
                continue
            sq_events = load_sqlite_events(run_dir.name, pages)
            if sq_events is None:
                continue
            exported_runs.append({
                "run_id": run_dir.name,
                "run_dir": str(run_dir),
                "pages": pages,
                "_events": sq_events,
            })
            if len(exported_runs) >= max_runs:
                break

        if not exported_runs:
            print(f"SKIP (no runs with SQLite traces): {document}")
            continue

        top_run = exported_runs[0]
        top_events = top_run["_events"]
        public_runs = [
            {"run_id": r["run_id"], "run_dir": r["run_dir"], "pages": r["pages"]}
            for r in exported_runs
        ]
        vision_pages = [int(p) for p, c in top_run["pages"].items() if c["before"]["mode"] == "vision"]
        catalog.append({
            "document": document,
            "title": cfg["title"],
            "filename": cfg["filename"],
            "page_count": len(top_run["pages"]),
            "image_only_pages": vision_pages,
            "visual_reconstruction_pages": vision_pages,
        })

        slug = doc_slug(document)
        (OUT_ROOT / "previous" / f"{slug}.json").write_text(
            json.dumps({
                "available": True,
                "run_id": top_run["run_id"],
                "pages": top_run["pages"],
                "runs": public_runs,
            }, indent=2),
            encoding="utf-8",
        )
        (OUT_ROOT / "events" / f"{slug}.json").write_text(json.dumps(top_events, indent=2), encoding="utf-8")
        for run_entry in exported_runs:
            trace_name = f"{slug}__{doc_slug(run_entry['run_id'])}.json"
            (OUT_ROOT / "traces" / trace_name).write_text(
                json.dumps({"run_id": run_entry["run_id"], "source": "sqlite", "events": run_entry["_events"]}, indent=2),
                encoding="utf-8",
            )
        print(f"EXPORTED {cfg['title']:<36} | runs={len(exported_runs)} | pages={len(top_run['pages'])} | events={len(top_events)}")

    (OUT_ROOT / "documents.json").write_text(
        json.dumps({"documents": catalog, "default": catalog[0]["document"] if catalog else DEFAULT_DOCUMENT}, indent=2),
        encoding="utf-8",
    )

    # Export Bill of Lading layout-line overlay PDFs for static mode.
    try:
        from document_ingestion_workflow.bill_of_lading_workflow import draw_bill_of_lading_layout_on_pdf

        bol_overlays = [
            ("forms/bill-of-lading.pdf", ("gpt4o_only_8block_ocr.py", "refined_layout.py")),
            ("forms/bill_of_lading_alt_2.pdf", ("alt_2/layout.json",)),
        ]
        for bol_doc, layouts in bol_overlays:
            src_pdf = CRAWL_ROOT / "raw" / bol_doc
            if not src_pdf.is_file():
                continue
            for layout_name in layouts:
                out_name = f"{doc_slug(bol_doc)}__{doc_slug(layout_name)}.pdf"
                pdf_bytes = draw_bill_of_lading_layout_on_pdf(src_pdf, layout_name)
                (OUT_ROOT / "layout-overlays" / out_name).write_bytes(pdf_bytes)
                print(f"EXPORTED layout overlay: {out_name} ({len(pdf_bytes) // 1024} KB)")
    except Exception as exc:
        print(f"WARNING: could not export Bill of Lading layout overlays: {exc}")

    # Export Bendamustine Docling Python code + JSON spec for static mode.
    pdf_conv = CRAWL_ROOT / "src" / "pipeline" / "pdf_conversion.py"
    scanned = CRAWL_ROOT / "src" / "pipeline" / "scanned_ingestion.py"
    docling_spec = CRAWL_ROOT / "coverage_tables" / "specs" / "docling" / "geha-coverage-policy-bendamustine.json"
    code_parts: list[str] = []
    if pdf_conv.is_file():
        code_parts.append("# === crawl_dir/src/pipeline/pdf_conversion.py ===\n" + pdf_conv.read_text(encoding="utf-8"))
    if scanned.is_file():
        scanned_lines = scanned.read_text(encoding="utf-8").splitlines()
        code_parts.append("# === crawl_dir/src/pipeline/scanned_ingestion.py (lines 512-575) ===\n" + "\n".join(scanned_lines[511:575]))
    (OUT_ROOT / "bendamustine-code-spec.json").write_text(
        json.dumps({
            "python_path": "crawl_dir/src/pipeline/pdf_conversion.py + scanned_ingestion.py",
            "python_code": "\n\n".join(code_parts),
            "spec_path": "crawl_dir/coverage_tables/specs/docling/geha-coverage-policy-bendamustine.json",
            "spec_json": docling_spec.read_text(encoding="utf-8") if docling_spec.is_file() else "{}",
        }, indent=2),
        encoding="utf-8",
    )

    total_mb = sum(p.stat().st_size for p in OUT_ROOT.rglob("*") if p.is_file()) / (1024 * 1024)
    print(f"\nDone! Exported {len(catalog)} documents into {OUT_ROOT} ({total_mb:.2f} MB total)")


if __name__ == "__main__":
    main()
