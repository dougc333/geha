"""Regression tests for checksum-bound page and full-Markdown chunk approval."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import approval_gate
from common import write_json


def main():
    with TemporaryDirectory() as temporary:
        root = Path(temporary)
        pdf = root / "pdf"
        document_pdf = pdf / "microsoft"
        output = root / "output" / "microsoft"
        document_pdf.mkdir(parents=True)
        output.mkdir(parents=True)
        source = pdf / "microsoft.pdf"
        markdown = document_pdf / "microsoft.md"
        source.write_bytes(b"%PDF-test")
        markdown.write_text("# Verified document\n", encoding="utf-8")
        write_json(output / "detection.json", {"pages": 3})

        with (
            patch.object(approval_gate, "source_pdf", return_value=source),
            patch.object(approval_gate, "doc_dir", return_value=output),
            patch.object(
                approval_gate,
                "document_pdf_artifact",
                side_effect=lambda document, suffix: document_pdf /
                (f"{document}.md" if suffix == "markdown" else f"{document}-{suffix}"),
            ),
        ):
            approval_gate.cached_digest.cache_clear()
            source_hash = approval_gate.file_digest(source)
            markdown_hash = approval_gate.file_digest(markdown)
            write_json(document_pdf / "microsoft-approvals.json", {
                "source_sha256": source_hash,
                "pages": [
                    {"page": 1, "approved": True},
                    {"page": 2, "approved": False},
                    {"page": 3, "approved": True},
                ],
            })
            status = approval_gate.document_approval_status("microsoft")
            assert not status["approved"] and status["pending_pages"] == [2]

            page_metadata = approval_gate.read_json(document_pdf / "microsoft-approvals.json")
            page_metadata["pages"][1]["approved"] = True
            write_json(document_pdf / "microsoft-approvals.json", page_metadata)
            status = approval_gate.require_document_approval("microsoft")
            assert status["approved_by"] == "pages"

            page_metadata["pages"][1]["approved"] = False
            write_json(document_pdf / "microsoft-approvals.json", page_metadata)
            write_json(document_pdf / "microsoft-md-approval.json", {
                "approved": True,
                "source_sha256": source_hash,
                "markdown_sha256": markdown_hash,
            })
            status = approval_gate.require_document_approval("microsoft")
            assert status["approved_by"] == "markdown"

            markdown.write_text("# Changed after approval\n", encoding="utf-8")
            status = approval_gate.document_approval_status("microsoft")
            assert not status["approved"] and not status["markdown_approved"]
        print("Verified all-pages OR checksum-bound full-Markdown approval gating.")


if __name__ == "__main__":
    main()
