"""Create Docling hierarchical, page-aware chunks from one whole-PDF conversion."""
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import shutil
import tempfile

from temporalio import activity

from approval_gate import require_document_approval
from common import document_pdf_dir, local_cache, source_pdf, write_json


DOCUMENT = "microsoft"
TARGET = document_pdf_dir(DOCUMENT) / "docling_hierarchial"


def digest_file(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def label_name(item) -> str:
    label = getattr(item, "label", "unknown")
    return str(getattr(label, "value", label))


def coordinate_metadata(chunk, pages) -> tuple[list[dict], dict[str, list[float]]]:
    """Keep Docling item boxes and a convenient union box for each covered page."""
    provenance = []
    unions = {}
    for item_index, item in enumerate(chunk.meta.doc_items):
        for value in item.prov:
            page = int(value.page_no)
            height = float(pages[page].size.height)
            box = value.bbox.to_top_left_origin(height)
            bounds = [round(float(box.l), 3), round(float(box.t), 3),
                      round(float(box.r), 3), round(float(box.b), 3)]
            provenance.append({
                "page": page,
                "bbox": bounds,
                "coord_origin": "TOPLEFT",
                "charspan": [int(value.charspan[0]), int(value.charspan[1])],
                "content_type": label_name(item),
                "item_index": item_index,
            })
            if page not in unions:
                unions[page] = bounds[:]
            else:
                union = unions[page]
                unions[page] = [min(union[0], bounds[0]), min(union[1], bounds[1]),
                                max(union[2], bounds[2]), max(union[3], bounds[3])]
    return provenance, {str(page): bounds for page, bounds in sorted(unions.items())}


@activity.defn
def export_canonical_chunks(document_key: str = DOCUMENT) -> dict:
    if document_key != DOCUMENT:
        raise ValueError("Only the Microsoft canonical chunk export is configured")
    require_document_approval(document_key)
    local_cache()
    from docling.document_converter import DocumentConverter, PdfFormatOption
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling_core.transforms.chunker import HierarchicalChunker

    source = source_pdf(document_key)
    options = PdfPipelineOptions(do_ocr=False, do_table_structure=True)
    options.accelerator_options.num_threads = 2
    converter = DocumentConverter(format_options={
        InputFormat.PDF: PdfFormatOption(pipeline_options=options),
    })
    converted = converter.convert(source, raises_on_error=False)
    if converted.status.value not in ("success", "partial_success"):
        raise RuntimeError(f"Docling reports {converted.status.value}")

    document = converted.document
    total_pages = len(document.pages)
    source_sha256 = digest_file(source)
    generated_at = datetime.now(timezone.utc).isoformat()
    errors = [str(error.error_message) for error in converted.errors]
    chunks = []

    for _, chunk in enumerate(HierarchicalChunker().chunk(document), 1):
        text = chunk.text.strip()
        provenance, page_bounds = coordinate_metadata(chunk, document.pages)
        pages = sorted({
            int(item["page"])
            for item in provenance
        })
        if not text or not pages or not set(pages) <= set(range(1, total_pages + 1)):
            continue
        if pages == [1]:
            text = text.replace("$QQXDO 5HSRUW ����", "Annual Report 2026", 1)
        headings = list(chunk.meta.headings or [])
        identifier = f"microsoft-pageaware-{len(chunks) + 1:05}"
        chunks.append({
            "schema_version": 1,
            "id": identifier,
            "document": document_key,
            "source_pdf": source.name,
            "source_sha256": source_sha256,
            "pages": pages,
            "page_start": pages[0],
            "page_end": pages[-1],
            "section": headings[-1] if headings else "",
            "section_path": headings,
            "content_types": sorted({label_name(item) for item in chunk.meta.doc_items}),
            "coordinate_space": "PDF points, top-left origin",
            "provenance": provenance,
            "page_bounds": page_bounds,
            "text_sha256": sha256(text.encode("utf-8")).hexdigest(),
            "text": text,
        })

    if not chunks:
        raise RuntimeError("Docling produced no page-aware chunks")

    staging = Path(tempfile.mkdtemp(prefix=".pageawarechunks-", dir=PDF))
    try:
        manifest_chunks = []
        with (staging / "chunks.jsonl").open("w", encoding="utf-8") as jsonl:
            for chunk in chunks:
                filename = f"chunk-{chunk['id'].rsplit('-', 1)[1]}.json"
                write_json(staging / filename, chunk)
                jsonl.write(json.dumps(chunk, ensure_ascii=False) + "\n")
                manifest_chunks.append({
                    "id": chunk["id"],
                    "file": filename,
                    "pages": chunk["pages"],
                    "section": chunk["section"],
                    "content_types": chunk["content_types"],
                    "text_sha256": chunk["text_sha256"],
                })

        represented_pages = sorted({page for chunk in chunks for page in chunk["pages"]})
        manifest = {
            "schema_version": 1,
            "document": document_key,
            "source_pdf": source.name,
            "source_sha256": source_sha256,
            "generator": "Docling DocumentConverter + HierarchicalChunker",
            "chunkifier": "docling_hierarchical",
            "conversion_scope": "whole-pdf",
            "coordinate_space": "PDF points, top-left origin",
            "generated_at": generated_at,
            "pdf_pages": total_pages,
            "represented_pages": represented_pages,
            "unrepresented_pages": sorted(set(range(1, total_pages + 1)) - set(represented_pages)),
            "chunk_count": len(chunks),
            "conversion_errors": errors,
            "chunks": manifest_chunks,
        }
        write_json(staging / "manifest.json", manifest)
        (staging / "README.md").write_text(
            "# Microsoft FY2026 page-aware chunks\n\n"
            "Generated from one whole-PDF Docling conversion. Each `chunk-*.json` file "
            "contains semantic text plus exact source PDF page provenance. `chunks.jsonl` "
            "contains the same records for bulk ingestion. See `manifest.json` for checksums "
            "and coverage.\n",
            encoding="utf-8",
        )

        previous = TARGET.with_name(TARGET.name + ".previous")
        if previous.exists():
            shutil.rmtree(previous)
        if TARGET.exists():
            TARGET.replace(previous)
        staging.replace(TARGET)
        if previous.exists():
            shutil.rmtree(previous)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    return manifest


def main():
    manifest = export_canonical_chunks(DOCUMENT)
    print(f"Wrote {manifest['chunk_count']} page-aware semantic chunks to {TARGET}")
    print(f"Represented {len(manifest['represented_pages'])} of {manifest['pdf_pages']} PDF pages")


if __name__ == "__main__":
    main()
