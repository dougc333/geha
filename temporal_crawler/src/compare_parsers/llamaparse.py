"""LlamaCloud Parse table/image detector normalized to PDF-point boxes."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pymupdf

from compare_parsers.common import ParserUnavailable


def availability() -> tuple[bool, str]:
    try:
        import llama_cloud  # noqa: F401
    except ImportError:
        return False, 'Install "llama-cloud>=2.17" to run LlamaParse'
    if not os.environ.get("LLAMA_CLOUD_API_KEY", "").strip():
        return False, "Set LLAMA_CLOUD_API_KEY to run LlamaParse"
    tier = os.environ.get("LLAMA_PARSE_TIER", "agentic")
    version = os.environ.get("LLAMA_PARSE_VERSION", "latest")
    return True, f"LlamaParse is configured ({tier}, {version})"


def _value(value):
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json", by_alias=True)
    if isinstance(value, dict):
        return value
    raise TypeError(f"Cannot serialize LlamaParse result type {type(value).__name__}")


def _item_bbox(item: dict) -> list[dict]:
    value = item.get("bbox") or []
    if isinstance(value, dict):
        return [value]
    return [box for box in value if isinstance(box, dict)]


def pages_from_payload(source: Path, payload: dict) -> list[dict]:
    """Normalize LlamaParse item boxes into the shared per-page schema."""
    with pymupdf.open(source) as pdf:
        pages = {
            number: {
                "page": number,
                "width": float(page.rect.width),
                "height": float(page.rect.height),
                "boxes": [],
            }
            for number, page in enumerate(pdf, 1)
        }

    item_pages = ((payload.get("items") or {}).get("pages") or [])
    counts = {"table": 0, "figure": 0}
    for parsed_page in item_pages:
        page_number = int(parsed_page.get("page_number") or 0)
        if page_number not in pages or parsed_page.get("success") is False:
            continue
        target = pages[page_number]
        parsed_width = float(parsed_page.get("page_width") or target["width"])
        parsed_height = float(parsed_page.get("page_height") or target["height"])
        x_scale = target["width"] / parsed_width
        y_scale = target["height"] / parsed_height
        for item in parsed_page.get("items") or []:
            item_type = str(item.get("type") or "").lower()
            kind = "table" if item_type == "table" else (
                "figure" if item_type in {"image", "figure", "picture", "chart"} else None
            )
            if not kind:
                continue
            boxes = _item_bbox(item)
            for box_index, box in enumerate(boxes, 1):
                if not all(key in box for key in ("x", "y", "w", "h")):
                    continue
                left = float(box["x"]) * x_scale
                top = float(box["y"]) * y_scale
                right = (float(box["x"]) + float(box["w"])) * x_scale
                bottom = (float(box["y"]) + float(box["h"])) * y_scale
                counts[kind] += 1
                item_id = item.get("id") or f"p{page_number:04}-{kind}-{counts[kind]:03}"
                target["boxes"].append({
                    "id": f"{item_id}-{box_index}" if len(boxes) > 1 else str(item_id),
                    "kind": kind,
                    "bbox": [left, top, right, bottom],
                    "evidence": f"LlamaParse {item_type} item",
                })
    return list(pages.values())


def detect(source: Path, output: Path) -> tuple[list[dict], dict]:
    try:
        from llama_cloud import LlamaCloud
    except ImportError as error:
        raise ParserUnavailable('Install "llama-cloud>=2.17" to run LlamaParse') from error
    api_key = os.environ.get("LLAMA_CLOUD_API_KEY", "").strip()
    if not api_key:
        raise ParserUnavailable("Set LLAMA_CLOUD_API_KEY to run LlamaParse")

    output.mkdir(parents=True, exist_ok=True)
    client = LlamaCloud(api_key=api_key)
    uploaded = client.files.create(file=str(source), purpose="parse")
    tier = os.environ.get("LLAMA_PARSE_TIER", "agentic")
    version = os.environ.get("LLAMA_PARSE_VERSION", "latest")
    result = client.parsing.parse(
        file_id=uploaded.id,
        tier=tier,
        version=version,
        expand=["items", "markdown_full", "text_full"],
    )
    payload = _value(result)

    raw = output / "raw-llamaparse.json"
    raw.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (output / "output.md").write_text(payload.get("markdown_full") or "", encoding="utf-8")
    (output / "output.txt").write_text(payload.get("text_full") or "", encoding="utf-8")
    pages = pages_from_payload(source, payload)
    return pages, {
        "message": f"LlamaParse detection completed ({tier}, {version})",
        "raw_artifact": str(raw),
    }
