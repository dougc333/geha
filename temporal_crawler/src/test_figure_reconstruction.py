"""No-network regression test for the figure correction and approval gates."""
from pathlib import Path
import tempfile
from unittest.mock import patch

import pymupdf as fitz
from PIL import Image, ImageDraw

import figure_reconstruction as figures
from common import write_json


def test_correction_loop_and_deterministic_spec():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        source = root / "page.pdf"
        out = root / "result"
        document = fitz.open()
        page = document.new_page(width=300, height=200)
        page.draw_rect((20, 20, 280, 180))
        page.insert_text((35, 50), "Revenue 2026")
        document.save(source)
        document.close()

        calls = []

        def fake_model(system, content, model="fake", schema=None):
            calls.append(bool(schema))
            if schema:
                if calls.count(True) % 2 == 0:
                    return '{"verdict":"match","error_count":0,"issues":[],"summary":"ok"}'
                return '{"verdict":"mismatch","error_count":1,"issues":["label"],"summary":"fix"}'
            return ("<!doctype html><html><body><h1>Revenue 2026</h1>"
                    "<svg width='250' height='120'><rect width='200' height='80'/></svg>"
                    "<table><tr><th>Year</th><th>Value</th></tr>"
                    "<tr><td>2026</td><td>10</td></tr></table></body></html>")

        def fake_render(html_path, png_path, width, height, device_scale_factor=2):
            image = Image.new("RGB", (max(100, width * 2), max(100, height * 2)), "white")
            ImageDraw.Draw(image).rectangle((20, 20, 150, 90), fill="#224488")
            image.save(png_path)

        report = figures.run_figure_pair(
            source, fitz.Rect(20, 20, 280, 180), out, lambda _: None,
            model="fake", call_model=fake_model, renderer=fake_render,
        )
        report.update(seconds=1.0, path="test/result")
        write_json(out / "verification.json", report)
        box = {"id": "figure-01", "kind": "figure", "bbox": [20, 20, 280, 180]}
        with patch.object(figures, "render_html", fake_render):
            reconstruction = figures.approve_reconstruction(out, "microsoft", 1, box, True)
            final = figures.approve_spec(out, True)

        assert report["status"] == "passed"
        assert report["mode_results"]["visual"]["selected_iteration"] == 2
        assert report["mode_results"]["text"]["selected_iteration"] == 2
        assert reconstruction["spec_verification"]["status"] == "passed"
        assert reconstruction["spec_verification"]["uses_llm"] is False
        assert final["spec_approval"]["approved"] is True


if __name__ == "__main__":
    test_correction_loop_and_deterministic_spec()
    print("ok")
