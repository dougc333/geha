"""Checksum-bound approval gate for document chunking and indexing."""
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from temporalio import activity

from common import doc_dir, document_pdf_artifact, read_json, source_pdf


@lru_cache(maxsize=32)
def cached_digest(path_string: str, modified_ns: int, size: int) -> str:
    digest = sha256()
    with Path(path_string).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def file_digest(path: Path) -> str:
    stat = path.stat()
    return cached_digest(str(path.resolve()), stat.st_mtime_ns, stat.st_size)


def document_approval_status(document: str) -> dict:
    source = source_pdf(document)
    source_sha256 = file_digest(source)
    detection = doc_dir(document) / "detection.json"
    expected_pages = read_json(detection)["pages"] if detection.is_file() else 0

    page_path = document_pdf_artifact(document, "approvals.json")
    page_rows = []
    page_checksum_matches = False
    if page_path.is_file():
        page_metadata = read_json(page_path)
        page_rows = page_metadata.get("pages", [])
        page_checksum_matches = page_metadata.get("source_sha256") == source_sha256
    expected = list(range(1, expected_pages + 1))
    page_numbers = [row.get("page") for row in page_rows]
    pending_pages = [row["page"] for row in page_rows if not row.get("approved")]
    if page_numbers != expected:
        pending_pages = sorted(set(expected) - {
            row.get("page") for row in page_rows if row.get("approved")
        })
    pages_approved = bool(
        expected_pages and page_checksum_matches and page_numbers == expected
        and all(row.get("approved") is True for row in page_rows)
    )

    markdown = document_pdf_artifact(document, "markdown")
    markdown_sha256 = file_digest(markdown) if markdown.is_file() else None
    markdown_path = document_pdf_artifact(document, "md-approval.json")
    markdown_metadata = read_json(markdown_path) if markdown_path.is_file() else {}
    markdown_approved = bool(
        markdown_sha256
        and markdown_metadata.get("approved") is True
        and markdown_metadata.get("source_sha256") == source_sha256
        and markdown_metadata.get("markdown_sha256") == markdown_sha256
    )
    approved_by = "pages" if pages_approved else "markdown" if markdown_approved else None
    return {
        "document": document,
        "approved": bool(approved_by),
        "approved_by": approved_by,
        "expected_pages": expected_pages,
        "approved_pages": sum(row.get("approved") is True for row in page_rows),
        "pending_pages": pending_pages,
        "page_checksum_matches": page_checksum_matches,
        "markdown_available": markdown.is_file(),
        "markdown_approved": markdown_approved,
        "source_sha256": source_sha256,
        "markdown_sha256": markdown_sha256,
    }


def require_document_approval(document: str) -> dict:
    status = document_approval_status(document)
    if not status["approved"]:
        raise ValueError(
            f"{document} cannot be chunked: approve all {status['expected_pages']} pages "
            f"or approve the complete {document}.md file"
        )
    return status


@activity.defn
def check_document_chunk_approval(document: str) -> dict:
    return document_approval_status(document)
