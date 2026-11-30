"""Shared schema, persistence and execution helpers for parser comparisons."""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import traceback

import pymupdf

from common import ROOT, write_json
from compare_parsers import PARSERS, adapter


OUTPUT = ROOT / "compare_parsers"
DOCUMENT = "microsoft"
SOURCE = ROOT / "pdf" / "microsoft.pdf"


class ParserUnavailable(RuntimeError):
    """The optional parser or its credentials are not installed/configured."""


def digest(path: Path) -> str:
    value = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def parser_dir(name: str) -> Path:
    if name not in PARSERS:
        raise ValueError(f"Unknown comparison parser: {name}")
    return OUTPUT / DOCUMENT / name


def page_catalog() -> list[dict]:
    with pymupdf.open(SOURCE) as pdf:
        return [
            {"page": number, "width": round(float(page.rect.width), 3),
             "height": round(float(page.rect.height), 3), "boxes": []}
            for number, page in enumerate(pdf, 1)
        ]


def normalized_result(name: str, pages: list[dict], *, status: str = "completed",
                      message: str = "", raw_artifact: str | None = None) -> dict:
    by_page = {row["page"]: {**row, "boxes": list(row.get("boxes", []))} for row in page_catalog()}
    for row in pages:
        page = int(row["page"])
        if page not in by_page:
            continue
        for box in row.get("boxes", []):
            left, top, right, bottom = (round(float(value), 3) for value in box["bbox"])
            if left >= right or top >= bottom:
                continue
            by_page[page]["boxes"].append({
                "id": str(box["id"]),
                "kind": str(box["kind"]),
                "bbox": [left, top, right, bottom],
                "detector": name,
                "evidence": str(box.get("evidence", name)),
                **({"confidence": float(box["confidence"])} if box.get("confidence") is not None else {}),
            })
    rows = list(by_page.values())
    return {
        "schema_version": 1,
        "document": DOCUMENT,
        "source_pdf": str(SOURCE),
        "source_sha256": digest(SOURCE),
        "parser": name,
        "label": PARSERS[name]["label"],
        "coordinate_space": "PDF points, top-left origin",
        "status": status,
        "message": message,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "page_count": len(rows),
        "box_count": sum(len(row["boxes"]) for row in rows),
        "table_count": sum(box["kind"] == "table" for row in rows for box in row["boxes"]),
        "figure_count": sum(box["kind"] == "figure" for row in rows for box in row["boxes"]),
        "raw_artifact": raw_artifact,
        "pages": rows,
    }


def write_result(name: str, result: dict) -> dict:
    target = parser_dir(name)
    target.mkdir(parents=True, exist_ok=True)
    write_json(target / "detections.json", result)
    pages = target / "pages"
    pages.mkdir(exist_ok=True)
    for row in result.get("pages", []):
        write_json(pages / f"page-{int(row['page']):04}.json", {
            "schema_version": result.get("schema_version", 1),
            "document": result.get("document", DOCUMENT),
            "parser": name,
            "status": result.get("status"),
            **row,
        })
    return result


def status(name: str) -> dict:
    path = parser_dir(name) / "detections.json"
    if path.is_file():
        result = json.loads(path.read_text(encoding="utf-8"))
        # An unavailable result is environmental, not a permanent detection result.
        # Re-check it so installing a parser or exporting a key updates the UI
        # without requiring users to delete stale artifacts by hand.
        if result.get("status") != "unavailable":
            return result
        module = adapter(name)
        available, message = module.availability()
        if not available:
            return result
        return normalized_result(name, [], status="not-run", message=message)
    module = adapter(name)
    available, message = module.availability()
    return normalized_result(name, [], status="not-run" if available else "unavailable", message=message)


def run(name: str) -> dict:
    module = adapter(name)
    write_result(name, normalized_result(name, [], status="running", message="Detection is running"))
    try:
        pages, metadata = module.detect(SOURCE, parser_dir(name))
        result = normalized_result(name, pages, message=metadata.get("message", "Detection completed"),
                                   raw_artifact=metadata.get("raw_artifact"))
    except ParserUnavailable as error:
        result = normalized_result(name, [], status="unavailable", message=str(error))
    except Exception as error:
        result = normalized_result(name, [], status="failed", message=f"{type(error).__name__}: {error}")
        result["traceback"] = traceback.format_exc(limit=12)
    return write_result(name, result)

