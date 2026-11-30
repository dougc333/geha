"""Unstructured Transform API v2 Table/Image element adapter."""
from __future__ import annotations

import json
import os
from pathlib import Path
import time

import pymupdf
from unstructured_transform_client import TransformClient

from compare_parsers.common import ParserUnavailable


DEFAULT_SERVER_URL = "https://transform.unstructured.io"


def availability() -> tuple[bool, str]:
    if not os.environ.get("UNSTRUCTURED_API_KEY", "").strip():
        return False, "Set UNSTRUCTURED_API_KEY to run the Unstructured Transform API v2 detector"
    return True, "Unstructured Transform API v2 is configured"


def _server_url() -> str:
    value = os.environ.get("UNSTRUCTURED_API_URL", DEFAULT_SERVER_URL).strip().rstrip("/")
    for suffix in ("/api/v2/parse", "/api/v2"):
        if value.endswith(suffix):
            return value[:-len(suffix)]
    return value


def _completed_result(client: TransformClient, result: object) -> object:
    """Return a ParseResult, following a queued SDK response when necessary."""
    if hasattr(result, "elements"):
        return result
    job_id = getattr(result, "id", None)
    if not job_id:
        raise RuntimeError("Unstructured SDK returned neither a ParseResult nor a job ID")
    for _ in range(450):
        time.sleep(2)
        job = client.jobs.get(job_id, output="elements", include=["coordinates", "table_html"])
        state_value = getattr(job, "status", "")
        state = str(getattr(state_value, "value", state_value)).lower()
        if state in {"completed", "completed_with_warnings"}:
            completed = getattr(job, "result", None)
            if completed is None:
                raise RuntimeError("Completed Unstructured job did not include a result object")
            return completed
        if state in {"failed", "cancelled", "canceled"}:
            detail = getattr(job, "error", None) or f"status {state}"
            raise RuntimeError(f"Unstructured parse job failed: {detail}")
    raise TimeoutError("Unstructured parse job did not complete within 15 minutes")


def _model_dict(value: object) -> dict:
    dumper = getattr(value, "model_dump", None)
    if callable(dumper):
        return dumper(mode="json", by_alias=True)
    converter = getattr(value, "to_dict", None)
    if callable(converter):
        return converter()
    if isinstance(value, dict):
        return value
    raise TypeError(f"Cannot serialize Unstructured result type {type(value).__name__}")


def _coordinate_records(value: object) -> list[dict]:
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        return [row for row in value if isinstance(row, dict)]
    return []


def _bbox(coordinates: dict, metadata: dict, width: float, height: float) -> list[float] | None:
    direct = [coordinates.get(name) for name in ("left", "top", "right", "bottom")]
    if all(value is not None for value in direct):
        left, top, right, bottom = (float(value) for value in direct)
        if max(abs(left), abs(top), abs(right), abs(bottom)) <= 1.01:
            return [left * width, top * height, right * width, bottom * height]
        return [left, top, right, bottom]
    points = coordinates.get("points") or []
    if not points:
        return None
    xs = [float(point[0]) for point in points]
    ys = [float(point[1]) for point in points]
    system = coordinates.get("system") if isinstance(coordinates.get("system"), dict) else {}
    source_width = float(
        coordinates.get("layout_width") or metadata.get("layout_width") or system.get("width") or width
    )
    source_height = float(
        coordinates.get("layout_height") or metadata.get("layout_height") or system.get("height") or height
    )
    return [
        min(xs) / source_width * width,
        min(ys) / source_height * height,
        max(xs) / source_width * width,
        max(ys) / source_height * height,
    ]


def pages_from_payload(source: Path, payload: dict) -> list[dict]:
    """Normalize Transform elements into the shared per-page bounding-box schema."""
    with pymupdf.open(source) as pdf:
        pages = {number: {"page": number, "width": float(page.rect.width),
                          "height": float(page.rect.height), "boxes": []}
                 for number, page in enumerate(pdf, 1)}
    elements = payload.get("elements") or []
    counts = {"table": 0, "figure": 0}
    for element in elements:
        category = str(element.get("type", ""))
        category_lower = category.lower()
        kind = "table" if category_lower in {"table", "tablechunk"} else (
            "figure" if category_lower in {"image", "figure", "picture"} else None
        )
        metadata = element.get("metadata") or {}
        if not kind:
            continue
        for coordinates in _coordinate_records(metadata.get("coordinates")):
            page = int(coordinates.get("page_number") or metadata.get("page_number") or 0)
            if page not in pages:
                continue
            box = _bbox(coordinates, metadata, pages[page]["width"], pages[page]["height"])
            if not box:
                continue
            counts[kind] += 1
            pages[page]["boxes"].append({
                "id": f"p{page:04}-{kind}-{counts[kind]:03}",
                "kind": kind,
                "bbox": box,
                "evidence": f"Unstructured Transform v2 {category} element",
                **({"confidence": metadata["parse_confidence"]}
                   if metadata.get("parse_confidence") is not None else {}),
            })
    return list(pages.values())


def _element_markdown(element: dict) -> str:
    """Render one Transform element without discarding structured table HTML."""
    category = str(element.get("type", "")).strip().lower()
    text = str(element.get("text") or "").strip()
    metadata = element.get("metadata") or {}
    if category in {"table", "tablechunk"}:
        table_html = str(
            metadata.get("table_html") or metadata.get("text_as_html") or ""
        ).strip()
        return table_html or text
    if not text:
        return ""
    if category == "title":
        return f"## {text}"
    if category in {"listitem", "list_item"}:
        return f"- {text}"
    if category in {"image", "figure", "picture"}:
        return f"**Figure:** {text}"
    return text


def markdown_pages(source: Path, payload: dict) -> dict[int, str]:
    """Group ordered Transform elements into Markdown for every PDF page."""
    with pymupdf.open(source) as pdf:
        page_count = len(pdf)
    blocks: dict[int, list[str]] = {page: [] for page in range(1, page_count + 1)}
    for element in payload.get("elements") or []:
        if not isinstance(element, dict):
            continue
        metadata = element.get("metadata") or {}
        page = int(metadata.get("page_number") or 0)
        if page not in blocks:
            continue
        rendered = _element_markdown(element)
        if rendered:
            blocks[page].append(rendered)
    return {
        page: ("\n\n".join(content).strip() + "\n" if content else "")
        for page, content in blocks.items()
    }


def write_markdown_artifacts(source: Path, payload: dict, output: Path) -> dict:
    """Write a whole-document Markdown file and one page-aware file per page."""
    pages = markdown_pages(source, payload)
    pages_dir = output / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)
    for page, markdown in pages.items():
        (pages_dir / f"page-{page:04d}.md").write_text(markdown, encoding="utf-8")
    document_markdown = "\n\n".join(
        f"<!-- page: {page} -->\n\n{markdown.rstrip()}"
        for page, markdown in pages.items()
    ).rstrip() + "\n"
    document_path = output / "document.md"
    document_path.write_text(document_markdown, encoding="utf-8")
    return {
        "document_markdown": str(document_path),
        "page_markdown_dir": str(pages_dir),
        "page_markdown_count": len(pages),
    }


def detect(source: Path, output: Path) -> tuple[list[dict], dict]:
    api_key = os.environ.get("UNSTRUCTURED_API_KEY", "").strip()
    if not api_key:
        raise ParserUnavailable("Set UNSTRUCTURED_API_KEY to run the Unstructured Transform API v2 detector")
    with TransformClient(
        api_key=api_key,
        server_url=_server_url(),
        timeout_seconds=930,
    ) as client, source.open("rb") as stream:
        result = client.parse.run(
            input=stream,
            output="elements",
            profile="balanced",
            include=["coordinates", "table_html"],
        )
        payload = _model_dict(_completed_result(client, result))
    output.mkdir(parents=True, exist_ok=True)
    raw = output / "raw-transform-v2.json"
    raw.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    pages = pages_from_payload(source, payload)
    markdown_artifacts = write_markdown_artifacts(source, payload, output)
    state = payload.get("status", "completed")
    return pages, {
        "message": f"Unstructured Transform API v2 detection {state}",
        "raw_artifact": str(raw),
        **markdown_artifacts,
    }

