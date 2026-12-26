"""People's page approvals, kept in ``page-approvals.json`` beside the run they apply to.

Each approval stores the hash of the files that were on screen. If one of them changes, the
approval no longer counts.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .artifact_io import atomic_json, sha256_file

FILE_NAME = "page-approvals.json"


def page_files(page_dir: Path) -> list[str]:
    """The files a reviewer checks: the source page, its text, and its HTML when it has any."""
    page = json.loads((page_dir / "page-manifest.json").read_text(encoding="utf-8"))
    names = ["source.pdf", page.get("markdown") or "page.md", *([page["html"]] if page.get("html") else [])]
    for name in names:
        path = (page_dir / name).resolve()
        if page_dir.resolve() not in path.parents or not path.is_file():
            raise ValueError(f"{page_dir.name}: missing {name}")
    return names


def approved_pages(run_dir: Path) -> dict[str, dict[str, Any]]:
    """Approvals whose files are unchanged, by page folder name."""
    path = run_dir / FILE_NAME
    if not path.is_file():
        return {}
    valid = {}
    for name, approval in json.loads(path.read_text(encoding="utf-8"))["pages"].items():
        page_dir = run_dir / "pages" / name
        try:
            current = {file: sha256_file(page_dir / file) for file in page_files(page_dir)}
        except (OSError, ValueError):
            continue
        if current == approval["files"]:
            valid[name] = approval
    return valid


def approve_page(run_dir: Path, name: str, approved_by: str) -> None:
    page_dir = run_dir / "pages" / name
    pages = approved_pages(run_dir)
    pages[name] = {
        "approved_by": approved_by,
        "approved_at": datetime.now(timezone.utc).isoformat(),
        "files": {file: sha256_file(page_dir / file) for file in page_files(page_dir)},
    }
    atomic_json(run_dir / FILE_NAME, {"schema_version": 1, "pages": dict(sorted(pages.items()))})
