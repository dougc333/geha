"""Unit & handler tests for 5-tier raw_analysis and stats_server raw-analysis endpoints."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import pymupdf
from aiohttp.test_utils import make_mocked_request

from crawl_dir.src.pipeline.raw_analysis import (
    build_ingestion_schedule,
    load_cached_raw_analysis,
    run_raw_corpus_analysis,
)
from crawl_dir.src.stats_server import (
    create_app,
    get_raw_analysis,
    get_raw_json_artifact,
    patch_raw_review,
    post_raw_analysis_scan,
    post_raw_schedule,
)


def _make_pdf(path: Path, pages: list[str], *, metadata_title: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    if metadata_title:
        doc.set_metadata({"title": metadata_title})
    for txt in pages:
        page = doc.new_page()
        page.insert_textbox(pymupdf.Rect(50, 50, 560, 740), txt, fontsize=11)
    doc.save(path)
    doc.close()


class _JsonBodyRequest:
    """Wrap aiohttp make_mocked_request with async json() body support."""

    def __init__(self, base_req, payload: dict | None = None):
        self._base = base_req
        self._payload = payload or {}
        self.can_read_body = payload is not None

    def __getattr__(self, name: str):
        return getattr(self._base, name)

    async def json(self):
        return self._payload


class TestRawAnalysisPipeline(unittest.TestCase):
    def test_5_tier_dedup_shingling_and_material_diff_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            crawl = Path(tmp) / "crawl_dir"
            raw = crawl / "raw"
            reports = crawl / "reports" / "raw-analysis"

            base_text = (
                "GEHA Medical Coverage Policy 2025. Universal Approval Criteria for "
                "Bendamustine HCPCS J9033 infusion therapy. Member copay is $20 per visit "
                "when prior authorization is documented by the treating oncologist and clinical "
                "notes confirm diagnosis of chronic lymphocytic leukemia or indolent B-cell lymphoma."
            )
            rev_text = base_text.replace("2025", "2026").replace("$20", "$35")

            # 1. Two byte-exact duplicates
            _make_pdf(raw / "coverage-policies" / "policy-a.pdf", [base_text])
            (raw / "coverage-policies" / "policy-a-copy.pdf").write_bytes(
                (raw / "coverage-policies" / "policy-a.pdf").read_bytes()
            )
            # 2. Same text, different PDF metadata -> Tier 2 canonical text dup
            _make_pdf(raw / "coverage-policies" / "policy-a-reexport.pdf", [base_text], metadata_title="Re-export")
            # 3. Near-dup revision with material year/copay diff -> Tier 4 shingling + material diff guard
            _make_pdf(raw / "coverage-policies" / "policy-a-2026.pdf", [rev_text])
            # 4. Non-PDF clutter in raw/
            (raw / "forms").mkdir(parents=True, exist_ok=True)
            (raw / "forms" / "helper.json").write_text("{}", encoding="utf-8")

            res = run_raw_corpus_analysis(crawl, reports, shingle_k=5, min_jaccard=0.25, min_containment=0.5)
            summary = res["analysis"]["summary"]
            self.assertEqual(summary["total_pdfs"], 4)
            self.assertEqual(summary["exact_dup_groups"], 1)
            self.assertEqual(summary["canonical_text_dup_groups"], 1)
            self.assertEqual(summary["non_pdf_artifacts"], 1)

            # Check material diff warning fired on 2025/$20 vs 2026/$35
            mat_pairs = [
                p
                for p in res["shingle_pairs"]
                if "coverage-policies/policy-a-2026.pdf" in (p["file_a"], p["file_b"]) and p["material_diff_warning"]
            ]
            self.assertTrue(len(mat_pairs) >= 1)
            self.assertIn("money", mat_pairs[0]["material_diffs"])
            self.assertIn("years", mat_pairs[0]["material_diffs"])

            # Verify LPT scheduler skips exact dup automatically
            sched = build_ingestion_schedule(res["analysis"]["files"], {}, workers=2, shard_size=10)
            skip_q = next(q for q in sched["queues"] if q["queue"] == "tq-skip-dup")
            self.assertEqual(skip_q["pdf_count"], 1)


class TestStatsServerRawApi(unittest.IsolatedAsyncioTestCase):
    async def test_scan_review_schedule_and_json_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            crawl = root / "crawl_dir"
            (crawl / "runs").mkdir(parents=True)
            (crawl / "stats").mkdir(parents=True)
            reports = crawl / "reports" / "raw-analysis"
            _make_pdf(
                crawl / "raw" / "medical" / "doc1.pdf",
                ["GEHA 2026 medical benefits summary covering hospital stays and outpatient care. " * 6],
            )
            app = create_app(crawl / "runs", crawl / "stats", crawl_root=crawl, reports_root=reports)

            # Initially 204 before scan
            r0 = await get_raw_analysis(make_mocked_request("GET", "/api/raw-analysis", app=app))
            self.assertEqual(r0.status, 204)

            # POST scan
            req_scan = _JsonBodyRequest(
                make_mocked_request("POST", "/api/raw-analysis/scan", app=app),
                {"shingle_k": 5},
            )
            r1 = await post_raw_analysis_scan(req_scan)
            self.assertEqual(r1.status, 200)
            body = json.loads(r1.text)
            self.assertEqual(body["analysis"]["summary"]["total_pdfs"], 1)

            # GET cached
            r2 = await get_raw_analysis(make_mocked_request("GET", "/api/raw-analysis", app=app))
            self.assertEqual(r2.status, 200)

            # PATCH review decision -> updates schedule automatically
            req_rev = _JsonBodyRequest(
                make_mocked_request("PATCH", "/api/raw-analysis/review", app=app),
                {"rel_path": "medical/doc1.pdf", "status": "duplicate_skip", "note": "test skip"},
            )
            r3 = await patch_raw_review(req_rev)
            self.assertEqual(r3.status, 200)
            rev = json.loads(r3.text)
            self.assertEqual(rev["decisions"]["medical/doc1.pdf"]["status"], "duplicate_skip")
            skip_q = next(q for q in rev["schedule"]["queues"] if q["queue"] == "tq-skip-dup")
            self.assertEqual(skip_q["pdf_count"], 1)

            # POST schedule recompute
            req_sched = _JsonBodyRequest(
                make_mocked_request("POST", "/api/raw-analysis/schedule", app=app),
                {"workers": 8, "shard_size": 15},
            )
            r4 = await post_raw_schedule(req_sched)
            self.assertEqual(r4.status, 200)
            self.assertEqual(json.loads(r4.text)["params"]["workers"], 8)

            # GET raw JSON artifact
            r5 = await get_raw_json_artifact(
                make_mocked_request(
                    "GET",
                    "/api/raw-analysis/json/review_decisions",
                    match_info={"name": "review_decisions"},
                    app=app,
                )
            )
            self.assertEqual(r5.status, 200)
            self.assertEqual(json.loads(r5.text)["count"], 1)
            self.assertIsNotNone(load_cached_raw_analysis(reports))


if __name__ == "__main__":
    unittest.main(verbosity=2)
