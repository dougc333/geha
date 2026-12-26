"""The Harness / Spec tab, with the real harness code on a small PDF."""

from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import pymupdf
from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer

from crawl_dir.src.appdb import auth
from crawl_dir.src.appdb.api import APP_HEADER, DB, run_sync
from crawl_dir.src.stats_server import create_app

CODE = Path(__file__).resolve().parents[1] / "coverage_tables"
NAME, HEADERS = "geha-coverage-policy-sample", {APP_HEADER: "1"}


class HarnessTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "crawl"
        original = auth._ITERATIONS
        auth.hash_password.__kwdefaults__["iterations"] = 1000
        self.addCleanup(auth.hash_password.__kwdefaults__.__setitem__, "iterations", original)
        raw = self.root / "raw" / "coverage-policies" / f"{NAME}.pdf"
        source = self.root / "runs" / "coverage-policies" / NAME / "run-1" / "input" / "source.pdf"
        self.home = self.root / "coverage_tables"
        for path in (raw, source, self.home / "specs" / "x"):
            path.parent.mkdir(parents=True, exist_ok=True)
        with pymupdf.open() as pdf:
            pdf.new_page().insert_text((72, 72), "Prior authorization is required for this sample policy.")
            picture = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 300, 400), False)
            picture.clear_with(200)
            page = pdf.new_page()
            page.insert_image(page.rect, pixmap=picture)
            pdf.save(raw)
        shutil.copy(raw, source)
        for name in ("harness.py", "harness_fullpage.py", "record_provenance.py"):
            shutil.copy(CODE / name, self.home / name)
        (self.home / "specs" / f"{NAME}.json").write_text(json.dumps({
            "document_id": NAME, "source": f"{NAME}/run-1/input/source.pdf", "gold": "sample", "tables": [],
            "excluded": [], "waivers": [],
        }))
        self.pages = self.home / "out-fullpage" / "sample"
        (self.pages / "assets").mkdir(parents=True)
        (self.pages / "assets" / "logo.png").write_bytes(b"logo")
        for number in (1, 2):
            (self.pages / f"page-{number:03d}.html").write_text(
                '<img src="assets/logo.png"><img src="assets/../../secret.png">saved')
        self.app = create_app(self.root / "runs", crawl_root=self.root)
        self.server = TestServer(self.app)
        await self.server.start_server()
        self.addAsyncCleanup(self.server.close)
        await run_sync(self.app)
        self.label("public")
        self.clients = {}
        for role in auth.ROLES:
            auth.create_user(self.app[DB], f"u-{role}", "correct horse", role, by="test", must_change=False)
            client = TestClient(self.server, cookie_jar=CookieJar(unsafe=True))
            self.addAsyncCleanup(client.session.close)
            await client.post("/api/login", json={"username": f"u-{role}", "password": "correct horse"}, headers=HEADERS)
            self.clients[role] = client

    def label(self, label: str) -> None:
        with self.app[DB].connect() as conn:
            conn.execute("UPDATE documents SET label = ?", (label,))

    async def send(self, role: str, path: str, expect: int = 200, method: str = "GET", **body):
        response = await self.clients[role].request(method, path, headers=HEADERS, json=body if method == "POST" else None)
        content = await response.read()
        self.assertEqual(response.status, expect, content[:300])
        return json.loads(content) if response.content_type == "application/json" else content

    async def test_check_records_provenance_without_changing_the_html(self) -> None:
        detail = f"/api/harness/document?id={NAME}"
        self.assertIsNone((await self.send("operator", detail))["provenance"])
        before = (self.pages / "page-001.html").read_text()
        await self.send("operator", "/api/harness/check", method="POST")
        self.assertEqual((self.pages / "page-001.html").read_text(), before)
        record = (await self.send("operator", detail))["provenance"]
        self.assertEqual((record["harness_model_calls"], record["pymupdf"], record["source"]["matches_raw"]), (0, pymupdf.VersionBind, True))
        self.assertEqual([page["reproduced"] for page in record["pages"]], [False, False])
        # Save what the harness really makes, and it is recognized.
        subprocess.run([sys.executable, "harness_fullpage.py", "render", str(self.root / record["source"]["file"]),
                        str(self.pages)], cwd=self.home, check=True, capture_output=True)
        await self.send("admin", "/api/harness/check", method="POST")
        record = (await self.send("operator", detail))["provenance"]
        self.assertEqual([page["reproduced"] for page in record["pages"]], [True, True])
        page = await self.send("operator", f"/api/harness/page?id={NAME}&page=1")
        self.assertEqual(page["sha256"], record["pages"][0]["html"]["sha256"])

    def llm_run(self, name: str, status: str) -> Path:
        run = self.root / "runs" / "coverage-policies" / NAME / name
        page = run / "pages" / "page-002"
        page.mkdir(parents=True)
        source = self.root / "raw" / "coverage-policies" / f"{NAME}.pdf"
        clean = status == "passed"
        (run / "run-manifest.json").write_text(json.dumps({"source_sha256": hashlib.sha256(source.read_bytes()).hexdigest()}))
        (page / "page-manifest.json").write_text(json.dumps(
            {"status": status, "html": "final.html", "tool_id": "whole_page_semantic_html"}))
        (page / "review-history.json").write_text(json.dumps(
            [{"verdict": "match" if clean else "mismatch", "errors": [] if clean else ["wrong text"]}]))
        (page / "final.html").write_text(name)
        return page / "final.html"

    async def test_approval_covers_every_page_and_ends_when_one_changes(self) -> None:
        async def approve(role: str, expect: int, approved: bool = True) -> None:
            await self.send(role, "/api/harness/approve", expect, "POST", id=NAME, approved=approved)

        async def state() -> tuple[bool, bool]:
            detail = await self.send("operator", f"/api/harness/document?id={NAME}")
            return "html" in (await self.send("operator", "/api/harness"))[0]["approved"], bool(detail["approvals"]["html"])

        await approve("reviewer", 409)  # nothing recorded yet
        await self.send("admin", "/api/harness/check", method="POST")
        await approve("reviewer", 409)  # page 2 is an image and has no HTML
        used = self.llm_run("agent-demo-1", "passed")
        self.llm_run("agent-demo-2", "failed")
        await self.send("admin", "/api/harness/check", method="POST")
        page = (await self.send("operator", f"/api/harness/document?id={NAME}"))["provenance"]["pages"][1]
        self.assertEqual((page["method"], page["llm"]["run"], page["llm"]["remaining_differences"]), ("llm", "agent-demo-1", 0))
        self.assertIn("agent-demo-1", (await self.send("operator", f"/api/harness/page?id={NAME}&page=2"))["html"])

        await approve("operator", 403)
        await approve("reviewer", 200)
        self.assertEqual(await state(), (True, True))
        used.write_text("changed")
        self.assertEqual(await state(), (False, True))
        await approve("reviewer", 409)
        await approve("reviewer", 200, approved=False)
        self.assertEqual(await state(), (False, False))

    async def test_boxes_are_approved_separately(self) -> None:
        async def state() -> tuple[bool, bool]:
            row = (await self.send("operator", "/api/harness"))[0]
            return "html" in row["approved"], "boxes" in row["approved"]

        await self.send("reviewer", "/api/harness/approve", 409, "POST", id=NAME, what="boxes", approved=True)  # no specs
        subprocess.run([sys.executable, "harness_fullpage.py", "spec-draft", "../raw/coverage-policies/" + f"{NAME}.pdf", NAME,
                        f"specs/fullpage/{NAME}"], cwd=self.home, check=True, capture_output=True)
        spec_path = self.home / "specs" / "fullpage" / NAME / "page-001-fullpage.json"
        spec = (await self.send("operator", f"/api/harness/page?id={NAME}&page=1"))["spec"]
        [box] = spec["boxes"]
        self.assertEqual((box["type"], spec["page_size"]), ("paragraph", [595, 842]))
        self.assertTrue(box["bbox"][0] == 72 and box["bbox"][1] < 72 < box["bbox"][3])

        await self.send("operator", "/api/harness/approve", 403, "POST", id=NAME, what="boxes", approved=True)
        await self.send("reviewer", "/api/harness/approve", 422, "POST", id=NAME, what="../x", approved=True)
        await self.send("reviewer", "/api/harness/approve", 200, "POST", id=NAME, what="boxes", approved=True)
        self.assertEqual(await state(), (False, True))
        spec["boxes"][0]["bbox"][0] += 10
        spec_path.write_text(json.dumps(spec))
        self.assertEqual(await state(), (False, False))
        await self.send("admin", "/api/harness/check", method="POST")
        pages = (await self.send("operator", f"/api/harness/document?id={NAME}"))["provenance"]["pages"]
        self.assertIn("bounding boxes differ", pages[0]["errors"][0])
        await self.send("reviewer", "/api/harness/approve", 200, "POST", id=NAME, what="boxes", approved=False)

    async def test_docling_runs_in_the_background_and_is_approved_separately(self) -> None:
        digest = hashlib.sha256((self.root / "raw" / "coverage-policies" / f"{NAME}.pdf").read_bytes()).hexdigest()
        spec = {"source": {"sha256": digest}, "made_by": {"docling": "9.9", "ocr_used": False}, "made_at": "2026-01-01", "pages": [
            {"page": 1, "size": [595, 842], "boxes": [{"type": "table", "bbox": [1, 2, 3, 4], "text": ""}],
             "tables": [{"table": 1, "bbox": [1, 2, 3, 4], "rows": 1, "columns": 1, "cells": []}]},
            {"page": 2, "size": [595, 842], "boxes": [], "tables": []}]}
        script = self.home / "docling_specs.py"

        async def run(code: str) -> dict:
            script.write_text(code)
            await self.send("operator", "/api/harness/docling", 202, "POST")
            await self.send("operator", "/api/harness/docling", 409, "POST")
            for _ in range(200):
                job = await self.send("operator", "/api/harness/docling")
                if not job["running"]:
                    return job
                await asyncio.sleep(0.02)
            self.fail("the job did not finish")

        await self.send("reviewer", "/api/harness/docling", 403, "POST")
        await self.send("reviewer", "/api/harness/approve", 409, "POST", id=NAME, what="docling", approved=True)
        job = await run("import sys; print('x' * 9, file=sys.stderr); sys.exit('no models')")
        self.assertIn("no models", job["error"])
        job = await run(f"import pathlib; p = pathlib.Path('specs/docling'); p.mkdir(); "
                        f"(p / '{NAME}.json').write_text({json.dumps(spec)!r}); print('PROGRESS 1/1 x'); print('Found 1 table.')")
        self.assertEqual((job["error"], job["summary"], job["progress"]), ("", "Found 1 table.", "1/1 x"))
        page = await self.send("operator", f"/api/harness/page?id={NAME}&page=1")
        self.assertEqual(page["docling"]["tables"][0]["rows"], 1)
        await self.send("reviewer", "/api/harness/approve", 200, "POST", id=NAME, what="docling", approved=True)
        self.assertEqual((await self.send("operator", "/api/harness"))[0]["approved"], ["docling"])

    async def test_page_is_self_contained(self) -> None:
        html = (await self.send("reviewer", f"/api/harness/page?id={NAME}&page=1"))["html"]
        self.assertIn("data:image/png;base64,bG9nbw==", html)
        self.assertIn("default-src 'none'", html)
        self.assertEqual((await self.send("reviewer", f"/api/harness/image?id={NAME}&page=2"))[:4], b"\x89PNG")

    async def test_access(self) -> None:
        for path in ("page", "image"):
            for query in (f"id={NAME}&page=9", "id=../../raw&page=1", f"id={NAME}&page=../1"):
                await self.send("admin", f"/api/harness/{path}?{query}", 404)
        await self.send("viewer", "/api/harness", 403)
        await self.send("reviewer", "/api/harness/check", 403, method="POST")
        self.label("internal")
        await self.send("reviewer", f"/api/harness/page?id={NAME}&page=1", 403)
        await self.send("admin", f"/api/harness/page?id={NAME}&page=1")


if __name__ == "__main__":
    unittest.main()
