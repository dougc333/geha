"""Export exact per-page Markdown and initialize page verification metadata."""
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import tempfile

from temporalio import activity

from common import (document_pdf_artifact, local_cache, read_json, source_pdf,
                    write_json)


DOCUMENT = "microsoft"
TITLES = {
    "microsoft": "Microsoft · FY2026",
    "alphabet": "Alphabet · FY2024",
    "airbnb": "Airbnb · FY2024",
}


def source_digest(path):
    digest = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(value)
            stream.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


@activity.defn
def convert_document_to_markdown(document: str = DOCUMENT) -> dict:
    if document not in TITLES:
        raise ValueError("Only Microsoft, Alphabet, and Airbnb verification documents are configured")
    page_map = document_pdf_artifact(document, "page-map.json")
    approvals = document_pdf_artifact(document, "approvals.json")
    markdown_path = document_pdf_artifact(document, "markdown")
    local_cache()
    from docling.document_converter import DocumentConverter, PdfFormatOption
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import (OcrMode, PdfPipelineOptions,
                                                    TesseractCliOcrOptions)

    source = source_pdf(document)
    options = PdfPipelineOptions(do_ocr=document == "alphabet", do_table_structure=True)
    if document == "alphabet":
        # Alphabet's visible glyphs are correct, but parts of its embedded text
        # layer decode to the wrong Unicode characters. Docling's automatic
        # broken-page classifier misses some affected pages, so OCR every
        # Alphabet page; keep Microsoft on its established text-layer path.
        options.ocr_options = TesseractCliOcrOptions(
            lang=["eng"],
            mode=OcrMode.FULL_PAGE,
            scale=3.0,
        )
    options.accelerator_options.num_threads = 2
    converter = DocumentConverter(format_options={
        InputFormat.PDF: PdfFormatOption(pipeline_options=options),
    })
    converted = converter.convert(source, raises_on_error=False)
    if converted.status.value not in ("success", "partial_success"):
        raise RuntimeError(f"Docling reports {converted.status.value}")

    converted_document = converted.document
    page_count = len(converted_document.pages)
    pages = []
    for page in range(1, page_count + 1):
        markdown = converted_document.export_to_markdown(page_no=page).strip()
        if document == "microsoft" and page == 1:
            markdown = markdown.replace("$QQXDO 5HSRUW ����", "Annual Report 2026", 1)
        pages.append({"page": page, "markdown": markdown})

    complete_markdown = converted_document.export_to_markdown().strip()
    if document == "microsoft":
        complete_markdown = complete_markdown.replace("$QQXDO 5HSRUW ����", "Annual Report 2026", 1)
    write_text(markdown_path, complete_markdown + "\n")

    digest = source_digest(source)
    now = datetime.now(timezone.utc).isoformat()
    write_json(page_map, {
        "document": document,
        "title": TITLES[document],
        "source": source.name,
        "markdown": markdown_path.name,
        "source_sha256": digest,
        "generated_at": now,
        "pages": pages,
    })
    existing = read_json(approvals) if approvals.is_file() else {}
    expected_pages = list(range(1, page_count + 1))
    preserve = bool(
        existing.get("source_sha256") == digest
        and [row.get("page") for row in existing.get("pages", [])] == expected_pages
    )
    if not preserve:
        write_json(approvals, {
            "document": document,
            "source": source.name,
            "markdown": markdown_path.name,
            "source_sha256": digest,
            "updated_at": now,
            "pages": [
                {"page": page, "approved": False, "approved_at": None}
                for page in range(1, page_count + 1)
            ],
        })
    return {
        "document": document,
        "source": source.name,
        "source_sha256": digest,
        "markdown": markdown_path.name,
        "markdown_sha256": source_digest(markdown_path),
        "pages": page_count,
        "conversion_status": converted.status.value,
        "ocr": document == "alphabet",
        "ocr_engine": "tesseract-cli" if document == "alphabet" else None,
        "ocr_mode": "full_page" if document == "alphabet" else None,
        "conversion_errors": [str(error.error_message) for error in converted.errors],
        "approvals_preserved": preserve,
        "page_map": page_map.name,
    }


def main():
    result = convert_document_to_markdown(DOCUMENT)
    print(f"Exported {result['pages']} pages to {result['page_map']}")
    print(f"Approval metadata: {document_pdf_artifact(DOCUMENT, 'approvals.json')}")


if __name__ == "__main__":
    main()
