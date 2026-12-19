"""Command-line interface for coverage-policy-kit."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .llm_compiler import LLMConfig
from .pipeline import CoveragePolicyPipeline


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="coverage-policy",
        description="Reproducible PDF-to-HTML/JSON pipeline for GEHA coverage policies.",
    )
    ap.add_argument("--specs-dir", type=Path, default=None, help="Override bundled specs directory")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_pre = sub.add_parser("preflight", help="$0 PyMuPDF triage (native vs OCR pages)")
    p_pre.add_argument("target", type=Path, help="PDF file or directory of PDFs")

    p_cmp = sub.add_parser("compile-ocr", help="1-time Vision LLM compilation for OCR pages")
    p_cmp.add_argument("target", type=Path, help="PDF file or directory of PDFs")
    p_cmp.add_argument("--provider", choices=["anthropic", "openai_compatible"], default=None)
    p_cmp.add_argument("--model", default=None)
    p_cmp.add_argument("--force", action="store_true", help="Recompile even if matching SHA-256 spec exists")

    p_ren = sub.add_parser("render", help="Deterministically render PDF -> HTML/MD/JSON")
    p_ren.add_argument("pdf", type=Path)
    p_ren.add_argument("out_dir", type=Path)
    p_ren.add_argument("--allow-llm", action="store_true")

    p_ver = sub.add_parser("verify-all", help="Process & verify all PDFs in a directory")
    p_ver.add_argument("pdf_dir", type=Path)
    p_ver.add_argument("--out-dir", type=Path, default=None)
    p_ver.add_argument("--allow-llm", action="store_true")

    args = ap.parse_args(argv)
    pipe = CoveragePolicyPipeline(specs_dir=args.specs_dir)

    if args.cmd == "preflight":
        reports = (
            pipe.preflight_corpus(args.target)
            if args.target.is_dir()
            else [pipe.preflight_pdf(args.target)]
        )
        summary = {
            "pdfs": len(reports),
            "total_pages": sum(r.page_count for r in reports),
            "native_pages": sum(len(r.native_pages) for r in reports),
            "ocr_pages": sum(len(r.ocr_pages) for r in reports),
            "flagged": [
                {"document_id": r.document_id, "ocr_pages": r.ocr_pages}
                for r in reports
                if r.ocr_pages
            ],
        }
        print(json.dumps(summary, indent=2))
        return 0

    if args.cmd == "compile-ocr":
        cfg = LLMConfig.from_env(provider=args.provider, model=args.model)
        res = pipe.compile_ocr_specs(args.target, llm=cfg, force=args.force)
        print(json.dumps(res, indent=2))
        return 0

    if args.cmd == "render":
        doc = pipe.process_document(args.pdf, out_dir=args.out_dir, allow_llm_compile=args.allow_llm)
        vr = pipe.verify_document(doc)
        print(json.dumps({"document": doc.to_dict(), "verify": vr.to_dict()}, indent=2))
        return 0 if vr.passed else 1

    if args.cmd == "verify-all":
        summary = pipe.run_and_verify_corpus(
            args.pdf_dir, out_root=args.out_dir, allow_llm_compile=args.allow_llm
        )
        print(json.dumps(summary, indent=2))
        return 0 if summary["failed_pdfs"] == 0 else 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
