"""Mock LLM implementation backed by saved run artifacts on disk.

When ``USE_MOCK_LLM`` is enabled (the default), ``IngestionDemoAgent`` uses
``SavedRunMockLLM`` in place of live Anthropic / OpenAI / Nous API calls,
replaying saved initial HTML, review verdicts/errors, corrections, and
segmentation artifacts from ``crawl_dir/runs/<family>/<document_id>/``.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path
from typing import Any


def mock_llm_enabled() -> bool:
    """Return True unless explicitly disabled via ``USE_MOCK_LLM=0|false|no``."""
    return os.getenv("USE_MOCK_LLM", "1").strip().lower() not in {"0", "false", "no"}


def _iteration_from_path(path: Path) -> int:
    match = re.search(r"iteration-(\d+)", path.stem)
    return int(match.group(1)) if match else 0


def _page_has_html(run_dir: Path) -> int:
    pages_dir = run_dir / "pages"
    if not pages_dir.is_dir():
        return 0
    return sum(
        1
        for page_dir in pages_dir.glob("page-[0-9][0-9][0-9]")
        if (page_dir / "source.pdf").is_file() and (page_dir / "final.html").is_file()
    )


def find_saved_run_dir(
    root: Path,
    family: str,
    document_id: str,
    *,
    source_run_id: str | None = None,
    allow_unfinished: bool = False,
    exclude_run_id: str | None = None,
) -> Path:
    """Locate the saved run directory to back mock LLM responses."""
    runs_dir = root / "runs" / family / document_id
    if not runs_dir.is_dir():
        raise FileNotFoundError(f"No saved runs directory found for {family}/{document_id}: {runs_dir}")

    if source_run_id:
        explicit = runs_dir / source_run_id
        if explicit.is_dir() and _page_has_html(explicit) > 0:
            return explicit
        raise FileNotFoundError(
            f"Requested saved run {source_run_id!r} has no HTML page artifacts in {runs_dir}"
        )

    candidates = sorted(
        (
            path
            for path in runs_dir.iterdir()
            if path.is_dir()
            and path.name != exclude_run_id
            and (allow_unfinished or (path / "qc-report.json").is_file())
        ),
        key=lambda path: path.name,
        reverse=True,
    )
    for run_dir in candidates:
        if _page_has_html(run_dir) > 0:
            return run_dir

    # Fallback: accept any directory with saved HTML pages if no qc-report.json run exists.
    for run_dir in sorted(
        (p for p in runs_dir.iterdir() if p.is_dir() and p.name != exclude_run_id),
        key=lambda path: path.name,
        reverse=True,
    ):
        if _page_has_html(run_dir) > 0:
            return run_dir

    raise FileNotFoundError(
        f"No saved run with source.pdf + final.html found in {runs_dir}"
    )


class SavedRunMockLLM:
    """Drop-in mock LLM callbacks that replay saved HTML, reviews, and segments."""

    def __init__(
        self,
        root: Path,
        family: str,
        document_id: str,
        *,
        source_run_id: str | None = None,
        allow_unfinished: bool = False,
        exclude_run_id: str | None = None,
    ) -> None:
        self.saved_run_dir = find_saved_run_dir(
            root,
            family,
            document_id,
            source_run_id=source_run_id,
            allow_unfinished=allow_unfinished,
            exclude_run_id=exclude_run_id,
        )
        self.source_run_id = self.saved_run_dir.name

    def _saved_page_dir(self, source_png: Path) -> Path:
        page_name = source_png.parent.name
        return self.saved_run_dir / "pages" / page_name

    def generate_initial_html(self, source_png: Path, _model: str) -> str:
        page_dir = self._saved_page_dir(source_png)
        for name in ("iteration-00.html", "final.html"):
            candidate = page_dir / name
            if candidate.is_file():
                return candidate.read_text(encoding="utf-8")
        raise FileNotFoundError(
            f"Saved run {self.source_run_id} has no initial/final HTML for {page_dir.name}"
        )

    def review_html(
        self,
        source_png: Path,
        html_png: Path,
        _candidate: str,
        _model: str,
    ) -> dict[str, Any]:
        page_dir = self._saved_page_dir(source_png)
        iteration = _iteration_from_path(html_png)
        history_path = page_dir / "review-history.json"
        if history_path.is_file():
            try:
                history = json.loads(history_path.read_text(encoding="utf-8"))
                if isinstance(history, list):
                    match = next(
                        (
                            entry
                            for entry in history
                            if isinstance(entry, dict) and int(entry.get("iteration", -1)) == iteration
                        ),
                        None,
                    )
                    if match is None and 0 <= iteration < len(history) and isinstance(history[iteration], dict):
                        match = history[iteration]
                    if match is not None:
                        return {
                            "verdict": str(match.get("verdict", "match")),
                            "errors": list(match.get("errors") or []),
                        }
            except (json.JSONDecodeError, OSError, ValueError):
                pass
        return {"verdict": "match", "errors": []}

    def correct_html(
        self,
        source_png: Path,
        html_png: Path,
        candidate: str,
        _errors: list[dict[str, Any]],
        _model: str,
    ) -> str:
        page_dir = self._saved_page_dir(source_png)
        next_iteration = _iteration_from_path(html_png) + 1
        for name in (f"iteration-{next_iteration:02d}.html", "final.html"):
            saved = page_dir / name
            if saved.is_file():
                return saved.read_text(encoding="utf-8")
        return candidate

    def segment_page(
        self,
        source_png: Path,
        output_dir: Path,
        _model: str,
        _layout_hint: str = "",
    ) -> dict[str, Any]:
        page_dir = self._saved_page_dir(source_png)
        saved_segments = page_dir / "segments"
        output_dir.mkdir(parents=True, exist_ok=True)
        if saved_segments.is_dir():
            shutil.copytree(saved_segments, output_dir, dirs_exist_ok=True)
        regions_path = output_dir / "regions.json"
        if regions_path.is_file():
            return json.loads(regions_path.read_text(encoding="utf-8"))
        return {
            "tool_id": "saved_run_mock_segmentation",
            "page_type": "saved_mock",
            "reason": f"Replayed from saved run {self.source_run_id}",
            "regions": [],
        }

    def generate_segmented_html(
        self,
        source_png: Path,
        _segmentation: dict[str, Any],
        _segment_dir: Path,
        model: str,
    ) -> str:
        return self.generate_initial_html(source_png, model)
