"""FastAPI backend for reviewing, adjusting, and segmenting Docling PDF table bounding boxes."""

from __future__ import annotations

import hashlib
import html
import io
import json
import re
import subprocess
import threading
from collections import Counter
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
try:
    from .dental_procedures import COLUMNS as PROCEDURE_COLUMNS, NAME as PROCEDURES, doubtful, procedure_rows, read_procedures
    from .drawn_lines import drawn_tables, is_drawn
    from .life_events import COLUMNS as LIFE_EVENT_COLUMNS, NAME as LIFE_EVENTS, is_life_event, life_event_row
    from .side_headings import side_heading_boxes
    from .sources import source_of
    from .table_names import is_placeholder, make_unique, suggest
    from .text_lines import join, style_runs, styled_entries, text_of
    from .page_text import (
        BREAK, drop_repeats, errors_on, in_printed_order, list_mark, page_segments, restore_missing, use_printed_cells,
        use_printed_text, words_in,
    )
    from .reading_order import ORDER_VERSION, fix_contents, fix_side_headings, split_around, use_box_table
except ImportError:  # started from inside server/
    from dental_procedures import COLUMNS as PROCEDURE_COLUMNS, NAME as PROCEDURES, doubtful, procedure_rows, read_procedures
    from drawn_lines import drawn_tables, is_drawn
    from life_events import COLUMNS as LIFE_EVENT_COLUMNS, NAME as LIFE_EVENTS, is_life_event, life_event_row
    from side_headings import side_heading_boxes
    from sources import source_of
    from table_names import is_placeholder, make_unique, suggest
    from text_lines import join, style_runs, styled_entries, text_of
    from page_text import (
        BREAK, drop_repeats, errors_on, in_printed_order, list_mark, page_segments, restore_missing, use_printed_cells,
        use_printed_text, words_in,
    )
    from reading_order import ORDER_VERSION, fix_contents, fix_side_headings, split_around, use_box_table
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import BaseModel

ROOT_DIR = Path(__file__).resolve().parents[1]
ANNOTATIONS_DIR = ROOT_DIR / "annotations"
EXTRACTED_DIR = ROOT_DIR / "extracted"
ANNOTATIONS_DIR.mkdir(parents=True, exist_ok=True)
EXTRACTED_DIR.mkdir(parents=True, exist_ok=True)
DOCLING_CACHE_DIR = ROOT_DIR / "docling_cache"
DOCLING_CACHE_DIR.mkdir(parents=True, exist_ok=True)
PAGES_DIR = ROOT_DIR / "pages"  # one folder per PDF, one subfolder per page

# PDFium is not thread-safe. Share Docling's own lock so page rendering and conversion never overlap in it.
try:
    from docling.utils.locks import pypdfium2_lock as PDFIUM_LOCK
except ImportError:
    PDFIUM_LOCK = threading.Lock()
CONVERT_LOCK = threading.Lock()  # one Docling conversion at a time
JOBS_LOCK = threading.Lock()
SAVE_LOCK = threading.Lock()
CACHE_LOCK = threading.Lock()

SOURCE_FOLDERS: list[tuple[str, Path]] = [
    ("dental", Path("/Users/dc/geha/crawl_dir/runs/dental")),
    ("dental", Path("/Users/dc/geha/crawl_dir/raw/dental/fedvip")),
    ("fehb", Path("/Users/dc/geha/crawl_dir/raw/medical/fehb")),
    ("pshb", Path("/Users/dc/geha/crawl_dir/raw/medical/pshb")),
]

RUNS_ROOT = Path("/Users/dc/geha/crawl_dir/runs")

app = FastAPI(title="Docling Table BBox Reviewer API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

_CONVERTER = None
_CATALOG: dict[str, dict[str, Any]] = {}
_SHA_CACHE: dict[tuple[str, int, int], str] = {}
_JOBS: dict[str, dict[str, Any]] = {}
_BOX_TABLES: dict[tuple[str, int, float, float, float, float], dict[str, Any]] = {}
_SOURCES: dict[str, dict[str, Any]] = {}
_PROCEDURES: dict[tuple[str, float], Any] = {}


def _get_converter():
    global _CONVERTER
    if _CONVERTER is None:
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import PdfPipelineOptions
        from docling.document_converter import DocumentConverter, PdfFormatOption

        opts = PdfPipelineOptions(do_ocr=False, do_table_structure=True)
        _CONVERTER = DocumentConverter(
            format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)}
        )
    return _CONVERTER


def _display_label(pdf_path: Path) -> str:
    """Run artifacts are all named source.pdf, so name them by document, run and page."""
    try:
        parts = pdf_path.relative_to(RUNS_ROOT).parts
    except ValueError:
        return pdf_path.name
    # <family>/<document>/<run>/input/source.pdf or <family>/<document>/<run>/pages/page-NNN/source.pdf
    if len(parts) == 6 and parts[3] == "pages":
        return f"{parts[1]} / {parts[2]} / {parts[4]}"
    if len(parts) == 5 and parts[3] == "input":
        return f"{parts[1]} / {parts[2]} / full document"
    return "/".join(parts)


def _pdf_sha(pdf_path: Path) -> str:
    st = pdf_path.stat()
    key = (str(pdf_path), st.st_mtime_ns, st.st_size)
    if key not in _SHA_CACHE:
        _SHA_CACHE[key] = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
    return _SHA_CACHE[key]


def _find_docling_md(pdf_path: Path) -> Path | None:
    """Find the Docling Markdown generated from exactly this PDF (never by filename)."""
    if pdf_path.is_relative_to(RUNS_ROOT):
        # The PDF is itself a run artifact: use the Markdown from the same run.
        if pdf_path.parent.parent.name == "pages":
            md = pdf_path.parent / "page.md"
        else:
            md = pdf_path.parent.parent / "candidate" / "document.md"
        return md if md.exists() else None

    digest = _pdf_sha(pdf_path)
    matches: list[Path] = []
    for md in RUNS_ROOT.glob("*/*/*/candidate/document.md"):
        manifest = md.parents[1] / "run-manifest.json"
        try:
            source_sha = json.loads(manifest.read_text(encoding="utf-8")).get("source_sha256")
        except (OSError, ValueError):
            continue
        if source_sha == digest:
            matches.append(md)
    return max(matches, key=lambda p: p.stat().st_mtime, default=None)


def _discover_pdfs() -> dict[str, dict[str, Any]]:
    catalog: dict[str, dict[str, Any]] = {}
    seen_paths: set[str] = set()
    for folder_tag, root in SOURCE_FOLDERS:
        if not root.exists():
            continue
        for pdf_path in sorted(root.rglob("*.pdf")):
            rp = str(pdf_path.resolve())
            if rp in seen_paths:
                continue
            seen_paths.add(rp)
            pdf_id = hashlib.sha1(rp.encode()).hexdigest()[:12]
            ann_path = ANNOTATIONS_DIR / f"{pdf_id}.json"
            catalog[pdf_id] = {
                "id": pdf_id,
                "folder": folder_tag,
                "filename": pdf_path.name,
                "label": _display_label(Path(rp)),
                "path": rp,
                "has_annotations": ann_path.exists(),
            }
    return catalog


def _get_pdf_or_404(pdf_id: str) -> dict[str, Any]:
    # Page images are requested many at a time, so only rescan the folders for an unknown or moved PDF.
    global _CATALOG
    meta = _CATALOG.get(pdf_id)
    if meta is None or not Path(meta["path"]).exists():
        _CATALOG = _discover_pdfs()
        meta = _CATALOG.get(pdf_id)
    if meta is None:
        raise HTTPException(status_code=404, detail=f"PDF {pdf_id} not found")
    return meta


def _ann_path(pdf_id: str) -> Path:
    return ANNOTATIONS_DIR / f"{pdf_id}.json"


def _load_annotations(pdf_id: str) -> dict[str, Any]:
    p = _ann_path(pdf_id)
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return {"pdf_id": pdf_id, "pages": {}, "segments": []}


def _ann_version(pdf_id: str) -> str:
    """Changes whenever the saved boxes change, so a stale tab can't silently overwrite a newer save."""
    p = _ann_path(pdf_id)
    return hashlib.sha256(p.read_bytes()).hexdigest()[:16] if p.exists() else "none"


class SaveAnnotationsBody(BaseModel):
    base_version: str | None = None
    pages: dict[str, list[dict[str, Any]]]
    segments: list[dict[str, Any]] = []


def _page_sizes(pdf_path: str) -> list[tuple[float, float]]:
    with PDFIUM_LOCK:
        doc = pdfium.PdfDocument(pdf_path)
        try:
            return [doc[i].get_size() for i in range(len(doc))]
        finally:
            doc.close()


def _table_boxes(dl_doc: Any, page_sizes: list[tuple[float, float]]) -> dict[int, list[dict[str, Any]]]:
    """Docling table boxes per page, normalized to [0..1] with a top-left origin."""
    out: dict[int, list[dict[str, Any]]] = {}
    for tbl in dl_doc.tables:
        for prov in tbl.prov:
            page_num, bbox = prov.page_no, prov.bbox
            p_w, p_h = page_sizes[page_num - 1]
            if "BOTTOM" in str(bbox.coord_origin).upper():
                ys = ((p_h - bbox.t) / p_h, (p_h - bbox.b) / p_h)
            else:
                ys = (bbox.t / p_h, bbox.b / p_h)
            xs = (bbox.l / p_w, bbox.r / p_w)
            x0, x1 = (round(max(0.0, min(1.0, v)), 4) for v in sorted(xs))
            y0, y1 = (round(max(0.0, min(1.0, v)), 4) for v in sorted(ys))
            boxes = out.setdefault(page_num, [])
            idx = len(boxes) + 1
            boxes.append(
                {
                    "id": f"p{page_num}-t{idx}",
                    "page": page_num,
                    "x0": x0,
                    "y0": y0,
                    "x1": x1,
                    "y1": y1,
                    "label": f"Table {idx}",
                    "group_id": "",
                    "approved": False,
                    "source": "docling",
                }
            )
    return out


def _load_extract(sha: str) -> dict[str, Any]:
    """Extracts are cached by PDF contents, so the Markdown and boxes always belong to the PDF shown."""
    p = DOCLING_CACHE_DIR / f"{sha}.json"
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return {"source_sha256": sha, "page_count": 0, "pages": {}}


def _pages_dir(meta: dict[str, Any], sha: str) -> Path:
    """Folder holding this PDF's single-page files, named after the PDF."""
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", meta["label"].removesuffix(".pdf")).strip("-")
    folder = PAGES_DIR / name
    marker = folder / "manifest.json"
    if marker.exists() and json.loads(marker.read_text(encoding="utf-8")).get("source_sha256") != sha:
        folder = PAGES_DIR / f"{name}-{sha[:8]}"  # same name, different contents
    return folder


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _split_page(pdf_path: str, page_num: int, out: Path) -> None:
    """Save one page of the PDF as its own single-page PDF."""
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    with PDFIUM_LOCK:
        src = pdfium.PdfDocument(pdf_path)
        single = pdfium.PdfDocument.new()
        try:
            single.import_pages(src, pages=[page_num - 1])
            single.save(str(tmp))
        finally:
            single.close()
            src.close()
    tmp.replace(out)


def _looks_same(a: Path, b: Path) -> bool:
    """True if two single-page PDFs have the same text and render to the same pixels."""
    seen = []
    with PDFIUM_LOCK:
        for path in (a, b):
            pdf = pdfium.PdfDocument(str(path))
            try:
                textpage = pdf[0].get_textpage()
                text = textpage.get_text_range()
                textpage.close()
                image = pdf[0].render(scale=2).to_pil()
                seen.append((text, image.size, image.tobytes()))
            finally:
                pdf.close()
    return seen[0] == seen[1]


def _shrink_page(page_pdf: Path) -> None:
    """Split pages each embed complete fonts; keep only the characters used. Skipped if anything would change."""
    python = ROOT_DIR.parent / ".venv" / "bin" / "python"
    small = page_pdf.with_name("page.small.tmp")
    if not python.exists():
        return
    script = Path(__file__).with_name("shrink_pdf.py")
    try:
        subprocess.run([str(python), str(script), str(page_pdf), str(small)], check=True, capture_output=True, timeout=60)
        if small.stat().st_size < page_pdf.stat().st_size and _looks_same(page_pdf, small):
            small.replace(page_pdf)
    except (subprocess.SubprocessError, OSError, pdfium.PdfiumError) as exc:
        print(f"Kept the full-size {page_pdf}: {exc}")
    finally:
        small.unlink(missing_ok=True)


def _save_words(meta: dict[str, Any], sha: str) -> dict[str, Any]:
    """Store every page's printed words and lines beside it. Returns all pages, with their drawn tables."""
    pages = _run_reader({"pdf": meta["path"], "pages": True})
    for n, page in pages.items():
        folder = _pages_dir(meta, sha) / f"page-{int(n):03d}"
        _write_atomic(folder / "words.json", json.dumps(page["words"]))
        _write_atomic(folder / "rules.json", json.dumps(page["rules"]))
    return pages


def _saved_words(folder: Path) -> list[Any]:
    path = folder / "words.json"
    if not path.exists() or not (folder / "rules.json").exists():
        page = _run_reader({"pdf": str(folder / "page.pdf"), "pages": True})["1"]
        _write_atomic(path, json.dumps(page["words"]))
        _write_atomic(folder / "rules.json", json.dumps(page["rules"]))
    return json.loads(path.read_text(encoding="utf-8"))


def _html_lines(page_html: str) -> list[str]:
    """What a reader sees on a generated page, one entry per separate line of text."""
    body = page_html.split("<body>", 1)[1].replace('<p class="picture">[picture]</p>', "").replace("\n", " ")
    body = re.sub(r"</?(strong|em)>", "", body)
    lines = re.sub(r"<[^>]+>", "\n", body).split("\n")
    return [html.unescape(line).strip() for line in lines if line.strip()]


def _build_page(
    dl_doc: Any, page_pdf: Path, size: tuple[float, float], placed: list[dict[str, Any]],
    boxes: list[dict[str, Any]], title: str, attempt: int,
) -> tuple[Any, str, dict[str, list[str]]]:
    """One way of making the page: (document, HTML, errors against the PDF).

    1 uses Docling's structure with side headings paired to their text; 2 keeps Docling's own order;
    3 drops Docling's structure and follows the printed lines.
    """
    width, height = size
    segments = page_segments(_saved_words(page_pdf.parent))
    rules = json.loads((page_pdf.parent / "rules.json").read_text(encoding="utf-8"))
    area = lambda b: (b[0] * width, b[1] * height, b[2] * width, b[3] * height)  # noqa: E731
    areas = [area(t["box"]) for t in placed]
    if attempt == 3:
        tables = [{"area": area(t["box"]), "rows": [_texts(r) for r in t["rows"]]} for t in placed]
        dl_doc = in_printed_order(segments, tables, width, height)
    else:
        areas += [area([b[k] for k in ("x0", "y0", "x1", "y1")]) for b in boxes]
        with PDFIUM_LOCK:
            pdf = pdfium.PdfDocument(str(page_pdf))
            try:
                if placed:
                    split_around(dl_doc, 1, pdf[0], [tuple(t["box"]) for t in placed])
                for t in placed:
                    use_box_table(dl_doc, 1, pdf[0], tuple(t["box"]), [_texts(r) for r in t["rows"]])
                fix_contents(dl_doc, 1, pdf[0])
                if attempt == 1:
                    fix_side_headings(dl_doc, 1, pdf[0])
            finally:
                pdf.close()
        use_printed_text(dl_doc, segments, height)
        shown = lambda: "\n".join(_html_lines(_document_html(dl_doc, title, placed, rules, segments)))  # noqa: E731
        drop_repeats(dl_doc, segments, shown())
        restore_missing(dl_doc, segments, height, shown(), areas)
    page_html = _document_html(dl_doc, title, placed, rules, segments)
    errors = errors_on(_html_lines(page_html), segments, areas, width)
    in_area = lambda s: any(a[0] <= s["left"] <= a[2] and a[1] <= (s["top"] + s["bottom"]) / 2 <= a[3] for a in areas)  # noqa: E731
    marks = sum(1 for s in segments if s.get("mark") and len(s["words"]) > 1 and not in_area(s))
    shown_marks = re.sub(r"<table.*?</table>", "", page_html, flags=re.S).count("<li>")
    if marks != shown_marks:
        errors["misplaced"].append(f"{marks} list items printed, {shown_marks} shown")
    return dl_doc, page_html, errors


def _extract_page(meta: dict[str, Any], sha: str, page_num: int, reuse: bool = False) -> None:
    """Split out one page, run Docling on that single-page PDF, and store the result.

    With `reuse`, Docling's saved output is cleaned up again instead of converting the page again.
    """
    from docling_core.types.doc.document import DoclingDocument

    folder = _pages_dir(meta, sha) / f"page-{page_num:03d}"
    page_pdf, saved = folder / "page.pdf", folder / "docling.json"
    reuse = reuse and page_pdf.exists() and saved.exists()
    if reuse:
        dl_doc = DoclingDocument.model_validate_json(saved.read_text(encoding="utf-8"))
    else:
        _split_page(meta["path"], page_num, page_pdf)
        with CONVERT_LOCK:
            dl_doc = _get_converter().convert(str(page_pdf)).document
        if 1 not in dl_doc.pages:
            raise RuntimeError(f"Docling could not convert page {page_num}")
        _write_atomic(saved, dl_doc.model_dump_json())  # Docling's untouched output

    page_sizes = _page_sizes(str(page_pdf))
    # The single-page file always calls itself page 1; relabel with the real page number.
    boxes = [
        {**b, "id": b["id"].replace("p1-", f"p{page_num}-", 1), "page": page_num}
        for b in _table_boxes(dl_doc, page_sizes).get(1, [])
    ]
    box_tables = folder / "box-tables.json"
    placed = json.loads(box_tables.read_text(encoding="utf-8")) if box_tables.exists() else []
    title = f"{meta['label'].removesuffix('.pdf')}, page {page_num}"
    # Build, compare with the PDF, and try the next way only if something is wrong. Docling is never run again.
    best = None
    for attempt in (1, 2, 3):
        built = _build_page(dl_doc.model_copy(deep=True), page_pdf, page_sizes[0], placed, boxes, title, attempt)
        wrong = sum(map(len, built[2].values()))
        if best is None or wrong < best[0]:
            best = (wrong, attempt, built)
        if wrong == 0:
            break
    _, used, (dl_doc, page_html, check) = best
    check = {**check, "attempt": used}
    # Docling leaves out text it found inside pictures unless asked, which can be most of a page.
    markdown = dl_doc.export_to_markdown(traverse_pictures=True)
    _write_atomic(folder / "page.md", markdown)
    _write_atomic(folder / "page.html", page_html)
    _write_atomic(folder / "check.json", json.dumps(check, indent=2))
    _write_atomic(folder / "tables.json", json.dumps(boxes, indent=2))
    if not reuse:
        _shrink_page(page_pdf)

    with CACHE_LOCK:
        data = _load_extract(sha)
        data["pages"][str(page_num)] = {
            "markdown": markdown,
            "boxes": boxes,
            "check": check,
            "split": True,
            "order_version": ORDER_VERSION,
        }
        _write_atomic(DOCLING_CACHE_DIR / f"{sha}.json", json.dumps(data))


def _page_is_current(entry: dict[str, Any] | None) -> bool:
    return bool(entry and entry.get("split") and entry.get("order_version") == ORDER_VERSION)


def _run_extract(sha: str, meta: dict[str, Any]) -> None:
    """Split the PDF and extract it page by page. Finished pages are skipped, so a stopped run resumes."""
    job = _JOBS[sha]
    try:
        page_count = len(_page_sizes(meta["path"]))
        with CACHE_LOCK:
            data = _load_extract(sha)
            data["page_count"] = page_count
            _write_atomic(DOCLING_CACHE_DIR / f"{sha}.json", json.dumps(data))
        folder = _pages_dir(meta, sha)
        manifest = {
            "source": meta["path"],
            "source_sha256": sha,
            "page_count": page_count,
            "files": {
                "page.pdf": "the single page",
                "page.md": "Docling Markdown with heading and contents fixes",
                "tables.json": "Docling table boxes, 0-1 from the top-left",
                "docling.json": "Docling's raw output",
            },
        }
        _write_atomic(folder / "manifest.json", json.dumps(manifest, indent=2))
        _save_words(meta, sha)
        failed: list[str] = []
        for n in range(1, page_count + 1):
            if not _page_is_current(data["pages"].get(str(n))):
                try:
                    _extract_page(meta, sha, n, reuse=True)
                except Exception as exc:  # keep going; one bad page shouldn't stop the rest
                    failed.append(f"page {n} ({type(exc).__name__}: {exc})")
            job["done"] = n
        with CACHE_LOCK:
            data = _load_extract(sha)
            data["order_version"] = ORDER_VERSION
            _write_atomic(DOCLING_CACHE_DIR / f"{sha}.json", json.dumps(data))
        _apply_boxes(meta, sha)
        job["error"] = f"Could not extract {'; '.join(failed)}" if failed else None
    except Exception as exc:  # reported in the UI
        job["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        job["running"] = False


def _extract_state(meta: dict[str, Any]) -> dict[str, Any]:
    sha = _pdf_sha(Path(meta["path"]))
    job = _JOBS.get(sha, {})
    running = bool(job.get("running"))
    data = _load_extract(sha)
    pages = data["pages"]
    done = len(pages)
    if running:
        status = "running"
    elif job.get("error"):
        status = "error"
    elif done and done < data["page_count"]:
        status = "partial"
    elif done and data.get("order_version") != ORDER_VERSION:
        status = "outdated"
    else:
        status = "done" if done else "none"
    return {
        "status": status,
        "error": job.get("error"),
        "done_pages": done,
        "progress": job.get("done", 0) if running else done,
        "split_pages": sum(1 for p in pages.values() if p.get("split")),
        "pages": pages,
    }


@app.get("/api/pdfs")
def list_pdfs() -> dict[str, Any]:
    items = sorted(_discover_pdfs().values(), key=lambda x: (x["folder"], x["filename"], x["label"]))
    return {"pdfs": items}


@app.get("/api/pdfs/{pdf_id}/info")
def get_pdf_info(pdf_id: str) -> dict[str, Any]:
    meta = _get_pdf_or_404(pdf_id)
    page_sizes = _page_sizes(meta["path"])
    with SAVE_LOCK:
        ann = _load_annotations(pdf_id)
        version = _ann_version(pdf_id)
    return {
        **meta,
        "page_count": len(page_sizes),
        "page_sizes": page_sizes,
        "annotations": ann,
        "annotations_version": version,
    }


@app.get("/api/pdfs/{pdf_id}/page/{page_num}/image")
def render_page_image(pdf_id: str, page_num: int, scale: float = 1.6) -> Response:
    meta = _get_pdf_or_404(pdf_id)
    scale = max(0.5, min(4.0, scale))
    with PDFIUM_LOCK:
        doc = pdfium.PdfDocument(meta["path"])
        try:
            if page_num < 1 or page_num > len(doc):
                raise HTTPException(status_code=400, detail="Page out of range")
            pil_img = doc[page_num - 1].render(scale=scale).to_pil().copy()
        finally:
            doc.close()
    buf = io.BytesIO()
    pil_img.save(buf, format="PNG")
    return Response(content=buf.getvalue(), media_type="image/png", headers={"Cache-Control": "private, max-age=300"})


@app.post("/api/pdfs/{pdf_id}/page/{page_num}/detect")
def detect_page_tables(pdf_id: str, page_num: int) -> dict[str, Any]:
    """Run Docling on a single page and return normalized [0..1] top-left table bounding boxes."""
    meta = _get_pdf_or_404(pdf_id)
    page_sizes = _page_sizes(meta["path"])
    if page_num < 1 or page_num > len(page_sizes):
        raise HTTPException(status_code=400, detail="Page out of range")
    with CONVERT_LOCK:
        conv = _get_converter().convert(meta["path"], page_range=(page_num, page_num))
    boxes = _table_boxes(conv.document, page_sizes).get(page_num, [])

    # Not written to disk here: saved, hand-adjusted boxes only change when the user presses Save.
    return {"page": page_num, "boxes": boxes}


class FitBoxesBody(BaseModel):
    boxes: list[dict[str, Any]]


def _page_words(page: Any) -> list[tuple[float, float, float, float]]:
    """Word rectangles as (left, top, right, bottom) in points from the page's top-left."""
    height = page.get_height()
    textpage = page.get_textpage()
    text_chars = textpage.count_chars()
    words: list[tuple[float, float, float, float]] = []
    cur: tuple[float, float, float, float] | None = None
    for i in range(text_chars):
        left, bottom, right, top = textpage.get_charbox(i)
        if right <= left or top <= bottom or not textpage.get_text_range(i, 1).strip():
            if cur:
                words.append(cur)
            cur = None
            continue
        box = (left, height - top, right, height - bottom)
        # A new line or a wide gap also ends a word.
        if cur and (box[0] - cur[2] > 4 or box[0] < cur[0] or box[1] > cur[3] + 2 or box[3] < cur[1] - 2):
            words.append(cur)
            cur = None
        cur = box if cur is None else (min(cur[0], box[0]), min(cur[1], box[1]), max(cur[2], box[2]), max(cur[3], box[3]))
    if cur:
        words.append(cur)
    textpage.close()
    return words


@app.post("/api/pdfs/{pdf_id}/fit")
def fit_boxes_to_text(pdf_id: str, body: FitBoxesBody) -> dict[str, Any]:
    """Grow boxes just enough that no edge cuts through a word. Boxes are never shrunk."""
    meta = _get_pdf_or_404(pdf_id)
    near, pad = 3.0, 2.0  # points
    fitted: list[dict[str, Any]] = []
    with PDFIUM_LOCK:
        doc = pdfium.PdfDocument(meta["path"])
        try:
            words_by_page: dict[int, list[tuple[float, float, float, float]]] = {}
            for box in body.boxes:
                n = int(box["page"])
                if n < 1 or n > len(doc):
                    raise HTTPException(status_code=400, detail="Page out of range")
                page = doc[n - 1]
                w, h = page.get_size()
                if n not in words_by_page:
                    words_by_page[n] = _page_words(page)
                x0, y0, x1, y1 = box["x0"] * w, box["y0"] * h, box["x1"] * w, box["y1"] * h
                nx0, ny0, nx1, ny1 = x0, y0, x1, y1
                for wl, wt, wr, wb in words_by_page[n]:
                    in_rows = min(wb, y1) - max(wt, y0) >= 0.25 * (wb - wt)
                    if in_rows and wr > x0 - near and wl < x1 + near:
                        if wl < x0:
                            nx0 = min(nx0, wl - pad)
                        if wt < y0:
                            ny0 = min(ny0, wt - pad)
                        if wr > x1:
                            nx1 = max(nx1, wr + pad)
                        if wb > y1:
                            ny1 = max(ny1, wb + pad)
                fitted.append(
                    {
                        **box,
                        "x0": box["x0"] if nx0 == x0 else round(max(0.0, nx0 / w), 4),
                        "y0": box["y0"] if ny0 == y0 else round(max(0.0, ny0 / h), 4),
                        "x1": box["x1"] if nx1 == x1 else round(min(1.0, nx1 / w), 4),
                        "y1": box["y1"] if ny1 == y1 else round(min(1.0, ny1 / h), 4),
                    }
                )
        finally:
            doc.close()
    return {"boxes": fitted}


@app.get("/api/pdfs/{pdf_id}/docling")
def get_docling_extract(pdf_id: str) -> dict[str, Any]:
    return _extract_state(_get_pdf_or_404(pdf_id))


@app.post("/api/pdfs/{pdf_id}/docling")
def start_docling_extract(pdf_id: str) -> dict[str, Any]:
    """Run Docling over the whole PDF in the background; poll the GET endpoint for progress."""
    meta = _get_pdf_or_404(pdf_id)
    sha = _pdf_sha(Path(meta["path"]))
    with JOBS_LOCK:
        if not _JOBS.get(sha, {}).get("running"):
            _JOBS[sha] = {"running": True, "error": None, "done": 0}
            threading.Thread(target=_run_extract, args=(sha, meta), daemon=True).start()
    return _extract_state(meta)


@app.post("/api/pdfs/{pdf_id}/pages/{page_num}/docling")
def rerun_docling_page(pdf_id: str, page_num: int) -> dict[str, Any]:
    """Run Docling again on one single-page PDF."""
    meta = _get_pdf_or_404(pdf_id)
    sha = _pdf_sha(Path(meta["path"]))
    if _JOBS.get(sha, {}).get("running"):
        raise HTTPException(status_code=409, detail="The whole PDF is being extracted")
    page_count = len(_page_sizes(meta["path"]))
    if page_num < 1 or page_num > page_count:
        raise HTTPException(status_code=400, detail="Page out of range")
    with CACHE_LOCK:
        data = _load_extract(sha)
        if data["page_count"] != page_count:
            data["page_count"] = page_count
            _write_atomic(DOCLING_CACHE_DIR / f"{sha}.json", json.dumps(data))
    _extract_page(meta, sha, page_num)
    return _extract_state(meta)


@app.get("/api/pdfs/{pdf_id}/pages/{page_num}/{name}")
def get_page_file(pdf_id: str, page_num: int, name: str) -> FileResponse:
    """Open a page's own PDF or Markdown file."""
    types = {
        "page.pdf": "application/pdf",
        "page.md": "text/markdown; charset=utf-8",
        "page.html": "text/html; charset=utf-8",
    }
    if name not in types:
        raise HTTPException(status_code=404, detail="Unknown file")
    meta = _get_pdf_or_404(pdf_id)
    sha = _pdf_sha(Path(meta["path"]))
    path = _pages_dir(meta, sha) / f"page-{page_num:03d}" / name
    if name == "page.html" and not path.exists() and path.with_name("docling.json").exists():
        _extract_page(meta, sha, page_num, reuse=True)  # extracted before page HTML existed
    if not path.exists():
        raise HTTPException(status_code=404, detail="This page has not been extracted yet")
    return FileResponse(path, media_type=types[name], headers={"Cache-Control": "no-cache"})


@app.get("/api/pdfs/{pdf_id}/questions")
def get_sample_questions(pdf_id: str) -> dict[str, Any]:
    """Each brochure heading's sample questions, as written by brochure_chunks.py. Empty if that hasn't been run."""
    meta = _get_pdf_or_404(pdf_id)
    path = EXTRACTED_DIR / _pages_dir(meta, _pdf_sha(Path(meta["path"]))).name / "chunks.json"
    return {"headings": json.loads(path.read_text(encoding="utf-8")) if path.exists() else []}


@app.get("/api/pdfs/{pdf_id}/pages.html")
def get_all_pages_html(pdf_id: str) -> HTMLResponse:
    """The saved page.html files, one after the other, for reading alongside the PDF."""
    meta = _get_pdf_or_404(pdf_id)
    root = _pages_dir(meta, _pdf_sha(Path(meta["path"])))
    articles = []
    for n in range(1, len(_page_sizes(meta["path"])) + 1):
        path = root / f"page-{n:03d}" / "page.html"
        saved = re.search(r"<body>\n(.*)\n</body>", path.read_text(encoding="utf-8"), re.S) if path.exists() else None
        body = saved[1] if saved else '<p class="number">Not extracted yet</p>'
        articles.append(f'<article data-page="{n}">\n<p class="number">Page {n}</p>\n{body}\n</article>')
    # Sizes follow the root font size, so the app can zoom by changing one number.
    css = re.sub(r"(\d+)px", lambda m: f"{int(m[1]) / 15:.3f}rem" if int(m[1]) > 1 else m[0], _PAGE_CSS)
    css = css.replace("body {", "article {", 1).replace("max-width: 54.667rem; ", "")
    css = "html { font-size: 15px; }\nbody { margin: 0; }\n" + css + (
        "\narticle { border-bottom: 1px solid #94a3b8; overflow-wrap: break-word; }"
        "\n.number { font: 600 0.8rem system-ui, sans-serif; color: #64748b; }"
    )
    return HTMLResponse(_html_page(Path(meta["filename"]).stem, "\n".join(articles), css), headers={"Cache-Control": "no-cache"})


@app.put("/api/pdfs/{pdf_id}/annotations")
def save_annotations(pdf_id: str, body: SaveAnnotationsBody) -> dict[str, Any]:
    _get_pdf_or_404(pdf_id)
    payload = {"pdf_id": pdf_id, "pages": body.pages, "segments": body.segments}
    with SAVE_LOCK:
        current = _ann_version(pdf_id)
        if body.base_version is not None and body.base_version != current:
            raise HTTPException(status_code=409, detail={"message": "Saved elsewhere", "version": current})
        tmp = _ann_path(pdf_id).with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(_ann_path(pdf_id))
        version = _ann_version(pdf_id)
    return {"ok": True, "saved_pages": len(body.pages), "segments": len(body.segments), "version": version}


@app.get("/api/pdfs/{pdf_id}/docling-md")
def get_pdf_docling_md(pdf_id: str) -> Response:
    """Return the Docling Markdown generated from this exact PDF."""
    meta = _get_pdf_or_404(pdf_id)
    md_path = _find_docling_md(Path(meta["path"]))
    if md_path is not None:
        return Response(
            content=md_path.read_text(encoding="utf-8", errors="replace"),
            media_type="text/markdown; charset=utf-8",
        )

    extract = _extract_state(meta)
    if extract["status"] == "done":
        pages = sorted(extract["pages"].items(), key=lambda kv: int(kv[0]))
        return Response(
            content="\n\n".join(f"<!-- page {n} -->\n\n{p['markdown']}" for n, p in pages),
            media_type="text/markdown; charset=utf-8",
        )

    text = f"# Docling Markdown — {meta['label']}\n\n_No Docling Markdown found for this PDF yet._\n"
    return Response(content=text, media_type="text/markdown; charset=utf-8")


def _looks_like_header(row: list[dict[str, Any] | None]) -> bool:
    """Column names are short and complete; a label beside a paragraph is a row of data."""
    texts = [c["text"].strip() for c in row if c]
    return len(row) > 1 and bool(texts) and all(t and len(t.split()) <= 12 and not t.endswith(".") for t in texts)


def _texts(row: list[dict[str, Any] | None]) -> list[str]:
    return [c["text"] if c else "" for c in row]


def _styled(runs: list[Any], heading: bool = False) -> str:
    """(text, bold, italic) parts as HTML."""
    out = ""
    for part, bold, italic in runs:
        body = html.escape(part, quote=False).replace(BREAK, "<br>").replace("\n", "<br>")
        body = f"<em>{body}</em>" if italic and part.strip() else body
        out += f"<strong>{body}</strong>" if bold and not heading and part.strip() else body
    return out


def _nested(parts: list[Any]) -> str:
    """Join rendered parts, turning printed list items into lists nested by their indent."""
    out, open_at = [], []

    def close(to: float) -> None:
        while open_at and open_at[-1] > to:
            open_at.pop()
            out.append("</li>\n</ul>")

    for part in parts:
        if isinstance(part, str):
            close(-1)
            out.append(part)
            continue
        left, mark, body = part
        close(left + 3)
        if open_at and abs(open_at[-1] - left) <= 3:
            out.append(f"</li>\n<li>{body}")
        else:
            open_at.append(left)
            kind = ' class="dash"' if mark == "-" else ""
            out.append(f"<ul{kind}>\n<li>{body}")
    close(-1)
    return "\n".join(out)


def _cell_html(cell: dict[str, Any], heading: bool) -> str:
    entries = cell.get("entries")
    if not entries:
        return _styled([(cell["text"], False, False)])
    lines = [(left, mark, _styled(runs, heading)) for left, mark, runs in entries]
    if not any(mark for _, mark, _ in lines):
        return "<br>".join(body for *_, body in lines)
    return _nested([(left, mark, body) if mark else f"<p>{body}</p>" for left, mark, body in lines])


def _table_html(rows: list[list[dict[str, Any] | None]], has_header: bool) -> str:
    def cells(row: list[dict[str, Any] | None], tag: str) -> str:
        out = []
        for c in filter(None, row):
            spans = "".join(f' {k}="{c[k]}"' for k in ("colspan", "rowspan") if c[k] > 1)
            name = "th" if c.get("header") else tag
            out.append(f"<{name}{spans}>{_cell_html(c, name == 'th')}</{name}>")
        return f"<tr>{''.join(out)}</tr>"

    head = f"<thead>\n{cells(rows[0], 'th')}\n</thead>\n" if has_header else ""
    body = "\n".join(cells(r, "td") for r in rows[1 if has_header else 0 :])
    return f"<table>\n{head}<tbody>\n{body}\n</tbody>\n</table>"


_TABLE_CSS = """body { font: 14px/1.5 -apple-system, "Segoe UI", Roboto, sans-serif; color: #1e293b; background: #fff; margin: 12px; }
h2 { font-size: 15px; margin: 0 0 8px; }
section { margin-bottom: 28px; }
table { border-collapse: collapse; }
th, td { border: 1px solid #94a3b8; padding: 5px 8px; text-align: left; vertical-align: top; }
th { background: #e2e8f0; }
.note { color: #64748b; }
.warning { color: #9a3412; }"""


def _html_page(title: str, body: str, css: str = _TABLE_CSS, tags: dict[str, Any] | None = None) -> str:
    meta_tags = "".join(
        f'<meta name="{k}" content="{html.escape(str(v))}">\n' for k, v in (tags or {}).items() if v is not None
    )
    return (
        f'<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<title>{html.escape(title)}</title>\n{meta_tags}'
        f"<style>\n{css}\n</style>\n</head>\n<body>\n{body}\n</body>\n</html>\n"
    )


_PAGE_CSS = """body { font: 15px/1.45 "Times New Roman", Times, serif; color: #000; background: #fff; max-width: 820px; margin: 0 auto; padding: 32px 40px; }
h1, h2 { line-height: 1.25; margin: 1em 0 0.4em; }
h1 { font-size: 20px; text-align: center; border-top: 1px solid #000; border-bottom: 1px solid #000; padding: 4px 0; }
h2 { font-size: 16px; }
p, ul { margin: 0 0 0.8em; }
.line { margin-bottom: 0; }
table { border-collapse: collapse; margin: 0 0 1.1em; }
th, td { border: 1px solid #94a3b8; padding: 4px 10px; text-align: left; vertical-align: top; }
th { background: #e2e8f0; }
ul ul { margin-bottom: 0; }
td ul, td p { margin: 0; }
td ul { padding-left: 1.2em; }
ul.dash { list-style-type: "-  "; }
.plain td, .plain th { border: 0; background: none; padding: 1px 16px 1px 0; }
.picture { color: #64748b; }
header, footer { display: flex; justify-content: space-between; gap: 24px; font-size: 13px; }
header { margin-bottom: 16px; }
footer { margin-top: 32px; }"""


def _grid(table: Any) -> list[list[dict[str, Any] | None]]:
    """A Docling table as rows of cells, with null where a merged cell covers the position."""
    rows: list[list[dict[str, Any] | None]] = [[None] * table.data.num_cols for _ in range(table.data.num_rows)]
    for cell in table.data.table_cells:
        rows[cell.start_row_offset_idx][cell.start_col_offset_idx] = {
            "text": cell.text, "colspan": cell.col_span, "rowspan": cell.row_span
        }
    return rows


def _document_html(dl_doc: Any, title: str, placed: list[dict[str, Any]], rules: list[Any], segments: list[Any]) -> str:
    """The whole page as HTML: headings, paragraphs, lists and tables in reading order, then the footer."""
    size = dl_doc.pages[1].size
    text = lambda s: html.escape(s, quote=False)  # noqa: E731

    def table_html(table: Any) -> str:
        b = table.prov[0].bbox.to_top_left_origin(size.height)
        area = (b.l / size.width, b.t / size.height, b.r / size.width, b.b / size.height)
        for t in placed:  # the reviewed version keeps line breaks, merged cells and headers
            if all(abs(x - y) < 0.002 for x, y in zip(area, t["box"])):
                shown = _table_html(t["rows"], t["has_header"])
                break
        else:
            rows = _grid(table)
            held = []
            for cell in table.data.table_cells:
                if cell.bbox:
                    c = cell.bbox.to_top_left_origin(size.height)
                    if words := words_in(segments, (c.l, c.t, c.r, c.b)):
                        held.append((cell, words))
            for cell, words in held:
                right = max(w[2] for o, ws in held if o.start_col_offset_idx == cell.start_col_offset_idx and o.col_span == cell.col_span for w in ws)
                if "".join(text_of(words, right).split()) == "".join(cell.text.split()):
                    rows[cell.start_row_offset_idx][cell.start_col_offset_idx]["entries"] = styled_entries(words, right)
            shown = _table_html(rows, len(rows) > 1 and _looks_like_header(rows[0]))
        # Show a grid only where the PDF draws one.
        return shown if is_drawn(rules, (b.l, b.t, b.r, b.b)) else shown.replace("<table>", '<table class="plain">', 1)

    def in_footer(node: Any) -> bool:
        """Running footer text; Docling sometimes files the printed page number under the body."""
        if node.label.value == "page_footer":
            return bool(node.prov)
        number = getattr(node, "text", "").strip().isdigit() and bool(getattr(node, "prov", None))
        return number and node.prov[0].bbox.to_top_left_origin(size.height).t > 0.92 * size.height

    def rect_of(node: Any) -> Any:
        r = [p.bbox.to_top_left_origin(size.height) for p in getattr(node, "prov", None) or []]
        return (min(b.l for b in r), min(b.t for b in r), max(b.r for b in r), max(b.b for b in r)) if r else None

    def styled(node: Any) -> str:
        rect = rect_of(node)
        return _styled(style_runs(node.text, words_in(segments, rect)) if rect else [(node.text, False, False)])

    def render_all(nodes: Any) -> str:
        return _nested([p for n in nodes for p in parts_of(n)])

    def parts_of(node: Any) -> list[Any]:
        if node.content_layer.value != "body" or in_footer(node):
            return []
        children = [c.resolve(dl_doc) for c in node.children]
        if node.label.value == "list":
            return [p for c in children for p in parts_of(c)]
        rect = rect_of(node) if getattr(node, "text", "") else None
        found = list_mark(segments, rect) if rect else None
        if found:
            return [(*found, styled(node)), *(p for c in children for p in parts_of(c))]
        return [shown] if (shown := render(node)) else []

    def render(node: Any) -> str:
        label = node.label.value
        inner = render_all([c.resolve(dl_doc) for c in node.children])
        if label == "table" or label == "document_index":
            return table_html(node)
        if label == "picture":
            return inner or '<p class="picture">[picture]</p>'
        if label == "list_item":
            mark = (node.marker or "").strip()
            marker = f"{text(mark)} " if mark and re.search(r"\w", mark) else ""
            return f'<p class="line">{marker}{styled(node)}</p>{inner}'
        if label == "title" or (label == "section_header" and centered(node)):
            return f"<h1>{text(node.text)}</h1>"
        if label == "section_header":
            return f"<h2>{text(node.text)}</h2>"
        own = getattr(node, "text", "")
        kind = ' class="line"' if close_to_next(node) else ""
        return (f"<p{kind}>{styled(node)}</p>" if own else "") + inner

    def close_to_next(node: Any) -> bool:
        """Printed directly above the next text, with no blank space between."""
        after = following.get(node.self_ref)
        if not after or not getattr(node, "prov", None):
            return False
        a, b = (n.prov[0].bbox.to_top_left_origin(size.height) for n in (node, after))
        return abs(a.l - b.l) <= 3 and -3 < b.t - a.b < 4

    printed = [n for n, _ in dl_doc.iterate_items() if getattr(n, "prov", None)]
    following = {n.self_ref: after for n, after in zip(printed, printed[1:])}

    def centered(node: Any) -> bool:
        b = node.prov[0].bbox
        return b.l > 0.2 * size.width and abs((b.l + b.r) / 2 - size.width / 2) < 0.02 * size.width

    body = render_all([c.resolve(dl_doc) for c in dl_doc.body.children])
    header = [t for t in dl_doc.texts if t.label.value == "page_header" and t.prov]
    if header:
        body = "<header>" + "".join(f"<span>{text(t.text)}</span>" for t in header) + "</header>\n" + body
    footer = [t for t in dl_doc.texts if in_footer(t)]
    footer.sort(key=lambda t: t.prov[0].bbox.l)
    if footer:
        body += "\n<footer>" + "".join(f"<span>{text(t.text)}</span>" for t in footer) + "</footer>"
    return _html_page(title, body, _PAGE_CSS)


def _docling_rows(meta: dict[str, Any], sha: str, box: dict[str, Any]) -> list[list[dict[str, Any] | None]] | None:
    """Docling's own rows for a box that still covers one of its tables."""
    from docling_core.types.doc.document import DoclingDocument

    saved = _pages_dir(meta, sha) / f"page-{box['page']:03d}" / "docling.json"
    if box.get("source") != "docling" or not saved.exists():
        return None
    dl_doc = DoclingDocument.model_validate_json(saved.read_text(encoding="utf-8"))
    for table in dl_doc.tables:
        size = dl_doc.pages[1].size
        b = table.prov[0].bbox.to_top_left_origin(size.height)
        x0, y0, x1, y1 = b.l / size.width, b.t / size.height, b.r / size.width, b.b / size.height
        overlap = max(0.0, min(x1, box["x1"]) - max(x0, box["x0"])) * max(0.0, min(y1, box["y1"]) - max(y0, box["y0"]))
        union = (x1 - x0) * (y1 - y0) + (box["x1"] - box["x0"]) * (box["y1"] - box["y0"]) - overlap
        if union and overlap / union > 0.8:
            use_printed_cells(dl_doc, page_segments(_saved_words(saved.parent)), size.height)
            return _grid(table)
    return None


def _run_reader(request: dict[str, Any]) -> dict[str, Any]:
    """Run box_tables.py in the repo's main environment, which has PyMuPDF."""
    python = ROOT_DIR.parent / ".venv" / "bin" / "python"
    done = subprocess.run(
        [str(python), str(Path(__file__).with_name("box_tables.py"))],
        input=json.dumps(request), capture_output=True, text=True, timeout=120,
    )
    if done.returncode:
        raise HTTPException(status_code=500, detail=f"Could not read the tables: {done.stderr.strip()[-300:]}")
    return json.loads(done.stdout)


def _name_tables(meta: dict[str, Any], sha: str, tables: list[dict[str, Any]], boxes: list[dict[str, Any]]) -> None:
    """Give each table still called "Manual Table 3" a name from its content, so no output carries a placeholder."""
    unnamed = [t for t in tables if is_placeholder(t["label"])]
    if not unnamed:
        return
    root, sizes, cache = _pages_dir(meta, sha), _page_sizes(meta["path"]), {}
    by_id = {b["id"]: b for b in boxes}

    def printed(n: int) -> list[dict[str, Any]]:
        if n not in cache:
            folder = root / f"page-{n:03d}"
            cache[n] = page_segments(_saved_words(folder)) if (folder / "page.pdf").exists() else []
        return cache[n]

    names = [
        (suggest({**t, "x0": by_id[t["id"]]["x0"], "x1": by_id[t["id"]]["x1"]}, printed, sizes[t["page"] - 1]), t["page"])
        for t in unnamed
    ]
    taken = {b["label"] for b in boxes if not is_placeholder(b.get("label"))}
    for table, name in zip(unnamed, make_unique(names, taken)):
        table["label"] = name


def _read_box_tables(meta: dict[str, Any], sha: str, boxes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The table inside each box, in page order: contents entries, ruled lines, "label: value" lines,
    Docling's rows, then white space."""
    tokens = lambda s: Counter(re.findall(r"[^\W_]+", s.lower()))  # noqa: E731
    key = lambda b: (sha, b["page"], b["x0"], b["y0"], b["x1"], b["y1"])  # noqa: E731
    missing = [b for b in boxes if key(b) not in _BOX_TABLES]
    if missing:
        request = [{**{k: b[k] for k in ("page", "x0", "y0", "x1", "y1")}, "id": str(i)} for i, b in enumerate(missing)]
        for i, found in _run_reader({"pdf": meta["path"], "boxes": request}).items():
            _BOX_TABLES[key(missing[int(i)])] = found

    tables = []
    for box in sorted(boxes, key=lambda b: (b["page"], b["y0"], b["x0"])):
        found = _BOX_TABLES[key(box)]
        method, table = ("contents", found["contents"]) if found["contents"] else ("ruled", found["ruled"])
        if not table and found["fields"]:
            method, table = "fields", found["fields"]
        docling_rows = None if table else _docling_rows(meta, sha, box)
        # Docling often puts sentences in the wrong row when a label sits beside a paragraph; positions don't lie.
        columns = lambda rows: len(rows[0]) if rows else 0  # noqa: E731
        spaced = columns(found["spaced"]["rows"]) if found["spaced"] else 0
        # The same goes for plain lists, such as procedure codes, where it can lose whole lines.
        corrects = bool(docling_rows) and columns(docling_rows) <= 2 and (
            spaced == 1 or spaced == 2 == columns(docling_rows)
        )
        if docling_rows and not corrects:
            rows = docling_rows
            # Docling can lose text at a tight edge, so count what its rows leave out of the box.
            lost = sum((tokens(found["text"]) - tokens(" ".join(c for r in rows for c in _texts(r)))).values())
            method, table = "docling", {"rows": rows, "edges": [], "used": max(0, found["words"] - lost)}
        if not table:
            method, table = "spaced", found["spaced"] or {"rows": [], "edges": [], "used": 0}
        rows = table["rows"]
        named = method in ("ruled", "docling") and len(rows) > 1 and _looks_like_header(rows[0])
        tables.append(
            {
                **{k: box.get(k) for k in ("id", "page", "label", "y0", "y1", "group_id")},
                "method": method,
                "corrects_docling": corrects,
                "rows": rows,
                "edges": table["edges"],
                "has_header": named,
                "words": found["words"],
                "words_used": table["used"],
            }
        )
    _name_tables(meta, sha, tables, boxes)
    return tables


def _continues(prev: dict[str, Any], nxt: dict[str, Any], tables: list[dict[str, Any]]) -> bool:
    """True if `nxt` carries on the table that ran off the bottom of the page before."""
    if prev["group_id"] or nxt["group_id"]:  # the reviewer grouped these by hand
        return prev["group_id"] == nxt["group_id"]
    same_columns = (
        len(prev["edges"]) == len(nxt["edges"]) > 1
        and all(abs(a - b) <= 4 for a, b in zip(prev["edges"], nxt["edges"]))
    )
    last = max((t for t in tables if t["page"] == prev["page"]), key=lambda t: t["y1"]) is prev
    first = min((t for t in tables if t["page"] == nxt["page"]), key=lambda t: t["y0"]) is nxt
    return nxt["page"] == prev["page"] + 1 and same_columns and last and first and prev["y1"] > 0.6 and nxt["y0"] < 0.15


def _add_list(cell: dict[str, Any], rows: list[list[dict[str, Any]]]) -> dict[str, Any]:
    """A cell with the one-column lines from the next page added to it, printed bullets kept as a list."""
    entry = lambda t: [10, "\u2022", [[t[1:].strip(), False, False]]] if t.startswith("\u2022") else [0, "", [[t, False, False]]]  # noqa: E731
    more = [r[0]["text"] for r in rows]
    return {
        **cell,
        "text": "\n".join([cell["text"], *more]),
        "entries": [*(cell.get("entries") or [entry(cell["text"])]), *(e for r in rows for e in (r[0].get("entries") or [entry(r[0]["text"])]))],
    }


def _join_tables(tables: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Tables that run over several pages, as one table each."""
    groups: list[list[dict[str, Any]]] = []
    for table in tables:
        if groups and _continues(groups[-1][-1], table, tables):
            groups[-1].append(table)
        else:
            groups.append([table])
    joined = []
    for group in groups:
        if len(group) < 2:
            continue
        rows = [list(r) for r in group[0]["rows"]]
        header = rows[0] if group[0]["has_header"] else None
        for table in group[1:]:
            more = [list(r) for r in table["rows"]]
            if header and more and _texts(more[0]) == _texts(header):
                more = more[1:]  # header repeated at the top of the page
            elif (
                more
                and [c is None for c in more[0]] == [c is None for c in rows[-1]]
                and not _texts(more[0])[0]
                and any(_texts(more[0]))
            ):
                # No first-column entry: the last row of the previous page carries on.
                rows[-1] = [
                    p and {**p, "text": f"{p['text']}\n{n['text']}".strip()} for p, n in zip(rows[-1], more[0])
                ]
                more = more[1:]
            elif table["group_id"] and rows[-1][-1] and len(rows[-1]) > 1 and all(len(r) == 1 for r in more):
                # Grouped by hand, and only the right-hand column goes on: it finishes the last cell.
                rows[-1] = [*rows[-1][:-1], _add_list(rows[-1][-1], more)]
                more = []
            rows += more
        joined.append(
            {
                "ids": [t["id"] for t in group],
                "pages": [t["page"] for t in group],
                "rows": rows,
                "has_header": header is not None,
            }
        )
    return joined


def _write_tables(folder: Path, files: dict[str, str]) -> None:
    """Make the folder hold exactly these files, so renamed or deleted boxes leave nothing behind."""
    for old in [*folder.glob("*.html"), *folder.glob("*.csv")] if folder.exists() else []:
        if old.name not in files:
            old.unlink()
    for name, text in files.items():
        _write_atomic(folder / name, text)


def _source(meta: dict[str, Any], sha: str) -> dict[str, Any]:
    """The document a table belongs to, written into everything saved from it."""
    if sha not in _SOURCES:
        with PDFIUM_LOCK:
            pdf = pdfium.PdfDocument(meta["path"])
            try:
                cover = pdf[0].get_textpage().get_text_range()
            finally:
                pdf.close()
        _SOURCES[sha] = {"document_id": sha, "document": meta["filename"], **source_of(meta["filename"], cover)}
    return _SOURCES[sha]


def _source_line(source: dict[str, Any], pages: str) -> str:
    named = [source["program"], source["plan"], source["plan_year"], source["document"], pages]
    return f'<p class="note">Source: {html.escape(" | ".join(str(v) for v in named if v))}</p>'


def _table_files(tables: list[dict[str, Any]], source: dict[str, Any], prefix: str = "") -> dict[str, str]:
    """One HTML file per table, named after its label and marked with its document."""
    files: dict[str, str] = {}
    for t in tables:
        name = prefix.format(page=t["page"]) + (re.sub(r"[^A-Za-z0-9_]+", "-", t["label"] or "").strip("-").lower() or "table")
        unique, n = name, 2
        while f"{unique}.html" in files:
            unique, n = f"{name}-{n}", n + 1
        files[f"{unique}.html"] = _html_page(
            f"{t['label']}, page {t['page']}, {source['document'].removesuffix('.pdf')}",
            _table_html(t["rows"], t["has_header"]) + "\n" + _source_line(source, f"PDF page {t['page']}"),
            tags={**source, "source_page": t["page"]},
        )
    return files


def _joined_files(joined: list[dict[str, Any]], source: dict[str, Any]) -> dict[str, str]:
    files: dict[str, str] = {}
    for j in joined:
        name = f"pages-{j['pages'][0]:03d}-{j['pages'][-1]:03d}"
        name = f"{name}-{len(files) + 1}" if f"{name}.html" in files else name
        files[f"{name}.html"] = _html_page(
            f"Joined table, pages {j['pages'][0]}-{j['pages'][-1]}, {source['document'].removesuffix('.pdf')}",
            _table_html(j["rows"], j["has_header"])
            + "\n" + _source_line(source, f"PDF pages {j['pages'][0]}-{j['pages'][-1]}"),
            tags={**source, "source_pages": f"{j['pages'][0]}-{j['pages'][-1]}"},
        )
    return files


def _apply_boxes(meta: dict[str, Any], sha: str) -> dict[str, Any]:
    """Write each box as an HTML table beside its page, and use the better tables in the Markdown and page HTML."""
    root = _pages_dir(meta, sha)
    # Same rule as the app: Docling's boxes stand on any page the reviewer hasn't saved.
    by_page = {
        **{n: p["boxes"] for n, p in _load_extract(sha)["pages"].items()},
        **_load_annotations(meta["id"])["pages"],
    }
    boxes = [b for page in by_page.values() for b in page if b.get("source") != "error"]
    by_id = {b["id"]: b for b in boxes}
    tables = _read_box_tables(meta, sha, boxes) if boxes else []
    joined = _join_tables(tables)
    docling_boxes = {
        b["id"]: b for p in _load_extract(sha)["pages"].values() for b in p["boxes"]
    }

    def reviewed(t: dict[str, Any]) -> bool:
        """Use the box's table if someone drew, moved or approved it, or if it holds every word Docling may have lost."""
        box, original = by_id[t["id"]], docling_boxes.get(t["id"])
        touched = original is None or any(box[k] != original[k] for k in ("x0", "y0", "x1", "y1"))
        return bool(t["rows"]) and (
            box.get("approved")
            or t["corrects_docling"]
            or t["method"] == "contents"
            or (t["method"] == "ruled" and t["words"] == t["words_used"])
            or (touched and t["method"] in ("ruled", "fields"))
        )

    pages = _save_words(meta, sha) if root.exists() else {}
    updated = []
    for folder in sorted(root.glob("page-*")):
        page_num = int(folder.name.split("-")[1])
        mine = [t for t in tables if t["page"] == page_num]
        _write_tables(folder / "tables", _table_files(mine, _source(meta, sha)))
        use = []
        for t in filter(reviewed, mine):
            use.append({"box": [by_id[t["id"]][k] for k in ("x0", "y0", "x1", "y1")], "rows": t["rows"], "has_header": t["has_header"]})
        taken = [[b[k] for k in ("x0", "y0", "x1", "y1")] for b in [*boxes, *docling_boxes.values()] if b["page"] == page_num]
        for block in pages.get(str(page_num), {}).get("blocks", []):
            x0, y0, x1, y1 = block["area"]
            if not any(x0 < b[2] and b[0] < x1 and y0 < b[3] and b[1] < y1 for b in taken):
                use.append({"box": block["area"], "rows": block["table"]["rows"], "has_header": False, "unboxed": True})
        path = folder / "box-tables.json"
        before = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
        if (use != before or not (folder / "page.html").exists()) and (folder / "docling.json").exists():
            _write_atomic(path, json.dumps(use, indent=2))
            _extract_page(meta, sha, page_num, reuse=True)
            updated.append(page_num)
    if root.exists():
        _write_tables(root / "joined-tables", _joined_files(joined, _source(meta, sha)))
    return {"file_count": len(tables) + len(joined) if root.exists() else 0, "updated_pages": updated, "folder": str(root)}


@app.post("/api/pdfs/{pdf_id}/apply-boxes")
def apply_saved_boxes(pdf_id: str) -> dict[str, Any]:
    """Called after a save."""
    meta = _get_pdf_or_404(pdf_id)
    return {**_apply_boxes(meta, _pdf_sha(Path(meta["path"]))), "docling": _extract_state(meta)}


class BoxTablesBody(BaseModel):
    boxes: list[dict[str, Any]]


@app.post("/api/pdfs/{pdf_id}/table-names")
def suggest_table_names(pdf_id: str, body: BoxTablesBody) -> dict[str, Any]:
    """A suggested name for each box still called "Table 1" or "Manual Table 3", saved or not."""
    meta = _get_pdf_or_404(pdf_id)
    tables = _read_box_tables(meta, _pdf_sha(Path(meta["path"])), body.boxes)
    unnamed = {b["id"] for b in body.boxes if is_placeholder(b.get("label"))}
    return {"names": {t["id"]: t["label"] for t in tables if t["id"] in unnamed}}


@app.post("/api/pdfs/{pdf_id}/tables")
def read_box_tables(pdf_id: str, body: BoxTablesBody) -> dict[str, Any]:
    """One HTML document per page, from the boxes as they are now, saved or not."""
    meta = _get_pdf_or_404(pdf_id)
    sha = _pdf_sha(Path(meta["path"]))
    source = _source(meta, sha)
    tables = _read_box_tables(meta, sha, body.boxes)
    joined = _join_tables(tables)
    pages: dict[int, dict[str, Any]] = {}
    for n in sorted({t["page"] for t in tables}):
        mine = [t for t in tables if t["page"] == n]
        parts = []
        for t in mine:
            missed = t["words"] - t["words_used"]
            warning = f'<p class="warning">{missed} word(s) in the box are missing from this table. Try adjusting the box.</p>'
            table = _table_html(t["rows"], t["has_header"]) if t["rows"] else '<p class="note">No text inside this box.</p>'
            parts.append(f"<section><h2>{html.escape(t['label'] or 'Table')}</h2>{warning if missed > 0 else ''}{table}</section>")
        files = [
            {"label": t["label"], "url": f"/api/pdfs/{pdf_id}/pages/{n}/tables/{name}"} for t, name in zip(mine, _table_files(mine, source))
        ]
        for j, name in zip(joined, _joined_files(joined, source)):
            if n in j["pages"]:
                title = f"Joined table, pages {j['pages'][0]}\u2013{j['pages'][-1]}"
                parts.append(f"<section><h2>{title}</h2>{_table_html(j['rows'], j['has_header'])}</section>")
                files.append({"label": f"Pages {j['pages'][0]}\u2013{j['pages'][-1]}", "url": f"/api/pdfs/{pdf_id}/joined-tables/{name}"})
        pages[n] = {"html": _html_page(f"Tables on page {n}", "\n".join(parts)), "files": files}
    return {"pages": pages}


def _table_file(folder: Path, name: str) -> FileResponse:
    if not re.fullmatch(r"[A-Za-z0-9_-]+\.html", name) or not (folder / name).exists():
        raise HTTPException(status_code=404, detail="Save the boxes first to create this file")
    return FileResponse(folder / name, media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-cache"})


@app.get("/api/pdfs/{pdf_id}/pages/{page_num}/tables/{name}")
def get_table_file(pdf_id: str, page_num: int, name: str) -> FileResponse:
    meta = _get_pdf_or_404(pdf_id)
    return _table_file(_pages_dir(meta, _pdf_sha(Path(meta["path"]))) / f"page-{page_num:03d}" / "tables", name)


@app.get("/api/pdfs/{pdf_id}/joined-tables/{name}")
def get_joined_table_file(pdf_id: str, name: str) -> FileResponse:
    meta = _get_pdf_or_404(pdf_id)
    return _table_file(_pages_dir(meta, _pdf_sha(Path(meta["path"]))) / "joined-tables", name)


def _life_events(meta: dict[str, Any], sha: str, tables: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The approved "Qualifying Life Event" tables as database rows, one per event."""
    rows = []
    for table in filter(is_life_event, tables):
        segments = page_segments(_saved_words(_pages_dir(meta, sha) / f"page-{table['page']:03d}"))
        # The footnote runs from the line opening with * to the next line that starts afresh.
        note = ""
        for s in segments:
            if note and s["hard"]:
                break
            if note or s["text"].startswith("*"):
                note = join(note, s["text"])
        try:
            rows.append(life_event_row(table, _source(meta, sha), _printed_page(_pages_dir(meta, sha) / f"page-{table['page']:03d}"), note.lstrip("* ")))
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
    repeated = [name for name, n in Counter(r["event"] for r in rows).items() if n > 1]
    if repeated:
        raise HTTPException(status_code=422, detail=f"Approved twice: {', '.join(repeated)}")
    return rows


def _rows_html(name: str, columns: list[str], rows: list[dict[str, Any]], source: dict[str, Any]) -> str:
    text = lambda v: html.escape("" if v is None else ", ".join(v) if isinstance(v, list) else str(v)).replace("\n", "<br>")  # noqa: E731
    shown = [c for c in columns if c != "document_id"]
    head = "".join(f"<th>{c}</th>" for c in shown)
    body = "\n".join("<tr>" + "".join(f"<td>{text(r[c])}</td>" for c in shown) + "</tr>" for r in rows)
    table = f"<table>\n<thead>\n<tr>{head}</tr>\n</thead>\n<tbody>\n{body}\n</tbody>\n</table>"
    return _html_page(f"{name}, {source['document'].removesuffix('.pdf')}", table, tags=source)


class SideHeadingsBody(BaseModel):
    boxes: list[dict[str, Any]]
    from_page: int = 1


@app.post("/api/pdfs/{pdf_id}/side-heading-boxes")
def find_side_heading_boxes(pdf_id: str, body: SideHeadingsBody) -> dict[str, Any]:
    """One box per bold heading on the left with its text on the right, and the boxes on those pages they replace."""
    meta = _get_pdf_or_404(pdf_id)
    root = _pages_dir(meta, _pdf_sha(Path(meta["path"])))
    pages = []
    for folder in sorted(root.glob("page-*")):
        if int(folder.name[5:]) < body.from_page or not (folder / "page.pdf").exists():
            continue
        words, size = _saved_words(folder), _page_sizes(str(folder / "page.pdf"))[0]
        rules = json.loads((folder / "rules.json").read_text(encoding="utf-8"))
        pages.append((int(folder.name[5:]), page_segments(words), size, [t["area"] for t in drawn_tables(rules, words, size[0])]))
    found = side_heading_boxes(pages)

    def overlap(a: dict[str, Any], b: dict[str, Any]) -> float:
        return max(0.0, min(a["y1"], b["y1"]) - max(a["y0"], b["y0"])) if a["page"] == b["page"] else 0.0

    replaced = [
        b["id"] for b in body.boxes
        if b.get("source") != "error" and sum(overlap(b, f) for f in found) > 0.5 * (b["y1"] - b["y0"])
    ]
    return {"boxes": found, "replaces": replaced}


_DATABASE = {LIFE_EVENTS: LIFE_EVENT_COLUMNS, PROCEDURES: PROCEDURE_COLUMNS}  # table name -> columns
_CANDIDATES = [(re.compile(r"rating area", re.I), "rating areas"), (re.compile(r"weekly|monthly|premium", re.I), "premium rates")]


def _procedures(meta: dict[str, Any], sha: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Every procedure and shared rule printed in the brochure, whether or not a box covers it."""
    root = _pages_dir(meta, sha)
    first = root / "page-001" / "words.json"
    key = (sha, first.stat().st_mtime if first.exists() else 0)
    if key not in _PROCEDURES:
        pages = []
        for folder in sorted(root.glob("page-*")) if first.exists() else []:
            words = _saved_words(folder)
            rules = json.loads((folder / "rules.json").read_text(encoding="utf-8"))
            pages.append((int(folder.name[5:]), drawn_tables(rules, words, _page_sizes(str(folder / "page.pdf"))[0][0])))
        _PROCEDURES[key] = read_procedures(pages)
    return _PROCEDURES[key]


def _box_of(item: dict[str, Any], boxes: list[dict[str, Any]], sizes: list[tuple[float, float]]) -> dict[str, Any] | None:
    """The box that holds a printed row."""
    y = (item["top"] + item["bottom"]) / 2 / sizes[item["page"] - 1][1]
    return next((b for b in boxes if b["page"] == item["page"] and b["y0"] <= y <= b["y1"] and b["x0"] < 0.5 < b["x1"]), None)


def _printed_page(folder: Path) -> int | None:
    """The page number printed at the foot of the page."""
    segments = page_segments(_saved_words(folder))
    bottom = max((s["bottom"] for s in segments), default=0)
    numbers = [s["text"] for s in segments if s["text"].isdigit() and s["bottom"] > bottom - 20]
    return int(numbers[0]) if len(numbers) == 1 else None


def _database_rows(
    meta: dict[str, Any], sha: str, approved: list[dict[str, Any]], tables: list[dict[str, Any]]
) -> dict[str, list[dict[str, Any]]]:
    """Rows for each database table, from approved boxes only."""
    sizes = _page_sizes(meta["path"])
    found, rules = _procedures(meta, sha)
    found = [p for p in found if _box_of(p, approved, sizes)]
    if wrong := [p for p in found if doubtful(p)]:
        raise HTTPException(status_code=422, detail=f"Could not separate the limits of {wrong[0]['code']} on page {wrong[0]['page']}")
    root = _pages_dir(meta, sha)
    printed = {n: _printed_page(root / f"page-{n:03d}") for n in {p["page"] for p in found}}
    return {
        LIFE_EVENTS: _life_events(meta, sha, tables),
        PROCEDURES: procedure_rows(found, [r for r in rules if _box_of(r, approved, sizes)], _source(meta, sha), printed),
    }


@app.post("/api/pdfs/{pdf_id}/database-tables")
def database_tables(pdf_id: str, body: BoxTablesBody) -> dict[str, Any]:
    """Which boxes, saved or not, feed which database table, what is still missing, and what stays as HTML only."""
    meta = _get_pdf_or_404(pdf_id)
    sha, sizes = _pdf_sha(Path(meta["path"])), _page_sizes(meta["path"])
    boxes = [b for b in body.boxes if b.get("source") != "error"]
    tables = _read_box_tables(meta, sha, boxes) if boxes else []
    by_id = {b["id"]: b for b in boxes}
    found, rules = _procedures(meta, sha)
    feeds: dict[str, str] = {t["id"]: LIFE_EVENTS for t in tables if is_life_event(t)}
    held: Counter[str] = Counter()
    loose: list[dict[str, Any]] = []
    for item in sorted([*found, *rules], key=lambda i: (i["page"], i["top"])):
        if box := _box_of(item, boxes, sizes):
            feeds[box["id"]] = PROCEDURES
            held[box["id"]] += "code" in item
        else:
            loose.append(item)
    events = [t for t in tables if feeds.get(t["id"]) == LIFE_EVENTS]
    held.update({t["id"]: 1 for t in events})

    # One new box per category and unbroken run of rows that no box holds.
    new_boxes: list[dict[str, Any]] = []
    for item in loose:
        n, (width, height) = item["page"], sizes[item["page"] - 1]
        name = f"Class {item['group'][0]}: {item['group'][2]}"
        start = item["heading_top"] if item["heading_page"] == n and item["heading_top"] < item["top"] else item["top"]
        last = new_boxes[-1] if new_boxes and new_boxes[-1]["page"] == n else None
        blocked = last and any(b["page"] == n and last["y1"] - 0.003 <= b["y0"] and b["y1"] <= item["top"] / height + 0.003 for b in boxes)
        if last and last["label"] == name and not blocked:
            last["y1"] = round(item["bottom"] / height, 4)
            last["rows"] += "code" in item
        else:
            new_boxes.append({
                "page": n, "x0": round(52 / width, 4), "x1": round(1 - 52 / width, 4), "y0": round(start / height, 4),
                "y1": round(item["bottom"] / height, 4), "label": name, "rows": int("code" in item),
            })
    for b in new_boxes:
        b["label"] += f", page {b['page']}"

    def summary(name: str, title: str, add: list[dict[str, Any]]) -> dict[str, Any]:
        mine = [
            {"id": t["id"], "page": t["page"], "label": t["label"], "rows": held[t["id"]], "approved": bool(by_id[t["id"]].get("approved"))}
            for t in tables if feeds.get(t["id"]) == name
        ]
        return {"name": name, "title": title, "ready": sum(b["rows"] for b in mine if b["approved"]), "boxes": mine, "new_boxes": add}

    others = [
        {"id": t["id"], "page": t["page"], "label": t["label"], "candidate": next((what for p, what in _CANDIDATES if p.search(t["label"])), None)}
        for t in tables if t["id"] not in feeds
    ]
    summaries = [summary(LIFE_EVENTS, "Qualifying life events", []), summary(PROCEDURES, "Dental procedures", new_boxes)]
    return {"tables": [s for s in summaries if s["boxes"] or s["new_boxes"]], "html_only": others}


@app.get("/api/pdfs/{pdf_id}/database/{name}.html")
def get_database_table(pdf_id: str, name: str) -> HTMLResponse:
    """A database table's rows as they would be extracted now, from the saved approved boxes."""
    if name not in _DATABASE:
        raise HTTPException(status_code=404, detail="Unknown table")
    meta = _get_pdf_or_404(pdf_id)
    sha = _pdf_sha(Path(meta["path"]))
    approved = [b for page in _load_annotations(pdf_id)["pages"].values() for b in page if b.get("approved") and b.get("source") != "error"]
    rows = _database_rows(meta, sha, approved, _read_box_tables(meta, sha, approved) if approved else [])[name]
    return HTMLResponse(_rows_html(name, _DATABASE[name], rows, _source(meta, sha)), headers={"Cache-Control": "no-cache"})


@app.post("/api/pdfs/{pdf_id}/extract")
def extract_approved_tables(pdf_id: str) -> dict[str, Any]:
    """Export approved bounding boxes + multi-page segments to extracted/<pdf_id>.json."""
    meta = _get_pdf_or_404(pdf_id)
    ann = _load_annotations(pdf_id)
    approved = []
    for page_str, boxes in sorted(ann.get("pages", {}).items(), key=lambda kv: int(kv[0])):
        for b in boxes:
            if b.get("approved") and b.get("source") != "error":
                approved.append(b)
    out = {
        "pdf_id": pdf_id,
        "filename": meta["filename"],
        "path": meta["path"],
        "approved_count": len(approved),
        "segments": ann.get("segments", []),
        "approved_boxes": approved,
        "error_boxes": [b for boxes in ann.get("pages", {}).values() for b in boxes if b.get("source") == "error"],
    }
    sha = _pdf_sha(Path(meta["path"]))
    tables = _read_box_tables(meta, sha, approved) if approved else []
    joined = _join_tables(tables)
    tables_dir = EXTRACTED_DIR / _pages_dir(meta, sha).name
    source = _source(meta, sha)
    database = _database_rows(meta, sha, approved, tables)
    files = {**_table_files(tables, source, "page-{page:03d}-"), **{f"joined-{k}": v for k, v in _joined_files(joined, source).items()}}
    for name, rows in database.items():
        if rows:
            files[f"{name}.html"] = _rows_html(name, _DATABASE[name], rows, source)
            _write_atomic(tables_dir / f"{name}.json", json.dumps(rows, indent=2, ensure_ascii=False))
        else:
            (tables_dir / f"{name}.json").unlink(missing_ok=True)
    _write_tables(tables_dir, files)
    out["source"] = source
    out["tables"], out["joined_tables"] = tables, joined
    out_path = EXTRACTED_DIR / f"{pdf_id}.json"
    out_path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    return {"ok": True, "approved_count": len(approved), "file_count": len(tables) + len(joined), "database": {name: len(rows) for name, rows in database.items() if rows}, "output_path": str(tables_dir)}
