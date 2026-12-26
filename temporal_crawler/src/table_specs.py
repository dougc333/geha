"""The table harness: Docling reads every table in a PDF, and each table gets its own spec file.

    src/.venv/bin/python -B src/table_specs.py read  [microsoft] [alphabet] [airbnb]
    src/.venv/bin/python -B src/table_specs.py build [microsoft] [alphabet] [airbnb]
    src/.venv/bin/python -B src/table_specs.py check [microsoft] [alphabet] [airbnb]

read runs Docling again on every page and saves all it found, unchanged, as output/<document>/docling/pages-0001-0008.json.
build makes the specs from those files. It runs Docling only for pages that have none, or when the PDF changed.
It writes specs/<document>/page-0056-table-1.json: the table's place, size and cells, each cell with its
own place. Docling's local layout and table models find them. No LLM is called. PyMuPDF only gives the PDF's
own text, which the checks in table_checks.py compare with what Docling read.
check needs neither Docling nor its files: it checks the saved specs against the PDFs again.
"""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
from html import escape
import re
from importlib.metadata import version
from pathlib import Path
import sys
from typing import Iterator

import pymupdf as fitz

from code_refs import reference
from common import OUTPUT, ROOT, local_cache, read_json, source_pdf, write_json
from table_checks import check_table, read_source

SPECS = ROOT / "specs"
DOCUMENTS = ("microsoft", "alphabet", "airbnb")
PAGES_AT_ONCE = 8  # keeps memory low on long PDFs
SETTINGS = {"ocr": False, "table_model": "accurate"}


def file_sha256(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def converter():
    local_cache()
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions, TableFormerMode
    from docling.document_converter import DocumentConverter, PdfFormatOption

    options = PdfPipelineOptions(do_ocr=False, do_table_structure=True)
    options.table_structure_options.mode = TableFormerMode.ACCURATE
    options.accelerator_options.num_threads = 4
    return DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)})


def docling_folder(document: str) -> Path:
    return OUTPUT / document / "docling"


def read_pdf(document: str, again: bool = False) -> dict:
    """Save Docling's own JSON for every page of the PDF. What is already saved is kept, so a stopped run can go on."""
    source, folder = source_pdf(document), docling_folder(document)
    with fitz.open(source) as pdf:
        count = len(pdf)
    record = read_json(folder / "read.json") if (folder / "read.json").exists() else {}
    wanted = {"source_sha256": file_sha256(source), "settings": SETTINGS, "pages": count}
    if again or any(record.get(key) != value for key, value in wanted.items()):
        record = {**wanted, "docling": version("docling"), "read_at": now(), "files": []}
        write_json(folder / "read.json", record)
    docling = None
    for first in range(1, count + 1, PAGES_AT_ONCE):
        last = min(count, first + PAGES_AT_ONCE - 1)
        name = f"pages-{first:04}-{last:04}.json"
        if name in record["files"] and (folder / name).exists():
            continue
        if version("docling") != record["docling"]:
            raise SystemExit(f"{document}: some pages were read with Docling {record['docling']}. Run read to read them all again.")
        docling = docling or converter()
        result = docling.convert(source, page_range=(first, last))
        if result.status.value != "success":
            raise SystemExit(f"{document}: Docling could not read pages {first} to {last}: {result.errors}")
        write_json(folder / name, result.document.export_to_dict())
        record["files"] = sorted({*record["files"], name})
        write_json(folder / "read.json", record)
        print(f"{document}: Docling read page {last} of {count}", flush=True)
    return record


def place(box: dict, page_height: float) -> list[float]:
    """A box in PDF points from the page's top left corner."""
    top, bottom = box["t"], box["b"]
    if box["coord_origin"] == "BOTTOMLEFT":
        top, bottom = page_height - top, page_height - bottom
    return [round(float(value), 1) for value in (box["l"], top, box["r"], bottom)]


def read_tables(document: str) -> Iterator[tuple[int, list[dict]]]:
    """Each page's tables from Docling's saved JSON, from top to bottom."""
    folder = docling_folder(document)
    for name in read_json(folder / "read.json")["files"]:
        saved_json = read_json(folder / name)
        first, last = map(int, Path(name).stem.split("-")[1:])
        pages: dict[int, list[dict]] = {number: [] for number in range(first, last + 1)}
        for item in saved_json["tables"]:
            data = item["data"]
            captions = [saved_json["texts"][int(caption["$ref"].rsplit("/", 1)[1])]["text"] for caption in item["captions"]]
            for where in item["prov"]:
                height = saved_json["pages"][str(where["page_no"])]["size"]["height"]
                pages[where["page_no"]].append({
                    "bbox": place(where["bbox"], height), "rows": data["num_rows"], "columns": data["num_cols"],
                    "caption": "".join(captions).strip(),
                    "cells": [{
                        "row": cell["start_row_offset_idx"], "column": cell["start_col_offset_idx"],
                        "row_span": cell["end_row_offset_idx"] - cell["start_row_offset_idx"],
                        "column_span": cell["end_col_offset_idx"] - cell["start_col_offset_idx"],
                        "header": bool(cell["column_header"]), "text": cell["text"],
                        "bbox": place(cell["bbox"], height) if cell.get("bbox") else None,
                    } for cell in data["table_cells"]],
                })
        for number, tables in pages.items():
            yield number, sorted(tables, key=lambda table: (table["bbox"][1], table["bbox"][0]))


def fix_currency(cells: list[dict]) -> int:
    """Docling sometimes reads "$ 73,252 | $ 81,784" as "$ 73,252 $ | 81,784". Put the sign back with its number."""
    moved = 0
    for cell in cells:
        if not re.search(r"[\d)%—–-] ?[$€£]$", cell["text"]):
            continue
        following = min((other for other in cells if other["row"] == cell["row"] and other["column"] > cell["column"]),
                        key=lambda other: other["column"], default=None)
        if following and re.match(r"[(\d—–-]", following["text"]):
            following["text"] = f"{cell['text'][-1]} {following['text']}"
            cell["text"] = cell["text"][:-1].rstrip()
            moved += 1
    return moved


def table_markup(spec: dict) -> str:
    """The spec's cells as an HTML table, with merged cells. A place without a cell becomes an empty one."""
    taken = {(row, column) for cell in spec["cells"] for row in range(cell["row"], cell["row"] + cell["row_span"])
             for column in range(cell["column"], cell["column"] + cell["column_span"])}
    empty = [{"row": row, "column": column, "row_span": 1, "column_span": 1, "header": False, "text": ""}
             for row in range(spec["rows"]) for column in range(spec["columns"]) if (row, column) not in taken]
    headers = {cell["row"] for cell in spec["cells"] if cell["header"]}
    rows: list[list[str]] = [[] for _ in range(spec["rows"])]
    for cell in sorted([*spec["cells"], *empty], key=lambda cell: (cell["row"], cell["column"])):
        tag = "th" if cell["row"] in headers else "td"
        rows[cell["row"]].append(f'<{tag} rowspan="{cell["row_span"]}" colspan="{cell["column_span"]}">{escape(cell["text"])}</{tag}>')
    return "<table>" + "".join(f"<tr>{''.join(row)}</tr>" for row in rows) + "</table>"


def heading_above(page: fitz.Page, bbox: list[float]) -> str:
    """The nearest bold or capital line in the 60 points above the table, for a name a person recognizes."""
    found = ""
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            if not bbox[1] - 60 <= line["bbox"][1] <= line["bbox"][3] <= bbox[1] + 2:
                continue
            text = " ".join("".join(span["text"] for span in line["spans"]).split())
            bold = any(span["flags"] & fitz.TEXT_FONT_BOLD for span in line["spans"])
            if (bold or text.isupper()) and len(text) > 3 and any(character.isalpha() for character in text) and not text.startswith("("):
                found = text
    return found[:120]


def check_spec(spec: dict, page: fitz.Page) -> list[dict]:
    x0, y0, x1, y1 = spec["bbox"]
    # Docling draws tight boxes. Two points more keeps the words on its edge.
    return check_table(table_markup(spec), read_source(page, fitz.Rect(x0 - 2, y0 - 2, x1 + 2, y1 + 2)))


def build(document: str) -> list[dict]:
    source, record = source_pdf(document), read_pdf(document)
    digest, folder, written = file_sha256(source), SPECS / document, []
    made_by = {"harness": "src/table_specs.py", "tool": "docling", "docling": record["docling"],
               "docling_json": docling_folder(document).relative_to(ROOT).as_posix(), "table_model": "accurate", "llm_calls": 0,
               **reference(read_tables)}
    with fitz.open(source) as pdf:
        for number, tables in read_tables(document):
            page = pdf[number - 1]
            for index, table in enumerate(tables, 1):
                moved = fix_currency(table["cells"])
                spec = {
                    "schema_version": 1, "id": f"page-{number:04}-table-{index}", "document": document, "page": number, "table": index,
                    "title": table.pop("caption") or heading_above(page, table["bbox"]),
                    "page_size": [round(page.rect.width, 1), round(page.rect.height, 1)], **table, "currency_signs_moved": moved,
                    "source": {"file": source.relative_to(ROOT).as_posix(), "sha256": digest},
                    "made_by": made_by, "made_at": now(),
                }
                spec["checks"] = check_spec(spec, page)
                write_json(folder / f"{spec['id']}.json", spec)
                written.append(spec)
    # A table that Docling no longer finds must not keep its old spec.
    for path in folder.glob("page-*.json"):
        if path.stem not in {spec["id"] for spec in written}:
            path.unlink()
    return written


def saved(document: str, page: int | None = None) -> list[dict]:
    pattern = "page-*.json" if page is None else f"page-{page:04}-table-*.json"
    return sorted((read_json(path) for path in (SPECS / document).glob(pattern)), key=lambda spec: (spec["page"], spec["table"]))


def check(document: str) -> list[dict]:
    """Check the saved specs again, for a changed PDF or changed checks."""
    source, specs = source_pdf(document), saved(document)
    digest = file_sha256(source)
    with fitz.open(source) as pdf:
        for spec in specs:
            if spec["source"]["sha256"] != digest:
                raise SystemExit(f"{document}: the PDF changed after {spec['id']} was made. Run build again.")
            checks = check_spec(spec, pdf[spec["page"] - 1])
            if checks != spec["checks"]:
                spec["checks"] = checks
                write_json(SPECS / document / f"{spec['id']}.json", spec)
    return specs


def failed(spec: dict) -> bool:
    return any(item["status"] == "failed" for item in spec["checks"])


def main() -> int:
    command, documents = (sys.argv[1] if len(sys.argv) > 1 else ""), sys.argv[2:] or list(DOCUMENTS)
    if command not in ("read", "build", "check") or not set(documents) <= set(DOCUMENTS):
        print(__doc__)
        return 2
    for document in documents:
        if command == "read":
            read_pdf(document, again=True)
        specs = (check if command == "check" else build)(document)
        print(f"{document}: {len(specs)} table specs, {sum(map(failed, specs))} to review", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
