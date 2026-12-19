"""Table bounding boxes from PyMuPDF and Docling, per-box review state, and the
DeepSeek-via-Nous "box -> HTML table" call used by the Box Review tab.

All boxes are integer [x1, y1, x2, y2] on the 0..1000 top-left canvas.
"""

from __future__ import annotations

import base64
import json
import os
import re
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pymupdf

from .preflight import norm_bbox_from_rect, render_page_png

NOUS_URL = "https://inference-api.nousresearch.com/v1/chat/completions"
DEFAULT_MODEL = "deepseek/deepseek-v4.1-flash"
VISION_MODEL = "deepseek/deepseek-v4-flash-vision-exp"

DEFAULT_SCHEMA = """{
  "columns": [],
  "header_rows": 1,
  "merged_cells": "Use colspan/rowspan only where the page visibly spans cells; otherwise one value per cell.",
  "empty_cells": "Keep empty cells as <td></td>; never drop a column.",
  "row_order": "Top to bottom, exactly as printed."
}"""

DEFAULT_PROMPT = """You are converting one table region of a PDF page into clean HTML.

Document: {{document}}
Page: {{page}}
Region (0-1000 canvas, [x1, y1, x2, y2]): {{bbox}}

Below is the text found inside the region, one visual line per row. "⇥" marks a wide horizontal gap
between words, which usually separates table columns.

<region_text>
{{text}}
</region_text>

Target table schema (follow it; the user may have edited it):
<schema>
{{schema}}
</schema>

Rules:
- Return ONE <table> element and nothing else: no markdown fences, no commentary.
- Use <thead> with <th> for header rows and <tbody> for data rows.
- Keep every cell's text exactly as written; do not summarise, correct, translate or invent text.
- Use rowspan/colspan only when the layout clearly requires it.
- If the region does not contain a table, return <table></table>."""


# ---------------------------------------------------------------- detectors
def _schema(columns: list[str], header_rows: int, num_rows: int, num_cols: int) -> dict[str, Any]:
    return {
        "columns": columns,
        "header_rows": header_rows,
        "num_data_rows": max(0, num_rows - header_rows),
        "num_cols": num_cols,
    }


def pymupdf_boxes(pdf: Path, pno: int) -> list[dict[str, Any]]:
    """[{bbox, schema}] from page.find_tables(); header comes from PyMuPDF's detected header row."""
    out = []
    with pymupdf.open(pdf) as doc:
        page = doc[pno - 1]
        for t in page.find_tables().tables:
            names = [str(n or "").strip() for n in (t.header.names if t.header else [])]
            external = bool(t.header and t.header.external)
            out.append(
                {
                    "bbox": norm_bbox_from_rect(pymupdf.Rect(t.bbox), page.rect),
                    "schema": _schema(names, 0 if external else 1, t.row_count, t.col_count),
                }
            )
    return out


class DoclingBoxes:
    """Runs Docling layout detection once per PDF in a background thread and caches the result."""

    def __init__(self, cache_dir: Path):
        self.cache_dir = cache_dir
        self._lock = threading.Lock()
        self._state: dict[str, str] = {}  # key -> running | error:<msg>

    def _cache_file(self, doc_id: str, sha256: str) -> Path:
        return self.cache_dir / "_docling" / f"{doc_id}-{sha256[:12]}-v2.json"

    def get(self, doc_id: str, sha256: str, pdf: Path, pno: int) -> dict[str, Any]:
        f = self._cache_file(doc_id, sha256)
        if f.is_file():
            pages = json.loads(f.read_text(encoding="utf-8"))
            return {"status": "ready", "boxes": pages.get(str(pno), [])}
        key = f"{doc_id}-{sha256[:12]}"
        with self._lock:
            state = self._state.get(key)
            if state is None:
                self._state[key] = "running"
                threading.Thread(target=self._run, args=(key, f, pdf), daemon=True).start()
                state = "running"
        if state.startswith("error:"):
            return {"status": "error", "error": state[6:], "boxes": []}
        return {"status": "running", "boxes": []}

    def retry(self, doc_id: str, sha256: str) -> None:
        with self._lock:
            self._state.pop(f"{doc_id}-{sha256[:12]}", None)

    def _run(self, key: str, out: Path, pdf: Path) -> None:
        try:
            from docling.datamodel.base_models import InputFormat
            from docling.datamodel.pipeline_options import PdfPipelineOptions
            from docling.document_converter import DocumentConverter, PdfFormatOption

            opts = PdfPipelineOptions(do_ocr=False, do_table_structure=True)
            conv = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)})
            d = conv.convert(str(pdf)).document
            pages: dict[str, list[dict[str, Any]]] = {}
            for t in d.tables:
                for prov in t.prov:
                    size = d.pages[prov.page_no].size
                    bb = prov.bbox.to_top_left_origin(size.height)
                    box = [
                        max(0, min(1000, round(v)))
                        for v in (
                            bb.l / size.width * 1000,
                            bb.t / size.height * 1000,
                            bb.r / size.width * 1000,
                            bb.b / size.height * 1000,
                        )
                    ]
                    cells = list(getattr(t.data, "table_cells", []) or [])
                    header_rows = (
                        max((c.end_row_offset_idx for c in cells if c.column_header), default=0) if cells else 0
                    )
                    names = [
                        (c.text or "").strip()
                        for c in sorted(
                            (c for c in cells if c.column_header and c.start_row_offset_idx == header_rows - 1),
                            key=lambda c: c.start_col_offset_idx,
                        )
                    ]
                    schema = _schema(names, header_rows, t.data.num_rows, t.data.num_cols)
                    pages.setdefault(str(prov.page_no), []).append({"bbox": box, "schema": schema})
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(pages), encoding="utf-8")
            with self._lock:
                self._state.pop(key, None)
        except Exception as exc:  # noqa: BLE001 - surfaced to the UI
            with self._lock:
                self._state[key] = f"error:{exc}"


# ------------------------------------------------------------- review store
class BoxReviewStore:
    """Per-document JSON: {pages: {"3": {"decisions": {"pymupdf-0": "approved"}, "custom": [..] | null}}}."""

    def __init__(self, root: Path):
        self.root = root
        self._lock = threading.Lock()

    def _file(self, doc_id: str) -> Path:
        return self.root / f"{doc_id}.json"

    def load(self, doc_id: str) -> dict[str, Any]:
        f = self._file(doc_id)
        return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {"pages": {}}

    def page(self, doc_id: str, pno: int) -> dict[str, Any]:
        return self.load(doc_id)["pages"].get(str(pno), {"decisions": {}, "custom": None})

    def update(self, doc_id: str, pno: int, *, box_id: str | None, status: str | None, custom: Any = "_") -> dict[str, Any]:
        with self._lock:
            data = self.load(doc_id)
            pg = data["pages"].setdefault(str(pno), {"decisions": {}, "custom": None})
            if box_id is not None:
                if status in ("approved", "deleted"):
                    pg["decisions"][box_id] = status
                elif status in ("pending", None):
                    pg["decisions"].pop(box_id, None)
                else:
                    raise ValueError(f"Unknown status: {status}")
            if custom != "_":
                if custom is not None:
                    custom = [int(v) for v in custom]
                    x1, y1, x2, y2 = custom
                    if not (0 <= x1 < x2 <= 1000 and 0 <= y1 < y2 <= 1000):
                        raise ValueError("Invalid bbox")
                pg["custom"] = custom
            self.root.mkdir(parents=True, exist_ok=True)
            tmp = self._file(doc_id).with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
            tmp.replace(self._file(doc_id))
            return pg


# --------------------------------------------------------------- LLM call
def region_text(pdf: Path, pno: int, bbox: list[int]) -> str:
    with pymupdf.open(pdf) as doc:
        page = doc[pno - 1]
        r = page.rect
        clip = pymupdf.Rect(
            r.x0 + bbox[0] / 1000 * r.width,
            r.y0 + bbox[1] / 1000 * r.height,
            r.x0 + bbox[2] / 1000 * r.width,
            r.y0 + bbox[3] / 1000 * r.height,
        )
        words = page.get_text("words", clip=clip)  # x0,y0,x1,y1,word,block,line,wno
    lines: list[list[tuple]] = []
    for w in sorted(words, key=lambda w: (round((w[1] + w[3]) / 2 / 3), w[0])):
        mid = (w[1] + w[3]) / 2
        if lines and abs(((lines[-1][0][1] + lines[-1][0][3]) / 2) - mid) <= 3:
            lines[-1].append(w)
        else:
            lines.append([w])
    out = []
    for ln in lines:
        ln.sort(key=lambda w: w[0])
        parts = [ln[0][4]]
        for prev, cur in zip(ln, ln[1:]):
            gap = cur[0] - prev[2]
            parts.append(" ⇥ " if gap > 12 else " ")
            parts.append(cur[4])
        out.append("".join(parts))
    return "\n".join(out)


def render_prompt(template: str, *, document: str, page: int, bbox: list[int], text: str, schema: str = "") -> str:
    values = {"document": document, "page": str(page), "bbox": json.dumps(bbox), "text": text, "schema": schema or DEFAULT_SCHEMA}
    return re.sub(r"\{\{(\w+)\}\}", lambda m: values.get(m.group(1), m.group(0)), template)


def nous_api_key() -> str:
    return os.getenv("NOUS_API_KEY") or os.getenv("NOUS_KEY") or ""


def table_html_from_llm(
    *, prompt: str, model: str, pdf: Path, pno: int, bbox: list[int], include_image: bool, timeout: int = 180
) -> str:
    key = nous_api_key()
    if not key:
        raise RuntimeError("NOUS_API_KEY is not set in the server environment")
    content: Any = prompt
    if include_image:
        with pymupdf.open(pdf) as doc:
            png, _, _, _ = render_page_png(doc[pno - 1], dpi=300, clip_norm_bbox=bbox, max_long_edge_px=2048)
        content = [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(png).decode()}},
        ]
    body = json.dumps(
        {"model": model, "temperature": 0, "messages": [{"role": "user", "content": content}]}
    ).encode()
    req = urllib.request.Request(
        NOUS_URL, data=body, headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Nous HTTP {exc.code}: {exc.read().decode(errors='replace')[:300]}") from None
    text = (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""
    if not text.strip():
        raise RuntimeError("Empty response from model")
    fence = re.search(r"```(?:html)?\s*(.*?)```", text, flags=re.S)
    return (fence.group(1) if fence else text).strip()
