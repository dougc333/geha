"""High-level reproducible API for the 35 GEHA coverage-policy PDFs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pymupdf

from .llm_compiler import LLMConfig, VisionClient, compile_ocr_specs_for_pdf
from .models import CompiledDocument, CompiledPage, PreflightReport, VerifyResult
from .native_extractor import extract_native_page_blocks, extract_native_tables
from .preflight import preflight_pdf
from .renderer import render_page_html, render_page_markdown, render_standalone_table_html
from .verifier import verify_document


def default_specs_dir() -> Path:
    return Path(__file__).resolve().parent / "specs"


class CoveragePolicyPipeline:
    """Self-contained reproducible PDF-to-HTML/JSON pipeline.

    - Native pages (251/258 across 33 PDFs): $0 deterministic PyMuPDF extraction.
    - OCR pages (7/258 across datroway & elrexfio): replays SHA-256-pinned specs
      in ``specs/ocr_pages/`` at $0 with 0 LLM calls and 0 visual correction loops.
    - New/updated OCR pages: run ``compile_ocr_specs()`` ONCE (Pass-1 150-DPI +
      Pass-2 300-DPI zoomed table crops) to pin deterministic specs forever.
    """

    def __init__(self, specs_dir: Path | None = None):
        self.specs_dir = Path(specs_dir) if specs_dir else default_specs_dir()
        self.table_specs_dir = self.specs_dir / "tables"
        self.ocr_specs_dir = self.specs_dir / "ocr_pages"

    # ------------------------------------------------------------------ preflight
    def preflight_pdf(self, pdf_path: Path, document_id: str | None = None) -> PreflightReport:
        return preflight_pdf(Path(pdf_path), document_id=document_id)

    def preflight_corpus(self, pdf_dir: Path) -> list[PreflightReport]:
        return [self.preflight_pdf(p) for p in sorted(Path(pdf_dir).glob("*.pdf"))]

    # ------------------------------------------------------------------ 1-time LLM compile
    def compile_ocr_specs(
        self,
        pdf_or_dir: Path,
        *,
        llm: LLMConfig | None = None,
        client: VisionClient | None = None,
        force: bool = False,
    ) -> list[dict[str, Any]]:
        """Run 1-time Vision LLM compilation on any OCR pages lacking a matching SHA-256 spec."""
        target = Path(pdf_or_dir)
        pdfs = sorted(target.glob("*.pdf")) if target.is_dir() else [target]
        results = []
        for pdf in pdfs:
            results.append(
                compile_ocr_specs_for_pdf(
                    pdf,
                    self.ocr_specs_dir,
                    llm_config=llm,
                    client=client,
                    force=force,
                )
            )
        return results

    # ------------------------------------------------------------------ spec lookup
    def load_ocr_page_spec(self, document_id: str, pno: int, expected_sha256: str) -> tuple[dict[str, Any] | None, Path]:
        spec_file = self.ocr_specs_dir / document_id / f"page-{pno:03d}.json"
        if not spec_file.is_file():
            return None, spec_file
        spec = json.loads(spec_file.read_text(encoding="utf-8"))
        if spec.get("source_sha256") != expected_sha256:
            raise ValueError(
                f"OCR spec {spec_file} is pinned to source_sha256={spec.get('source_sha256')!r}, "
                f"but PDF has {expected_sha256!r}. Re-run compile_ocr_specs(..., force=True)."
            )
        return spec, spec_file

    def load_table_spec(self, document_id: str) -> dict[str, Any]:
        spec_file = self.table_specs_dir / f"{document_id}.json"
        if not spec_file.is_file():
            raise FileNotFoundError(f"No table spec found at {spec_file}")
        return json.loads(spec_file.read_text(encoding="utf-8"))

    # ------------------------------------------------------------------ deterministic replay
    def process_document(
        self,
        pdf_path: Path,
        *,
        document_id: str | None = None,
        out_dir: Path | None = None,
        allow_llm_compile: bool = False,
        llm: LLMConfig | None = None,
        client: VisionClient | None = None,
    ) -> CompiledDocument:
        """Process one PDF into HTML, Markdown, and JSON tables (0 LLM calls when specs exist)."""
        pdf_path = Path(pdf_path)
        pf = self.preflight_pdf(pdf_path, document_id=document_id)
        doc_id = pf.document_id
        ocr_set = set(pf.ocr_pages)
        llm_calls = 0

        if ocr_set and allow_llm_compile:
            res = compile_ocr_specs_for_pdf(
                pdf_path,
                self.ocr_specs_dir,
                llm_config=llm,
                client=client,
                document_id=doc_id,
                force=False,
            )
            llm_calls += int(res["llm_calls"])

        # 1. Native pages: $0 PyMuPDF table extraction
        native = extract_native_tables(pdf_path, skip_pages=ocr_set)
        all_tables: list[dict[str, Any]] = list(native["tables"])
        all_excluded: list[dict[str, Any]] = list(native["excluded"])

        excluded_by_page: dict[int, list[dict[str, Any]]] = {}
        for ex in all_excluded:
            excluded_by_page.setdefault(ex["page"], []).append(ex)

        # 2. Assemble every page (native or pinned OCR spec) & render identical HTML/MD
        compiled_pages: list[CompiledPage] = []
        asset_dir = (Path(out_dir) / "assets") if out_dir else None

        with pymupdf.open(pdf_path) as pdf:
            for pno, page in enumerate(pdf, 1):
                if pno in ocr_set:
                    spec, spec_path = self.load_ocr_page_spec(doc_id, pno, pf.source_sha256)
                    if spec is None:
                        raise FileNotFoundError(
                            f"Page {pno} of {doc_id} requires OCR, and no pinned spec exists at {spec_path}. "
                            "Call compile_ocr_specs() once or pass allow_llm_compile=True."
                        )
                    blocks = list(spec.get("blocks", []))
                    furniture = list(spec.get("furniture", []))
                    links = list(spec.get("links", []))
                    method = "ocr_llm" if llm_calls > 0 else "ocr_spec"

                    # Collect tables from OCR spec into the unified document table list
                    for blk in blocks:
                        if blk.get("type") != "table":
                            continue
                        kind = blk.get("kind", "data")
                        if kind != "data":
                            all_excluded.append(
                                {
                                    "page": pno,
                                    "reason": kind,
                                    "bbox_norm": blk.get("bbox_norm", []),
                                    "headers": blk.get("headers", []),
                                    "rows": blk.get("rows", []),
                                }
                            )
                        else:
                            all_tables.append(
                                {
                                    "table_id": f"table-{len(all_tables) + 1:03d}",
                                    "page": pno,
                                    "pages": [pno],
                                    "section": blk.get("section", ""),
                                    "bbox_norm": blk.get("bbox_norm", []),
                                    "headers": blk.get("headers", []),
                                    "rows": blk.get("rows", []),
                                    "dropped_rows": [],
                                    "repairs": [],
                                    "extraction_method": method,
                                }
                            )

                    page_html = render_page_html(
                        pno,
                        blocks,
                        furniture,
                        links,
                        extraction_method=method,
                    )
                    page_md = render_page_markdown(blocks)
                    compiled_pages.append(
                        CompiledPage(
                            page=pno,
                            extraction_method=method,
                            blocks=blocks,
                            furniture=furniture,
                            links=links,
                            repairs=[],
                            html=page_html,
                            markdown=page_md,
                            spec_path=str(spec_path),
                        )
                    )
                else:
                    data = extract_native_page_blocks(
                        page,
                        pno,
                        native["tables"],
                        excluded_by_page.get(pno, []),
                    )
                    page_html = render_page_html(
                        pno,
                        data["blocks"],
                        data["furniture"],
                        data["links"],
                        extraction_method="native",
                        page=page,
                        asset_dir=asset_dir,
                    )
                    page_md = render_page_markdown(data["blocks"])
                    compiled_pages.append(
                        CompiledPage(
                            page=pno,
                            extraction_method="native",
                            blocks=data["blocks"],
                            furniture=data["furniture"],
                            links=data["links"],
                            repairs=data["repairs"],
                            html=page_html,
                            markdown=page_md,
                        )
                    )

        # Keep tables & excluded sorted cleanly by page number and renumber table_id
        all_tables.sort(key=lambda t: t["page"])
        for idx, t in enumerate(all_tables, 1):
            t["table_id"] = f"table-{idx:03d}"
        all_excluded.sort(key=lambda e: (e["page"], e.get("reason", "")))

        doc = CompiledDocument(
            document_id=doc_id,
            source_name=pdf_path.name,
            source_sha256=pf.source_sha256,
            page_count=pf.page_count,
            native_pages=pf.native_pages,
            ocr_pages=pf.ocr_pages,
            tables=all_tables,
            excluded=all_excluded,
            pages=compiled_pages,
            llm_calls_made=llm_calls,
        )

        if out_dir is not None:
            self._write_outputs(doc, Path(out_dir))

        return doc

    def _write_outputs(self, doc: CompiledDocument, out_dir: Path) -> None:
        out_dir.mkdir(parents=True, exist_ok=True)
        pages_dir = out_dir / "pages"
        tables_dir = out_dir / "tables"
        pages_dir.mkdir(exist_ok=True)
        tables_dir.mkdir(exist_ok=True)

        full_md_parts: list[str] = []
        for cp in doc.pages:
            (pages_dir / f"page-{cp.page:03d}.html").write_text(cp.html, encoding="utf-8")
            (pages_dir / f"page-{cp.page:03d}.md").write_text(cp.markdown, encoding="utf-8")
            full_md_parts.append(f"<!-- Page {cp.page} ({cp.extraction_method}) -->\n\n{cp.markdown}")

        for tbl in doc.tables:
            (tables_dir / f"{tbl['table_id']}.json").write_text(
                json.dumps(tbl, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )
            (tables_dir / f"{tbl['table_id']}.html").write_text(
                render_standalone_table_html(tbl, doc.source_name), encoding="utf-8"
            )

        (out_dir / "document.md").write_text("\n\n".join(full_md_parts), encoding="utf-8")
        (out_dir / "extraction.json").write_text(
            json.dumps(doc.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    # ------------------------------------------------------------------ verify
    def verify_document(self, doc: CompiledDocument) -> VerifyResult:
        spec = self.load_table_spec(doc.document_id)
        return verify_document(doc, spec)

    def run_and_verify_corpus(
        self,
        pdf_dir: Path,
        out_root: Path | None = None,
        *,
        allow_llm_compile: bool = False,
        llm: LLMConfig | None = None,
        client: VisionClient | None = None,
    ) -> dict[str, Any]:
        """Process and verify every PDF in pdf_dir; returns aggregate 0-error summary."""
        pdfs = sorted(Path(pdf_dir).glob("*.pdf"))
        results: list[dict[str, Any]] = []
        passed = 0
        total_pages = 0
        total_tables = 0
        total_llm_calls = 0
        ocr_pages_replayed = 0

        for pdf in pdfs:
            out_dir = (Path(out_root) / pdf.stem) if out_root else None
            doc = self.process_document(
                pdf,
                out_dir=out_dir,
                allow_llm_compile=allow_llm_compile,
                llm=llm,
                client=client,
            )
            vr = self.verify_document(doc)
            if vr.passed:
                passed += 1
            total_pages += doc.page_count
            total_tables += len(doc.tables)
            total_llm_calls += doc.llm_calls_made
            ocr_pages_replayed += len(vr.ocr_spec_pages_used)
            results.append(
                {
                    "document_id": doc.document_id,
                    "pages": doc.page_count,
                    "tables": len(doc.tables),
                    "ocr_pages": doc.ocr_pages,
                    "llm_calls": doc.llm_calls_made,
                    "passed": vr.passed,
                    "hard_errors": vr.hard_errors,
                    "waived_count": len(vr.waived),
                }
            )

        return {
            "total_pdfs": len(pdfs),
            "passed_pdfs": passed,
            "failed_pdfs": len(pdfs) - passed,
            "total_pages": total_pages,
            "ocr_spec_pages_replayed": ocr_pages_replayed,
            "total_tables": total_tables,
            "total_llm_calls": total_llm_calls,
            "documents": results,
        }
