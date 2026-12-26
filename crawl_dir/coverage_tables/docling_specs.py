"""Save where Docling finds each table and table cell.

    .venv/bin/python crawl_dir/coverage_tables/docling_specs.py [DOCUMENT_ID ...]

Writes specs/docling/<document_id>.json, apart from the harness specs. Docling runs on this computer
with its layout and table models. No LLM is called. Boxes are in PDF points from the top left.
"""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
RUNS = HERE.parent / "runs" / "coverage-policies"


def _bbox(box: Any, page_height: float) -> list[float]:
    box = box.to_top_left_origin(page_height=page_height)
    return [round(float(value), 1) for value in (box.l, box.t, box.r, box.b)]


def _table(item: Any, number: int, bbox: list[float], page_height: float) -> dict[str, Any]:
    return {
        "table": number, "bbox": bbox, "rows": item.data.num_rows, "columns": item.data.num_cols,
        "cells": [
            {
                "row": cell.start_row_offset_idx, "column": cell.start_col_offset_idx,
                "row_span": cell.end_row_offset_idx - cell.start_row_offset_idx,
                "column_span": cell.end_col_offset_idx - cell.start_col_offset_idx,
                "header": bool(cell.column_header), "text": cell.text,
                "bbox": _bbox(cell.bbox, page_height) if cell.bbox else None,
            }
            for cell in item.data.table_cells
        ],
    }


def pages_from(document: Any) -> list[dict[str, Any]]:
    """The tables on each page. Docling's other objects are left out."""
    pages = {
        number: {"page": number, "size": [round(page.size.width, 1), round(page.size.height, 1)], "boxes": [], "tables": []}
        for number, page in sorted(document.pages.items())
    }
    for number, item in enumerate(document.tables, 1):
        for place in item.prov:
            page, height = pages[place.page_no], document.pages[place.page_no].size.height
            bbox = _bbox(place.bbox, height)
            page["boxes"].append({"type": "table", "bbox": bbox, "text": f"table {number}"})
            page["tables"].append(_table(item, number, bbox, height))
    return list(pages.values())


def spec_for(document_id: str, source: Path) -> dict[str, Any]:
    from crawl_dir.src.pipeline.table_extraction import native_text_converter, ocr_table_converter

    document, ocr_used = native_text_converter().convert(source).document, False
    # The same fallback as the pipeline: a table with no readable cells is an image, so read it with OCR.
    if any(not table.data.table_cells for table in document.tables):
        document, ocr_used = ocr_table_converter().convert(source).document, True
    return {
        "schema_version": 1,
        "document_id": document_id,
        "status": "draft-unreviewed",
        "source": {"file": source.relative_to(HERE.parent).as_posix(), "sha256": hashlib.sha256(source.read_bytes()).hexdigest()},
        "made_by": {"tool": "docling", "docling": version("docling"), "docling_core": version("docling-core"), "ocr_used": ocr_used},
        "made_at": datetime.now(timezone.utc).isoformat(),
        "pages": pages_from(document),
    }


def main() -> int:
    sys.path.insert(0, str(HERE.parents[1]))
    wanted = set(sys.argv[1:])
    specs = [*sorted((HERE / "specs").glob("*.json")), *sorted((HERE / "specs" / "untuned").glob("*.json"))]
    specs = [path for path in specs if not wanted or path.stem in wanted]
    target = HERE / "specs" / "docling"
    target.mkdir(exist_ok=True)
    failed, tables = [], 0
    for number, path in enumerate(specs, 1):
        print(f"PROGRESS {number}/{len(specs)} {path.stem}", flush=True)
        try:
            spec = spec_for(path.stem, RUNS / json.loads(path.read_text(encoding="utf-8"))["source"])
        except Exception as error:  # one unreadable PDF must not stop the rest
            failed.append(path.stem)
            print(f"{path.stem}: {type(error).__name__}: {error}", file=sys.stderr, flush=True)
            continue
        temporary = target / f".{path.name}.tmp"
        temporary.write_text(json.dumps(spec, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        temporary.replace(target / path.name)
        tables += sum(len(page["tables"]) for page in spec["pages"])
    print(f"Docling read {len(specs) - len(failed)} of {len(specs)} PDFs and found {tables} tables."
          + (f" Failed: {', '.join(failed)}." if failed else ""), flush=True)
    return 1 if failed and len(failed) == len(specs) else 0


if __name__ == "__main__":
    sys.exit(main())
