"""End-to-end reproducibility, isolation, and LLM-compiler tests for coverage_policy_kit."""

from __future__ import annotations

import ast
import json
import sys
import tempfile
import unittest
from pathlib import Path

PKG_SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(PKG_SRC))

from coverage_policy_kit import CoveragePolicyPipeline

RAW_POLICIES_DIR = Path("/Users/dc/geha/crawl_dir/raw/coverage-policies")


class FakeVisionClient:
    """Deterministic mock Vision LLM verifying Pass-1 (150 DPI) + Pass-2 (300 DPI crop)."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    def ask_json(self, system: str, prompt: str, png_bytes: bytes) -> dict:
        self.calls.append((prompt[:40], len(png_bytes)))
        if "verifying ONE zoomed 300-DPI table crop" in system:
            return {
                "section": "Billing",
                "kind": "data",
                "headers": ["Drug Name", "HCPCS Code", "Description"],
                "rows": [
                    {
                        "Drug Name": "Elrexfio",
                        "HCPCS Code": "J1323",
                        "Description": "Injection, elranatamab-bcmm, 1 mg",
                    }
                ],
                "corrections": ["verified J1323 at 300 DPI"],
            }
        return {
            "blocks": [
                {"type": "heading", "level": 1, "text": "Elrexfio (Elranatamab-bcmm)"},
                {
                    "type": "table",
                    "kind": "data",
                    "section": "Billing",
                    "bbox_norm": [50, 300, 950, 560],
                    "headers": ["Drug Name", "HCPCS Code", "Description"],
                    "rows": [
                        {
                            "Drug Name": "Elrexfio",
                            "HCPCS Code": "J1323",
                            "Description": "Injection, elranatamab-bcmm, 1 mg",
                        }
                    ],
                },
            ],
            "furniture": ["GEHA Coverage Policy"],
            "links": [],
        }


class TestCoveragePolicyKit(unittest.TestCase):
    def test_zero_outside_imports(self) -> None:
        """Guarantee no module inside coverage_policy_kit imports outside repo code."""
        allowed_third_party = {"pymupdf", "coverage_policy_kit"}
        stdlib = sys.stdlib_module_names
        pkg_dir = PKG_SRC / "coverage_policy_kit"
        for py in sorted(pkg_dir.glob("*.py")):
            tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        self.assertIn(top, stdlib | allowed_third_party, f"{py.name} imports {alias.name}")
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    top = node.module.split(".")[0]
                    self.assertIn(top, stdlib | allowed_third_party, f"{py.name} imports {node.module}")

    def test_preflight_35_pdfs(self) -> None:
        pipe = CoveragePolicyPipeline()
        reports = pipe.preflight_corpus(RAW_POLICIES_DIR)
        self.assertEqual(len(reports), 35)
        total_pages = sum(r.page_count for r in reports)
        ocr_pages = {r.document_id: r.ocr_pages for r in reports if r.ocr_pages}
        self.assertEqual(total_pages, 258)
        self.assertEqual(
            ocr_pages,
            {
                "geha-coverage-policy-datroway": [1, 2, 3, 4],
                "geha-coverage-policy-elrexfio": [1, 2, 3],
            },
        )

    def test_all_35_pdfs_reproducible_zero_errors_zero_llm_calls(self) -> None:
        pipe = CoveragePolicyPipeline()
        with tempfile.TemporaryDirectory() as tmp:
            summary = pipe.run_and_verify_corpus(RAW_POLICIES_DIR, out_root=Path(tmp))
            self.assertEqual(summary["total_pdfs"], 35)
            self.assertEqual(summary["failed_pdfs"], 0, f"Failures: {[d for d in summary['documents'] if not d['passed']]}")
            self.assertEqual(summary["passed_pdfs"], 35)
            self.assertEqual(summary["total_pages"], 258)
            self.assertEqual(summary["ocr_spec_pages_replayed"], 7)
            self.assertEqual(summary["total_llm_calls"], 0)
            # Verify HTML output actually written for both native and OCR pages
            self.assertTrue((Path(tmp) / "geha-coverage-policy-datroway" / "pages" / "page-001.html").is_file())
            self.assertTrue((Path(tmp) / "geha-coverage-policy-elrexfio" / "pages" / "page-002.html").is_file())
            self.assertTrue((Path(tmp) / "geha-coverage-policy-bendamustine" / "pages" / "page-001.html").is_file())

    def test_one_time_llm_compiler_then_zero_llm_replay(self) -> None:
        """Prove Pass-1 + Pass-2 LLM compilation pins specs once, then replays at 0 LLM calls."""
        with tempfile.TemporaryDirectory() as tmp:
            specs_copy = Path(tmp) / "specs"
            (specs_copy / "tables").mkdir(parents=True)
            (specs_copy / "ocr_pages").mkdir(parents=True)

            pipe = CoveragePolicyPipeline(specs_dir=specs_copy)
            elrexfio_pdf = RAW_POLICIES_DIR / "geha-coverage-policy-elrexfio.pdf"
            fake = FakeVisionClient()

            # First run: compiles 3 OCR pages (each page = Pass 1 + Pass 2 zoomed table crop = 2 calls -> 6 total)
            first = pipe.compile_ocr_specs(elrexfio_pdf, client=fake)
            self.assertEqual(first[0]["compiled_pages"], [1, 2, 3])
            self.assertEqual(first[0]["llm_calls"], 6)
            self.assertEqual(len(fake.calls), 6)

            # Second run: SHA-256 matches -> 0 LLM calls!
            second = pipe.compile_ocr_specs(elrexfio_pdf, client=fake)
            self.assertEqual(second[0]["compiled_pages"], [])
            self.assertEqual(second[0]["skipped_cached"], [1, 2, 3])
            self.assertEqual(second[0]["llm_calls"], 0)

            # Replay render: 0 LLM calls, deterministic HTML emitted
            doc = pipe.process_document(elrexfio_pdf, out_dir=Path(tmp) / "out")
            self.assertEqual(doc.llm_calls_made, 0)
            self.assertEqual(len(doc.pages), 3)
            self.assertTrue(all(p.extraction_method == "ocr_spec" for p in doc.pages))


if __name__ == "__main__":
    unittest.main(verbosity=2)
