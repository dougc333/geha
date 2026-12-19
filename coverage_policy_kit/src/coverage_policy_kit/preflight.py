"""$0 deterministic PyMuPDF preflight triage and 150/300-DPI rendering utilities."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pymupdf

from .models import PreflightPage, PreflightReport

MIN_NATIVE_CHARS = 150
LARGE_IMAGE_AREA_FRAC = 0.25
OUTLINED_DRAWING_THRESHOLD = 500


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def norm_bbox_from_rect(rect: pymupdf.Rect, page_rect: pymupdf.Rect) -> list[int]:
    """Convert a top-left PyMuPDF Rect into integer 0..1000 normalized [x1, y1, x2, y2]."""
    w = max(1.0, float(page_rect.width))
    h = max(1.0, float(page_rect.height))
    x1 = max(0, min(999, round((rect.x0 - page_rect.x0) / w * 1000)))
    y1 = max(0, min(999, round((rect.y0 - page_rect.y0) / h * 1000)))
    x2 = max(x1 + 1, min(1000, round((rect.x1 - page_rect.x0) / w * 1000)))
    y2 = max(y1 + 1, min(1000, round((rect.y1 - page_rect.y0) / h * 1000)))
    return [x1, y1, x2, y2]


def expand_norm_bbox(bbox: list[int], pad_x: int = 18, pad_y: int = 20) -> list[int]:
    """Expand a 0..1000 bbox by padding margins clamped inside [0, 1000]."""
    x1, y1, x2, y2 = bbox
    nx1 = max(0, x1 - pad_x)
    ny1 = max(0, y1 - pad_y)
    nx2 = min(1000, x2 + pad_x)
    ny2 = min(1000, y2 + pad_y)
    return [nx1, ny1, max(nx1 + 1, nx2), max(ny1 + 1, ny2)]


def rect_from_norm_bbox(bbox: list[int], page_rect: pymupdf.Rect) -> pymupdf.Rect:
    """Convert a 0..1000 normalized [x1, y1, x2, y2] box back to PyMuPDF points."""
    x1, y1, x2, y2 = bbox
    w, h = float(page_rect.width), float(page_rect.height)
    return pymupdf.Rect(
        page_rect.x0 + (x1 / 1000.0) * w,
        page_rect.y0 + (y1 / 1000.0) * h,
        page_rect.x0 + (x2 / 1000.0) * w,
        page_rect.y0 + (y2 / 1000.0) * h,
    )


def render_page_png(
    page: pymupdf.Page,
    *,
    dpi: int = 150,
    clip_norm_bbox: list[int] | None = None,
    max_long_edge_px: int | None = 1568,
) -> tuple[bytes, int, int, int]:
    """Render a full page or normalized crop to PNG bytes.

    Returns ``(png_bytes, width_px, height_px, effective_dpi)``.
    """
    clip_rect = rect_from_norm_bbox(clip_norm_bbox, page.rect) if clip_norm_bbox else page.rect
    effective_dpi = dpi
    if max_long_edge_px:
        long_pt = max(float(clip_rect.width), float(clip_rect.height))
        est_px = long_pt * (dpi / 72.0)
        if est_px > max_long_edge_px and long_pt > 0:
            effective_dpi = max(72, int(max_long_edge_px * 72.0 / long_pt))
    zoom = effective_dpi / 72.0
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=clip_rect, alpha=False)
    return pix.tobytes("png"), pix.width, pix.height, effective_dpi


def preflight_pdf(pdf_path: Path, document_id: str | None = None) -> PreflightReport:
    """$0 PyMuPDF preflight: classify every page as native vs. OCR/visual needed."""
    doc_id = document_id or pdf_path.stem
    src_sha = sha256_file(pdf_path)
    pages: list[PreflightPage] = []
    native_pages: list[int] = []
    ocr_pages: list[int] = []

    with pymupdf.open(pdf_path) as pdf:
        for pno, page in enumerate(pdf, 1):
            text = page.get_text("text").strip()
            char_count = len(text)
            imgs = page.get_images(full=True)
            drawings = len(page.get_drawings())
            page_area = max(1.0, float(page.rect.width * page.rect.height))
            max_frac = 0.0
            for im in imgs:
                for r in page.get_image_rects(im[0]):
                    frac = float(r.width * r.height) / page_area
                    if frac > max_frac:
                        max_frac = frac

            reasons: list[str] = []
            if char_count == 0 and drawings >= OUTLINED_DRAWING_THRESHOLD:
                reasons.append(f"outlined_vector_fonts({drawings}_drawings,0_chars)")
            elif char_count < MIN_NATIVE_CHARS:
                reasons.append(f"low_text({char_count}_chars)")
            if max_frac >= LARGE_IMAGE_AREA_FRAC:
                reasons.append(f"full_or_large_raster_image({max_frac:.2f}_area)")

            needs_ocr = bool(reasons)
            if needs_ocr:
                ocr_pages.append(pno)
            else:
                native_pages.append(pno)

            pages.append(
                PreflightPage(
                    page=pno,
                    char_count=char_count,
                    image_count=len(imgs),
                    max_image_area_frac=round(max_frac, 3),
                    drawing_count=drawings,
                    needs_ocr=needs_ocr,
                    reason="; ".join(reasons),
                )
            )

    return PreflightReport(
        document_id=doc_id,
        source_name=pdf_path.name,
        source_sha256=src_sha,
        page_count=len(pages),
        native_pages=native_pages,
        ocr_pages=ocr_pages,
        pages=pages,
    )
