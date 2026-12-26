"""Regression tests for drawing, saving, and navigating PDF regions."""
import shutil
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import uvicorn
from playwright.sync_api import expect, sync_playwright
from temporalio.client import WorkflowExecutionStatus

import common
import review


def main():
    common.local_cache()
    with TemporaryDirectory(dir=common.OUTPUT) as temporary:
        output = Path(temporary)
        original = common.doc_dir("microsoft")
        fixture = output / "microsoft"
        fixture.mkdir()
        source = common.read_json(original / "detection.json")
        common.write_json(fixture / "detection.json", {**source, "pages": 35})
        for number in (1, 7, 8, 9, 30, 31, 33, 34, 35):
            page = f"page-{number:04}"
            target = fixture / "pages" / page
            target.mkdir(parents=True)
            for name in ("source.png", "detected.json"):
                shutil.copyfile(original / "pages" / page / name, target / name)
        seed_box_navigation(fixture)
        def spec(table, bbox, rows, columns, text):
            return {"id": f"page-0034-table-{table}", "document": "microsoft", "page": 34, "table": table, "title": "", "bbox": bbox,
                    "rows": rows, "columns": columns, "checks": [], "source": {"sha256": ""}, "currency_signs_moved": 0,
                    "made_by": {"docling": "test", "file": "src/table_specs.py", "function": "read_tables", "line": 1},
                    "cells": [{"row": 0, "column": 0, "row_span": 1, "column_span": 1, "header": False, "text": text, "bbox": None}]}

        specs = [spec(1, [40, 80, 520, 275], 6, 4, "Sample financial statement"), spec(2, [40, 400, 520, 550], 4, 3, "Second table")]
        describe = AsyncMock(return_value=SimpleNamespace(status=WorkflowExecutionStatus.RUNNING))
        review.app.state.temporal = Mock(start_workflow=AsyncMock(),
                                         get_workflow_handle=Mock(return_value=SimpleNamespace(describe=describe)))
        server = uvicorn.Server(uvicorn.Config(review.app, host="127.0.0.1", port=4191,
                                               lifespan="off", log_level="error"))
        with (patch.object(common, "OUTPUT", output),
              patch.object(review, "OUTPUT", output),
              patch.object(review, "active_documents", return_value=["microsoft"]),
              patch.object(review, "saved_specs", lambda document, page=None: [item for item in specs if page in (None, item["page"])]),
              patch.object(review, "check_origin")):
            thread = threading.Thread(target=server.run, daemon=True)
            thread.start()
            try:
                for _ in range(100):
                    if server.started:
                        break
                    time.sleep(.05)
                assert server.started, "Review regression server did not start"
                verify(fixture)
                verify_box_navigation(fixture)
                verify_review_queues(fixture)
                verify_document_drawing(fixture)
            finally:
                server.should_exit = True
                thread.join(5)


def seed_box_navigation(fixture):
    def region(id, bbox):
        return {"id": id, "kind": "table", "evidence": "manual", "bbox": bbox}

    page30 = fixture / "pages" / "page-0030"
    box = region("table-test-a", [25, 64, 583, 270])
    common.write_json(page30 / "review.json", {"revision": 1, "approved": True, "boxes": [box]})
    result = page30 / "extractions" / "1" / box["id"]
    common.write_json(result / "verification.json", {
        "status": "no-table-cells", "rows": 0, "seconds": .04, "iterations": [],
        "path": str(result.relative_to(fixture.parent)),
    })
    page35 = fixture / "pages" / "page-0035"
    detected = common.read_json(page35 / "detected.json")
    common.write_json(page35 / "detected.json", {**detected, "boxes": [
        region("table-test-b", [25, 50, 500, 150]),
        region("table-test-c", [25, 605, 500, 730]),
    ]})


def verify(fixture):
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        page = browser.new_page(viewport={"width": 1400, "height": 1050})
        page.add_init_script("Object.defineProperty(Crypto.prototype, 'randomUUID', {value: undefined})")
        page.goto("http://127.0.0.1:4191/")
        expect(page.get_by_text("Box detector: PyMuPDF")).to_have_count(0)
        page.get_by_role("button", name="Page 7 1 boxes").click()
        expect(page.get_by_role("heading", name="Source page 7")).to_be_visible()
        expect(page.locator(".items").get_by_text("PyMuPDF", exact=False)).to_be_visible()
        page.get_by_role("button", name="Delete selected").click()
        expect(page.get_by_role("button", name="Page 7 Unsaved edits")).to_be_visible()

        pane = page.locator(".sheetwrap")
        target = page.locator('[data-page="9"] .sheet')
        # Use a wheel event, as emitted by a trackpad, to show the top of page 9
        # while page 8 still occupies the selection point in the scroll pane.
        distance = pane.evaluate(
            'pane => pane.querySelector(\'[data-page="9"]\').offsetTop - pane.scrollTop - 420'
        )
        pane.hover()
        page.mouse.wheel(0, distance)
        expect(page.get_by_role("heading", name="Source page 8")).to_be_visible()
        page.get_by_role("button", name="Redraw mode", exact=True).click()
        expect(target).to_have_css("cursor", "crosshair")
        frame = target.bounding_box()
        assert frame and frame["y"] + 170 < 1050
        x, y = frame["x"] + 60, frame["y"] + 43
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x + 200, y + 100, steps=8)
        expect(target.locator(".preview")).to_be_visible()
        page.mouse.up()
        expect(page.get_by_role("heading", name="Source page 9")).to_be_visible()
        expect(page.locator(".items").get_by_text("Manual", exact=True)).to_be_visible()

        expect(target.locator(".box.active")).to_be_visible()
        expect(target.locator(".preview")).to_have_count(0)
        expect(page.get_by_text("Page 9 boxes saved.")).to_be_visible()
        folder = fixture / "pages"
        saved_path = folder / "page-0009" / "review.json"
        initial = common.read_json(saved_path)
        assert initial["revision"] == 1 and not initial["approved"]
        assert len(initial["boxes"]) == 1

        # Resize saves automatically as well.
        handle = page.get_by_role("button", name="Resize selected box").bounding_box()
        assert handle
        page.mouse.move(handle["x"] + 3, handle["y"] + 3)
        page.mouse.down()
        page.mouse.move(x + 235, y + 125, steps=5)
        with page.expect_response("**/pages/9/save") as response:
            page.mouse.up()
        assert response.value.ok
        expect(page.get_by_text("Page 9 boxes saved.")).to_be_visible()
        saved = common.read_json(saved_path)
        assert saved["revision"] == 2 and not saved["approved"]
        box, = saved["boxes"]
        assert box["evidence"] == "manual" and box["detector"] == "Manual"
        scale = common.read_json(folder / "page-0009" / "detected.json")["width"] / frame["width"]
        assert abs((box["bbox"][2] - box["bbox"][0]) - 235 * scale) < 1
        assert not (folder / "page-0007" / "review.json").exists()
        page.get_by_role("button", name="Page 7 Unsaved edits").click()
        page.get_by_role("button", name="Save draft").click()
        expect(page.get_by_text("Page 7 boxes saved.")).to_be_visible()
        assert common.read_json(folder / "page-0007" / "review.json")["boxes"] == []
        page.reload()
        page.get_by_role("button", name="Page 9 1 boxes").click()
        expect(target.locator(".box")).to_be_visible()
        expect(page.locator(".items").get_by_text("Manual", exact=True)).to_be_visible()

        # A rejected write leaves the new outline available for retry.
        save_url = "**/pages/9/save"
        page.route(save_url, lambda route: route.fulfill(status=503))
        page.get_by_role("button", name="Redraw mode", exact=True).click()
        frame = target.bounding_box()
        page.mouse.move(frame["x"] + 250, frame["y"] + 200)
        page.mouse.down()
        page.mouse.move(frame["x"] + 380, frame["y"] + 275, steps=5)
        page.mouse.up()
        expect(page.get_by_text("Could not save page 9.", exact=False)).to_be_visible()
        expect(target.locator(".box")).to_have_count(2)
        assert common.read_json(saved_path)["revision"] == 2
        page.unroute(save_url)
        page.get_by_role("button", name="Save draft").click()
        expect(page.get_by_text("Page 9 boxes saved.")).to_be_visible()
        assert len(common.read_json(saved_path)["boxes"]) == 2
        print("Verified release-to-save, resize, reload, and retry after a failed write.")


def verify_box_navigation(fixture):
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        page = browser.new_page(viewport={"width": 1100, "height": 780})
        page.goto("http://127.0.0.1:4191/")
        page.get_by_role("button", name="Page 30 Approved").click()
        expect(page.get_by_role("heading", name="Source page 30")).to_be_visible()
        expect(page.locator(".extraction-result strong")).to_have_text("no-table-cells")
        page.get_by_role("button", name="Next", exact=True).click()
        expect(page.get_by_role("heading", name="Source page 31")).to_be_visible()
        next_box = page.get_by_role("button", name="Next box")
        previous_box = page.get_by_role("button", name="Previous box")
        next_box.click()
        expect(page.get_by_role("heading", name="Source page 35")).to_be_visible()
        expect(page.get_by_text("Box 1 of 2", exact=True)).to_be_visible()
        next_box.click()
        expect(page.get_by_text("Box 2 of 2", exact=True)).to_be_visible()
        assert page.locator(".box.active").evaluate(
            """box => box.getBoundingClientRect().top <
                box.closest('.sheetwrap').getBoundingClientRect().bottom"""
        )
        previous_box.click()
        expect(page.get_by_text("Box 1 of 2", exact=True)).to_be_visible()
        previous_box.click()
        expect(page.get_by_role("heading", name="Source page 30")).to_be_visible()
        expect(page.locator(".extraction-result strong")).to_have_text("no-table-cells")
        report = fixture / "pages" / "page-0030" / "extractions" / "1" / "table-test-a" / "verification.json"
        stale = common.read_json(report)
        common.write_json(report, {**stale, "status": "passed", "rows": 2})
        page.get_by_role("button", name="Refresh results").click()
        expect(page.locator(".extraction-result strong")).to_have_text("passed")
        common.write_json(report, {**stale, "status": "passed", "rows": 3})
        page.get_by_role("button", name="Next", exact=True).click()
        expect(page.get_by_role("heading", name="Source page 31")).to_be_visible()
        page.get_by_role("button", name="Previous", exact=True).click()
        expect(page.locator(".extraction-result")).to_contain_text("3 rows")
        expect(page.get_by_role("button", name="Next", exact=True)).to_be_in_viewport()
        assert page.evaluate("window.scrollY") == 0
        print("Verified next page, box navigation across empty pages, selection within a page, and reopening an approved result.")


def verify_review_queues(fixture):
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        page = browser.new_page(viewport={"width": 1250, "height": 900})
        page.goto("http://127.0.0.1:4191/")
        pending = page.get_by_role("button", name=r"Pending boxes (4)", exact=True)
        pending.click()
        queue = page.get_by_role("complementary", name="Pending table boxes")
        expect(queue.get_by_role("button")).to_have_count(2)
        queue.get_by_role("button", name="Page 35 2 awaiting approval").click()
        expect(page.get_by_role("heading", name="Source page 35")).to_be_visible()

        page.get_by_role("button", name="Review Docling candidates (2)", exact=True).click()
        candidates = page.get_by_role("complementary", name="Docling candidates")
        expect(candidates.get_by_role("button")).to_have_count(2)
        expect(page.get_by_role("heading", name="Source page 34")).to_be_visible()
        expect(page.get_by_label("Docling candidate outline")).to_be_visible()
        target = fixture / "pages" / "page-0034"
        page.get_by_role("button", name="Add candidate box").click()
        expect(page.get_by_label("Docling candidate outline")).to_have_count(0)
        expect(page.get_by_role("button", name="table 1 Docling")).to_be_visible()
        assert not (target / "review.json").exists()
        extract = page.get_by_role("button", name="Extract", exact=True)
        extract.click()
        expect(page.get_by_role("alert")).to_have_text("Approve the current boxes before extracting.")
        address = "http://127.0.0.1:4191/api/documents/microsoft/pages/34/extract"
        response = page.request.post(address, data={"revision": 0})
        assert response.status == 409 and response.json()["detail"] == "Approve the current boxes before extracting."
        review.app.state.temporal.start_workflow.assert_not_awaited()
        page.get_by_role("button", name="Approve boxes", exact=True).click()
        expect(page.get_by_role("button", name="Review Docling candidates (1)", exact=True)).to_be_visible()
        expect(page.get_by_role("button", name="Boxes approved", exact=True)).to_be_disabled()
        expect(page.get_by_text("Ready to extract", exact=True)).to_be_visible()
        expect(page.get_by_role("alert")).to_have_count(0)
        review.app.state.temporal.start_workflow.assert_not_awaited()
        first = candidates.get_by_role("button", name=r"Page 34 6 rows · 4 columns Approved")
        expect(first).to_be_visible()
        saved = common.read_json(target / "review.json")
        assert saved["approved"] and len(saved["boxes"]) == 1
        assert saved["boxes"][0]["bbox"] == [40,80,520,275]
        assert saved["boxes"][0]["detector"] == "Docling"
        assert saved["boxes"][0]["id"].startswith("docling-")
        extract.click()
        expect(page.get_by_role("button", name="Extracting…", exact=True)).to_be_disabled()
        args = review.app.state.temporal.start_workflow.await_args.args
        assert args[1]["boxes"] == [saved["boxes"][0]["id"]]
        assert args[1]["attempt"] == 1 and args[1]["revision"] == saved["revision"]
        response = page.request.post(address, data={"revision": saved["revision"]})
        assert response.status == 202 and response.json()["attempt"] == 1
        review.app.state.temporal.start_workflow.assert_awaited_once()

        expect(page.get_by_text("Queued in Temporal", exact=True)).to_be_visible()
        first_attempt = target / "extractions" / str(saved["revision"]) / "attempt-001"
        report = first_attempt / saved["boxes"][0]["id"] / "verification.json"
        progress = [{"message": step, "seconds": seconds} for step, seconds in [
            ("Starting the HTML and PNG correction loop", .1),
            ("Creating HTML (pass 1)", .2),
            ("Creating PNG (pass 1)", .3),
            ("Validating text and visual match (pass 1)", .4),
            ("Writing verification.json", .5),
        ]]
        common.write_json(report.with_name("progress.json"), progress)
        expect(page.get_by_role("status").filter(has_text="Writing verification.json")).to_be_visible()
        timeline = page.locator(".extraction-progress")
        expect(timeline.locator("li")).to_have_count(5)
        expect(timeline.get_by_text("Creating PNG (pass 1)")).to_be_visible()
        describe = review.app.state.temporal.get_workflow_handle.return_value.describe

        async def complete_extraction(**kwargs):
            common.write_json(report, {"status": "no-table-cells", "rows": 0, "seconds": .03, "iterations": [],
                                       "path": str(report.parent.relative_to(fixture.parent))})
            describe.side_effect = None
            return describe.return_value

        describe.return_value = SimpleNamespace(status=WorkflowExecutionStatus.COMPLETED)
        describe.side_effect = complete_extraction
        rerun = page.get_by_role("button", name="Re-extract", exact=True)
        expect(rerun).to_be_enabled()
        expect(page.get_by_text("Review needed", exact=True)).to_be_visible()
        expect(timeline.get_by_text("Writing verification.json", exact=True)).to_be_visible()
        timeline.get_by_text("Extraction progress", exact=True).click()
        expect(timeline.get_by_text("Writing verification.json", exact=True)).to_be_hidden()
        with page.expect_response(address) as second_response:
            rerun.click()
        assert second_response.value.json()["attempt"] == 2
        describe.return_value = SimpleNamespace(status=WorkflowExecutionStatus.RUNNING)
        expect(page.get_by_role("button", name="Extracting…", exact=True)).to_be_disabled()
        assert review.app.state.temporal.start_workflow.await_args.args[1]["attempt"] == 2
        assert common.read_json(target / "review.json") == saved
        assert report.is_file()
        page.reload()
        page.get_by_role("button", name="Review Docling candidates (1)", exact=True).click()
        expect(first).to_be_visible()
        expect(page.get_by_role("button", name="Add candidate box")).to_be_enabled()
        print("Verified queues, approval without extraction, the approval gate, and isolated extraction retries.")


def verify_document_drawing(fixture):
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        page = browser.new_page(viewport={"width": 1400, "height": 1050})
        page.goto("http://127.0.0.1:4191/")
        page.get_by_role("button", name="Page 33 No boxes", exact=True).click()
        redraw = page.get_by_role("button", name="Redraw mode", exact=True)
        expect(redraw).to_be_enabled()
        expect(redraw).to_have_attribute("aria-pressed", "false")
        expect(redraw).to_have_text("Redraw mode Off")
        redraw.click()
        expect(redraw).to_have_attribute("aria-pressed", "true")
        expect(redraw).to_have_text("Redraw mode On")
        expect(redraw).to_have_css("background-color", "rgb(61, 71, 75)")
        expect(redraw).to_be_enabled()

        pane = page.locator(".sheetwrap")
        first = pane.locator('[data-page="33"] .sheet')
        second = pane.locator('[data-page="34"] .sheet')
        distance = pane.evaluate(
            """pane => pane.querySelector('[data-page="34"]').offsetTop - pane.scrollTop - 520"""
        )
        pane.hover()
        page.mouse.wheel(0, distance)
        expect(second).to_be_in_viewport()
        frame = first.bounding_box()
        assert frame
        bottom = frame["y"] + frame["height"]
        page.mouse.move(frame["x"] + 45, bottom - 340)
        page.mouse.down()
        page.mouse.move(frame["x"] + frame["width"] - 45, bottom - 180, steps=6)
        expect(first.locator(".preview")).to_be_visible()
        with page.expect_response("**/pages/33/save") as response:
            page.mouse.up()
        assert response.value.ok
        expect(first.locator(".box.active")).to_be_visible()
        expect(redraw).to_be_enabled()

        # Page 34 is already approved and partially visible. Drawing on it
        # must save a new draft there while preserving its existing region.
        existing = common.read_json(fixture / "pages" / "page-0034" / "review.json")
        frame = second.bounding_box()
        assert frame and frame["y"] + 150 < 1050
        page.get_by_label("New box type").select_option("figure")
        page.mouse.move(frame["x"] + 65, frame["y"] + 45)
        page.mouse.down()
        page.mouse.move(frame["x"] + 270, frame["y"] + 150, steps=6)
        expect(second.locator(".preview")).to_be_visible()
        with page.expect_response("**/pages/34/save") as response:
            page.mouse.up()
        assert response.value.ok
        expect(page.get_by_role("heading", name="Source page 34")).to_be_visible()
        expect(page.get_by_role("button", name="figure 2 Manual")).to_be_visible()
        redraw.click()
        expect(redraw).to_have_attribute("aria-pressed", "false")
        expect(redraw).to_have_text("Redraw mode Off")
        expect(redraw).to_be_enabled()
        expect(first).to_have_css("cursor", "auto")
        page.mouse.move(frame["x"] + 75, frame["y"] + 55)
        page.mouse.down()
        page.mouse.move(frame["x"] + 200, frame["y"] + 130, steps=5)
        expect(second.locator(".preview")).to_have_count(0)
        page.mouse.up()

        saved_first = common.read_json(fixture / "pages" / "page-0033" / "review.json")
        saved_second = common.read_json(fixture / "pages" / "page-0034" / "review.json")
        assert [box["kind"] for box in saved_first["boxes"]] == ["table"]
        assert saved_second["boxes"][:-1] == existing["boxes"]
        assert saved_second["boxes"][-1]["kind"] == "figure"
        assert not saved_first["approved"] and not saved_second["approved"]
        response = page.request.post("http://127.0.0.1:4191/api/documents/microsoft/pages/34/extract",
                                     data={"revision": existing["revision"]})
        assert response.status == 409
        assert review.app.state.temporal.start_workflow.await_count == 2
        page.reload()
        page.get_by_role("button", name="Page 33 1 boxes", exact=True).click()
        expect(first.locator(".box.active")).to_be_visible()
        page.get_by_role("button", name="Page 34 2 boxes", exact=True).click()
        expect(second.locator(".box")).to_have_count(2)
        print("Verified drawing across consecutive PDF pages and persistence after reload.")


if __name__ == "__main__":
    main()
