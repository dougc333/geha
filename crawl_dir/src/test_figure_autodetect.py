"""Offline tests for figure_autodetect. Run: .venv/bin/python -m unittest crawl_dir.src.test_figure_autodetect"""

import unittest

import pymupdf

from . import figure_autodetect as fa


def chart_page(doc):
    page = doc.new_page()
    page.insert_text((72, 160), "Figure 1 Coverage grew each year", fontsize=12)
    for i in range(6):
        page.draw_rect(pymupdf.Rect(90 + i * 30, 300 - i * 25, 110 + i * 30, 320), fill=(0.2, 0.4, 0.8))
    page.insert_text((72, 340), "Source: test data", fontsize=8)
    page.insert_text((72, 500), "Plain paragraph text. " * 6, fontsize=10)
    return page


class AutodetectTests(unittest.TestCase):
    def test_chart_with_caption_found_and_paragraph_ignored(self):
        doc = pymupdf.open()
        regions = fa.detect_regions(chart_page(doc))
        self.assertEqual(len(regions), 1)
        r = regions[0]
        self.assertEqual(r["kind"], "chart")
        self.assertTrue(r["title"].startswith("Figure 1"))
        x0, y0, x1, y1 = r["box_pt"]
        self.assertLess(y0, 155)         # caption above is inside the box
        self.assertGreater(y1, 335)      # source note below is inside the box
        self.assertLess(y1, 400)         # paragraph at y=500 is not
        self.assertTrue(0 <= r["x1"] < r["x2"] <= 1000 and 0 <= r["y1"] < r["y2"] <= 1000)

    def test_text_only_page_has_no_regions(self):
        doc = pymupdf.open()
        doc.new_page().insert_text((72, 100), "Only words here. " * 10, fontsize=11)
        self.assertEqual(fa.detect_regions(doc[0]), [])

    def test_full_page_background_is_not_a_figure(self):
        doc = pymupdf.open()
        page = doc.new_page()
        page.draw_rect(page.rect, fill=(0.9, 0.95, 0.9))
        page.insert_text((72, 100), "Text on a tinted page. " * 5, fontsize=11)
        self.assertEqual(fa.detect_regions(page), [])


if __name__ == "__main__":
    unittest.main()
