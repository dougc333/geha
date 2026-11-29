"""Docling layout/table detector normalized to PDF-point boxes."""
from __future__ import annotations

from pathlib import Path

from common import local_cache


def availability() -> tuple[bool, str]:
    try:
        import docling  # noqa: F401
        return True, "Local Docling detector is available"
    except ImportError:
        return False, "Install the docling package to run this detector"


def _label(item) -> str:
    value = getattr(item, "label", "unknown")
    return str(getattr(value, "value", value))


def detect(source: Path, output: Path) -> tuple[list[dict], dict]:
    local_cache()
    from docling.document_converter import DocumentConverter, PdfFormatOption
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions

    options = PdfPipelineOptions(do_ocr=False, do_table_structure=True)
    options.accelerator_options.num_threads = 2
    result = DocumentConverter(format_options={
        InputFormat.PDF: PdfFormatOption(pipeline_options=options),
    }).convert(source, raises_on_error=False)
    if result.status.value not in {"success", "partial_success"}:
        raise RuntimeError(f"Docling reports {result.status.value}")
    document = result.document
    pages = {number: {"page": number, "width": float(value.size.width),
                      "height": float(value.size.height), "boxes": []}
             for number, value in document.pages.items()}
    for kind, items in (("table", document.tables), ("figure", document.pictures)):
        for item_index, item in enumerate(items, 1):
            for prov_index, prov in enumerate(item.prov, 1):
                page = int(prov.page_no)
                bounds = prov.bbox.to_top_left_origin(pages[page]["height"])
                pages[page]["boxes"].append({
                    "id": f"p{page:04}-{kind}-{item_index:03}-{prov_index}",
                    "kind": kind,
                    "bbox": [bounds.l, bounds.t, bounds.r, bounds.b],
                    "evidence": _label(item),
                })
    errors = [str(error.error_message) for error in result.errors]
    return list(pages.values()), {
        "message": "Docling layout and table-structure detection completed" +
                   (f" with {len(errors)} conversion warning(s)" if errors else ""),
    }

