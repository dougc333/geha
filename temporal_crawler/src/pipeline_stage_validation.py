"""Read-only prerequisite checks for independently runnable pipeline stages."""
from pathlib import Path

from temporalio import activity

from approval_gate import document_approval_status, file_digest
from common import (OUTPUT, document_pdf_artifact, document_pdf_dir, read_json,
                    source_pdf)


def require_file(path: Path, message: str) -> Path:
    if not path.is_file():
        raise ValueError(message)
    return path


@activity.defn
def validate_pipeline_stage(stage: int, request: dict) -> dict:
    """Fail before mutation when an independently started stage lacks prerequisites."""
    if stage not in range(1, 6):
        raise ValueError("Pipeline stage must be between 1 and 5")
    document = request.get("document", "microsoft")
    if document != "microsoft":
        raise ValueError("Only the Microsoft durable pipeline is configured")
    backend = request.get("index_backend", "local")
    method = request.get("retrieval_method", "hybrid")
    if backend not in {"local", "cohere"} or method not in {"bm25", "vector", "hybrid"}:
        raise ValueError("Invalid index backend or retrieval method")
    if stage == 1:
        return {"stage": stage, "ready": True, "reason": "No prerequisite"}

    source = require_file(source_pdf(document), "Stage 1 must produce pdf/microsoft.pdf first")
    with source.open("rb") as stream:
        if stream.read(5) != b"%PDF-":
            raise ValueError("pdf/microsoft.pdf is not a valid PDF")
    source_sha256 = file_digest(source)
    result = {"stage": stage, "ready": True, "source_sha256": source_sha256}
    if stage == 2:
        return result

    markdown = require_file(document_pdf_artifact(document, "markdown"),
                            "Stage 2 must produce pdf/microsoft/microsoft.md first")
    page_map = require_file(
        document_pdf_artifact(document, "page-map.json"),
        "Stage 2 must produce pdf/microsoft/microsoft-page-map.json first",
    )
    page_metadata = read_json(page_map)
    if page_metadata.get("source_sha256") != source_sha256:
        raise ValueError("Stage 2 Markdown metadata does not match the current PDF checksum")
    result["markdown_sha256"] = file_digest(markdown)
    if stage == 3:
        return result

    approval = document_approval_status("microsoft")
    if not approval["approved"]:
        raise ValueError(
            "Stage 3 approval gate is closed: approve all pages or the complete Markdown file"
        )
    result["approval"] = approval
    if stage == 4:
        return result

    folder = document_pdf_dir(document) / "docling_hierarchial"
    manifest_path = require_file(
        folder / "manifest.json",
        "Stage 4 must produce pdf/microsoft/docling_hierarchial/manifest.json first",
    )
    require_file(
        folder / "chunks.jsonl",
        "Stage 4 must produce pdf/microsoft/docling_hierarchial/chunks.jsonl first",
    )
    manifest = read_json(manifest_path)
    if manifest.get("source_sha256") != source_sha256:
        raise ValueError("Stage 4 chunks do not match the current PDF checksum")
    if not manifest.get("chunk_count"):
        raise ValueError("Stage 4 produced an empty canonical chunk set")
    result["chunks"] = manifest["chunk_count"]
    result["index_backend"] = backend
    result["retrieval_method"] = method
    result["existing_index"] = str(
        OUTPUT / "indexes" / f"{backend}-docling-hierarchical"
    )
    return result
