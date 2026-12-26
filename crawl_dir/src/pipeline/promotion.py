"""Promote only fully reviewed candidates into the production corpus.

A run passes review in one of two ways: its QC report passed, or a person approved every page
(see ``page_approvals.py``). Structural errors block both.
"""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from .artifact_io import atomic_json, sha256_file
from .page_approvals import FILE_NAME as APPROVALS_FILE
from .page_approvals import approved_pages


def _page_blockers(page_dir: Path) -> list[str]:
    manifest_path = page_dir / "page-manifest.json"
    if not manifest_path.is_file():
        return [f"{page_dir.name}: missing page-manifest.json"]
    page = json.loads(manifest_path.read_text())
    if page.get("status") != "passed":
        return [f"{page_dir.name}: has not passed review"]
    blockers = []
    # The manifest names the reviewed files, for example final.html after visual correction.
    for name in ("source.pdf", page.get("markdown") or "page.md", page.get("html") or "page.html"):
        path = (page_dir / name).resolve()
        if page_dir.resolve() not in path.parents or not path.is_file():
            blockers.append(f"{page_dir.name}: missing {name}")
    return blockers


def promotion_blockers(run_dir: Path) -> list[str]:
    """Everything that stops this run from being promoted. promote_run applies the same list."""
    run_dir = run_dir.resolve()
    qc_path = run_dir / "qc-report.json"
    manifest_path = run_dir / "run-manifest.json"
    if not qc_path.is_file() or not manifest_path.is_file():
        return ["missing qc-report.json or run-manifest.json"]
    qc = json.loads(qc_path.read_text())
    visual = qc.get("visual_verification") or {}
    page_dirs = sorted((run_dir / "pages").glob("page-*"))
    approved = approved_pages(run_dir)
    by_people = bool(page_dirs) and all(page_dir.name in approved for page_dir in page_dirs)
    blockers = []
    if qc.get("status") not in (("passed", "needs_visual_review") if by_people else ("passed",)):
        blockers.append(f"qc status is {qc.get('status')!r}")
    if by_people:
        if visual.get("status") == "failed":
            blockers.append("visual verification failed")
    elif visual.get("status") != "passed" or visual.get("passed_pages") != visual.get("total_pages"):
        blockers.append(f"visual verification {visual.get('passed_pages')}/{visual.get('total_pages')} pages")
    if qc.get("structural_errors"):
        blockers.append(f"{len(qc['structural_errors'])} structural errors")
    if blockers:
        return blockers  # The slower file checks only matter for a run that passed review.

    if len(page_dirs) != qc.get("page_count"):
        blockers.append(f"{len(page_dirs)} page folders, but the QC report covers {qc.get('page_count')}")
    if not by_people:
        for page_dir in page_dirs:
            blockers += _page_blockers(page_dir)
    for name in ("candidate/document.md", "candidate/chunks.jsonl", "candidate/tables"):
        if not (run_dir / name).exists():
            blockers.append(f"missing {name}")
    source = run_dir / "input" / "source.pdf"
    if not source.is_file():
        blockers.append("missing input/source.pdf")
    elif sha256_file(source) != json.loads(manifest_path.read_text()).get("source_sha256"):
        blockers.append("source hash no longer matches the manifest")
    return blockers


def promote_run(run_dir: Path, reviewed_root: Path, approved_by: str | None = None) -> Path:
    run_dir = run_dir.resolve()
    blockers = promotion_blockers(run_dir)
    if blockers:
        raise ValueError("Run cannot be promoted: " + "; ".join(blockers))
    manifest = json.loads((run_dir / "run-manifest.json").read_text())
    qc = json.loads((run_dir / "qc-report.json").read_text())

    destination = (
        reviewed_root.resolve()
        / manifest["family"]
        / manifest["document_id"]
        / manifest["document_version"]
    )
    if destination.exists():
        raise FileExistsError(destination)
    # Copy beside the destination and rename, so a failed copy never looks like an approved document.
    staging = destination.with_name(f".{destination.name}.copying")
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    shutil.copy2(run_dir / "input" / "source.pdf", staging / "source.pdf")
    shutil.copytree(run_dir / "pages", staging / "pages")
    shutil.copytree(run_dir / "candidate" / "tables", staging / "tables")
    for name in ("document.md", "chunks.jsonl"):
        shutil.copy2(run_dir / "candidate" / name, staging / name)
    for path in (run_dir / "candidate" / "chunks.masked.jsonl", run_dir / APPROVALS_FILE):
        if path.is_file():
            shutil.copy2(path, staging / path.name)
    atomic_json(staging / "manifest.json", {
        **manifest,
        "promotion_status": "promoted",
        "promoted_at": datetime.now(timezone.utc).isoformat(),
        "approved_by": approved_by,
        "source_run": str(run_dir),
        "qc": qc,
    })
    staging.rename(destination)
    return destination
