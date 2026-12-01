"""Offline tests for full-page figure segmentation verification."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
import pymupdf

from .pipeline.figure_segmentation import (
    SegmentationVerificationError,
    _embedded_pdf_image_regions,
    segment_charts_and_figures,
)


def _region(*, y2: int) -> dict:
    return {
        "id": "r1",
        "kind": "chart",
        "title": "Figure 1",
        "reading_order": 1,
        "x1": 200,
        "y1": 300,
        "x2": 800,
        "y2": y2,
    }


class FigureSegmentationVerificationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.source = self.root / "source.png"
        Image.new("RGB", (1000, 1000), "white").save(self.source)

    def test_embedded_pdf_image_uses_exact_object_rectangle(self) -> None:
        visual = self.root / "visual.png"
        Image.new("RGB", (320, 400), "white").save(visual)
        document = pymupdf.open()
        page = document.new_page(width=200, height=300)
        page.insert_image(pymupdf.Rect(20, 50, 180, 250), filename=str(visual))
        document.save(self.root / "source.pdf")
        document.close()
        with pymupdf.open(self.root / "source.pdf") as reopened:
            reopened[0].get_pixmap(matrix=pymupdf.Matrix(2, 2), alpha=False).save(
                self.source
            )

        regions, evidence = _embedded_pdf_image_regions(self.source)

        self.assertEqual(len(regions), 1)
        self.assertEqual(evidence[0]["pdf_rect_points"], [20.0, 50.0, 180.0, 250.0])
        self.assertEqual(evidence[0]["pixel_box"], [39, 99, 361, 501])

    def test_strict_geometry_does_not_invent_box_without_pdf_object(self) -> None:
        output = self.root / "segments"
        with patch(
            "crawl_dir.src.pipeline.figure_segmentation.ask_model_json"
        ) as model_call:
            result = segment_charts_and_figures(
                self.source,
                output,
                "test-model",
                require_pdf_object_geometry=True,
            )

        model_call.assert_not_called()
        self.assertEqual(result["regions"], [])
        audit = json.loads((output / "segmentation-verification.json").read_text())
        self.assertEqual(audit["method"], "pymupdf_no_qualifying_embedded_image")

    def test_corrected_box_is_reverified_before_crop_is_created(self) -> None:
        initial = _region(y2=500)
        corrected = _region(y2=700)
        unsolicited_match_change = _region(y2=900)
        responses = [
            {"reason": "initial", "regions": [initial]},
            {
                "verdict": "mismatch",
                "reason": "The bottom of the chart is clipped.",
                "regions": [corrected],
            },
            {
                "verdict": "match",
                "reason": "The complete chart is tightly enclosed.",
                "regions": [unsolicited_match_change],
            },
            {
                "verdict": "match",
                "reason": "The changed geometry is now visibly verified.",
                "regions": [unsolicited_match_change],
            },
        ]

        with patch(
            "crawl_dir.src.pipeline.figure_segmentation.ask_model_json",
            side_effect=responses,
        ):
            result = segment_charts_and_figures(
                self.source, self.root / "segments", "test-model"
            )

        region = result["regions"][0]
        self.assertEqual(region["pixel_box"], [200, 300, 800, 900])
        with Image.open(self.root / "segments" / region["image"]) as crop:
            self.assertEqual(crop.size, (600, 600))
        audit = json.loads(
            (self.root / "segments" / "segmentation-verification.json").read_text()
        )
        self.assertEqual(audit["status"], "passed")
        self.assertEqual(audit["schema_version"], 4)
        self.assertEqual(
            result["segmentation_verification"]["version"], 4
        )
        self.assertEqual(
            [item["verdict"] for item in audit["iterations"]],
            ["mismatch", "mismatch", "match"],
        )

    def test_unverified_geometry_fails_without_creating_crop(self) -> None:
        initial = _region(y2=500)
        corrected = _region(y2=700)
        responses = [
            {"reason": "initial", "regions": [initial]},
            *[
                {
                    "verdict": "mismatch",
                    "reason": "The geometry is still incomplete.",
                    "regions": [corrected],
                }
                for _ in range(4)
            ],
        ]
        output = self.root / "segments"

        with patch(
            "crawl_dir.src.pipeline.figure_segmentation.ask_model_json",
            side_effect=responses,
        ), self.assertRaises(SegmentationVerificationError):
            segment_charts_and_figures(self.source, output, "test-model")

        self.assertFalse(list(output.glob("figure-*.png")))
        audit = json.loads((output / "segmentation-verification.json").read_text())
        self.assertEqual(audit["status"], "failed")


if __name__ == "__main__":
    unittest.main()
