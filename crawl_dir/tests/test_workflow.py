"""The Pipeline tab from a new PDF to a search result, through the HTTP API."""

from __future__ import annotations

import asyncio
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import pymupdf
from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer

from crawl_dir.src.appdb import auth
from crawl_dir.src.appdb.api import APP_HEADER, DB, run_sync
from crawl_dir.src.pipeline import bm25_index
from crawl_dir.src.pipeline.promotion import promote_run, promotion_blockers
from crawl_dir.src.stats_server import create_app

PASSWORD, HEADERS = "correct horse", {APP_HEADER: "1"}
SECRET = "123-45-6789"
PAGES = [f"Infusion policy. SSN: {SECRET}.", "Appeals go to the review board."]


def _write(path: Path, content: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")


def make_run(root: Path, job: dict, *, errors: list | None = None) -> Path:
    """The folder that process_document leaves behind."""
    family, document_id, run_id = job["run_id"].split("/")
    run = root / "runs" / family / document_id / run_id
    source = root / "raw" / job["rel_path"]
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    (run / "input").mkdir(parents=True)
    (run / "input" / "source.pdf").write_bytes(source.read_bytes())
    chunks = []
    with pymupdf.open(source) as pdf:
        for number, text in enumerate(PAGES, 1):
            page = run / "pages" / f"page-{number:03d}"
            page.mkdir(parents=True)
            with pymupdf.open() as single:
                single.insert_pdf(pdf, from_page=number - 1, to_page=number - 1)
                single.save(page / "source.pdf")
            _write(page / "page.md", text)
            _write(page / "page-manifest.json", {"status": "pending", "markdown": "page.md", "html": None})
            chunks.append({"chunk_id": f"{document_id}-chunk-{number:04d}", "document_id": document_id, "pages": [number],
                           "section": "Rules", "text": text, "contextualized_text": f"{document_id}\n\n{text}"})
    _write(run / "candidate" / "chunks.jsonl", "".join(json.dumps(chunk) + "\n" for chunk in chunks))
    _write(run / "candidate" / "document.md", "\n".join(PAGES))
    (run / "candidate" / "tables").mkdir()
    _write(run / "qc-report.json", {
        "status": "failed" if errors else "needs_visual_review", "page_count": 2, "structural_errors": errors or [],
        "visual_verification": {"status": "pending", "passed_pages": 0, "total_pages": 2},
    })
    _write(run / "run-manifest.json", {
        "run_id": run_id, "family": family, "document_id": document_id, "document_version": job["version"],
        "source_sha256": digest, "created_at": "2026-12-01",
    })
    return run


class WorkflowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "crawl"
        original = auth._ITERATIONS
        auth.hash_password.__kwdefaults__["iterations"] = 1000
        self.addCleanup(auth.hash_password.__kwdefaults__.__setitem__, "iterations", original)
        self.sha = {}
        for name in ("policy", "guide", "letter"):
            path = self.root / "raw" / "forms" / f"{name}.pdf"
            path.parent.mkdir(parents=True, exist_ok=True)
            with pymupdf.open() as pdf:
                for text in PAGES:
                    pdf.new_page().insert_text((72, 72), f"{name} {text}")
                pdf.save(path)
            self.sha[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        self.gate = asyncio.Event()
        self.gate.set()
        self.errors: list = []

        async def extractor(crawl_root: Path, job: dict) -> None:
            await self.gate.wait()
            if self.errors == ["crash"]:
                raise RuntimeError(f"Could not read SSN: {SECRET}")
            make_run(crawl_root, job, errors=self.errors)

        self.app = create_app(self.root / "runs", crawl_root=self.root, extractor=extractor)
        self.db = self.app[DB]
        self.server = TestServer(self.app)
        await self.server.start_server()
        self.addAsyncCleanup(self.server.close)
        await run_sync(self.app)
        self.label("policy", "public")
        self.label("guide", "internal")
        self.label("letter", "contains_pii")
        self.clients = {}
        for role in auth.ROLES:
            auth.create_user(self.db, f"u-{role}", PASSWORD, role, by="test", must_change=False)
            client = TestClient(self.server, cookie_jar=CookieJar(unsafe=True))
            self.addAsyncCleanup(client.session.close)
            await client.post("/api/login", json={"username": f"u-{role}", "password": PASSWORD}, headers=HEADERS)
            self.clients[role] = client

    def label(self, name: str, label: str) -> None:
        with self.db.connect() as conn:
            conn.execute("UPDATE documents SET label = ? WHERE sha256 = ?", (label, self.sha[name]))

    async def send(self, role: str, path: str, expect: int = 200, **body):
        method = "POST" if body else "GET"
        response = await self.clients[role].request(method, path, headers=HEADERS, json=body or None)
        content = await response.read()
        self.assertEqual(response.status, expect, content[:300])
        return json.loads(content) if response.content_type == "application/json" else content

    async def item(self, name: str) -> dict:
        documents = (await self.send("operator", "/api/pipeline"))["documents"]
        return next(row for row in documents if row["sha256"] == self.sha[name])

    async def extract(self, name: str, role: str = "operator") -> str:
        run = (await self.send(role, "/api/pipeline/start", 202, sha256=self.sha[name]))["run"]
        for _ in range(200):
            if (await self.item(name))["step"] != "working":
                return run
            await asyncio.sleep(0.02)
        self.fail("extraction did not finish")

    async def approve(self, run: str, role: str) -> None:
        for page in (1, 2):
            await self.send(role, "/api/pipeline/review", id=run, page=page)
        await self.send(role, "/api/pipeline/approve", id=run)

    async def test_queue_lists_estimates_and_removes(self) -> None:
        self.gate.clear()
        for name in ("policy", "guide", "letter"):
            response = await self.clients["operator"].post("/api/pipeline/start", json={"sha256": self.sha[name]}, headers=HEADERS)
            self.assertEqual(response.status, 202)

        async def queue() -> list[dict]:
            return (await (await self.clients["operator"].get("/api/pipeline/queue")).json())["jobs"]

        for _ in range(100):
            if (jobs := await queue())[0]["running"]:
                break
            await asyncio.sleep(0.02)
        self.assertEqual([(job["title"], job["running"], job["pages"], job["estimate"]) for job in jobs],
                         [("policy", True, 2, 12), ("guide", False, 2, 12), ("letter", False, 2, 12)])
        self.assertLessEqual(jobs[0]["remaining"], 12)
        remove = lambda role, number: self.clients[role].post("/api/pipeline/unqueue", json={"id": number}, headers=HEADERS)
        self.assertEqual((await remove("reviewer", jobs[1]["id"])).status, 403)
        self.assertEqual((await remove("operator", jobs[0]["id"])).status, 409)
        self.assertEqual((await remove("operator", jobs[1]["id"])).status, 200)
        self.gate.set()
        for _ in range(200):
            if not await queue():
                break
            await asyncio.sleep(0.02)
        self.assertEqual([row["status"] for row in self.db.rows("SELECT status FROM jobs")], ["done", "done"])
        data = await (await self.clients["operator"].get("/api/pipeline/queue")).json()
        self.assertEqual(data["learned_from"], 2)

    async def test_removed_document_leaves_the_app_and_can_come_back(self) -> None:
        async def shown() -> dict[str, bool]:
            data = await (await self.clients["admin"].get("/api/pipeline")).json()
            return {item["title"]: item["removed"] for item in data["documents"]}

        def remove(role: str, removed: object):
            return self.clients[role].post("/api/pipeline/remove", json={"sha256": self.sha["policy"], "removed": removed}, headers=HEADERS)

        self.assertEqual((await remove("operator", True)).status, 403)
        self.assertEqual((await remove("admin", "yes")).status, 422)
        self.assertEqual((await remove("admin", True)).status, 200)
        self.assertEqual(await shown(), {"guide": False, "letter": False, "policy": True})
        self.assertTrue((self.root / "raw" / "forms" / "policy.pdf").is_file())
        response = await self.clients["operator"].post("/api/pipeline/start", json={"sha256": self.sha["policy"]}, headers=HEADERS)
        self.assertEqual(response.status, 409)
        self.assertEqual((await remove("admin", False)).status, 200)
        self.assertEqual(await shown(), {"guide": False, "letter": False, "policy": False})
        self.gate.clear()
        await self.clients["operator"].post("/api/pipeline/start", json={"sha256": self.sha["policy"]}, headers=HEADERS)
        self.assertEqual((await remove("admin", True)).status, 409)
        self.gate.set()

    async def test_document_goes_through_every_step(self) -> None:
        self.assertEqual((await self.item("guide"))["step"], "extract")
        run = await self.extract("guide")
        item = await self.item("guide")
        self.assertEqual((item["step"], item["values_masked"], item["started_by"]), ("review", 1, "u-operator"))
        candidate = self.root / "runs" / run / "candidate"
        self.assertNotIn(SECRET, (candidate / "chunks.masked.jsonl").read_text())
        self.assertEqual((candidate / "chunks.jsonl").read_text().count(SECRET), 2)

        await self.send("admin", "/api/pipeline/review", id=run, page=1)
        await self.send("admin", "/api/pipeline/approve", 422, id=run)
        await self.approve(run, "admin")
        item = await self.item("guide")
        self.assertEqual((item["step"], item["approval"], item["indexed"]), ("approved", "run", False))
        folder = self.root / "reviewed" / item["approved_id"]
        self.assertEqual(json.loads((folder / "manifest.json").read_text())["approved_by"], "u-admin")
        self.assertTrue((folder / "chunks.masked.jsonl").is_file() and (folder / "page-approvals.json").is_file())
        await self.send("admin", "/api/pipeline/approve", 409, id=run)

        self.assertEqual(await self.send("operator", "/api/pipeline/index", **{"go": True}), {"documents": 1, "chunks": 2})
        self.assertTrue((await self.item("guide"))["indexed"])
        self.assertEqual([hit["pages"] for hit in await self.send("operator", "/api/pipeline/search?q=appeals+board")], ["2"])
        self.assertEqual(await self.send("operator", "/api/pipeline/search?q=6789"), [])
        self.assertNotIn(SECRET.encode(), (self.root / "index" / "bm25.sqlite").read_bytes())

    async def test_nobody_approves_their_own_run(self) -> None:
        run = await self.extract("policy", "admin")
        for path in ("review", "approve"):
            await self.send("admin", f"/api/pipeline/{path}", 403, id=run, page=1)
        await self.send("operator", "/api/pipeline/review", 403, id=run, page=1)
        await self.approve(run, "reviewer")

    async def test_original_pages_of_private_documents_are_for_admins(self) -> None:
        run = await self.extract("letter")
        image = f"/api/pipeline/image?id={run}&page=1"
        page = f"/api/pipeline/page?id={run}&page=1"
        for path in (image, page, f"/api/pipeline/run?id={run}"):
            await self.send("operator", path, 404)
            await self.send("viewer", path, 403)
        await self.send("reviewer", image, 403)
        self.assertNotIn(SECRET, str(await self.send("reviewer", page)))
        await self.send("reviewer", "/api/pipeline/review", 403, id=run, page=1)
        self.assertEqual((await self.send("admin", image))[:4], b"\x89PNG")
        self.assertEqual(len(self.db.rows("SELECT 1 FROM audit_log WHERE action = 'pii.reveal_page'")), 1)
        self.label("letter", None)
        await self.send("operator", page, 404)
        await self.send("reviewer", page)

    async def test_index_follows_labels(self) -> None:
        for name in ("policy", "letter"):
            await self.approve(await self.extract(name), "admin")
        self.assertEqual((await self.send("admin", "/api/pipeline/index", **{"go": True}))["documents"], 1)
        self.assertEqual(len(await self.send("operator", "/api/pipeline/search?q=6789")), 1)  # public text is not masked
        self.label("policy", "contains_pii")
        self.assertEqual(await self.send("operator", "/api/pipeline/search?q=infusion"), [])
        self.assertTrue((await self.send("operator", "/api/pipeline"))["index"]["stale"])
        await self.send("admin", "/api/pipeline/index", **{"go": True})
        self.assertNotIn(SECRET.encode(), (self.root / "index" / "bm25.sqlite").read_bytes())

    async def test_changed_page_loses_its_approval(self) -> None:
        run_dir = self.root / "runs" / (run := await self.extract("policy"))
        for page in (1, 2):
            await self.send("admin", "/api/pipeline/review", id=run, page=page)
        self.assertEqual(promotion_blockers(run_dir), [])
        _write(run_dir / "pages" / "page-002" / "page.md", "Changed after approval")
        self.assertEqual((await self.item("policy"))["pages_approved"], 1)
        with self.assertRaises(ValueError):
            promote_run(run_dir, self.root / "reviewed")

    async def test_failures_are_shown_and_do_not_stop_the_queue(self) -> None:
        self.errors = ["crash"]
        await self.extract("policy")
        problem = (await self.item("policy"))["problem"]
        self.assertIn("Could not read", problem)
        self.assertNotIn(SECRET, problem)
        self.errors = [{"issue": "page_count_mismatch"}]
        run = await self.extract("guide")
        self.assertEqual((await self.item("guide"))["step"], "failed")
        for page in (1, 2):
            await self.send("admin", "/api/pipeline/review", id=run, page=page)
        await self.send("admin", "/api/pipeline/approve", 422, id=run)

    async def test_documents_with_older_chunks_are_queued_together(self) -> None:
        run = await self.extract("policy")
        self.assertTrue((await self.item("policy"))["old_chunks"])
        self.assertFalse((await self.item("guide"))["old_chunks"])  # never chunked, so there is nothing to replace
        await self.send("reviewer", "/api/pipeline/start-older", 403, all=True)
        await asyncio.sleep(1.1)  # a run is named by its second
        self.assertEqual((await self.send("operator", "/api/pipeline/start-older", 202, all=True))["queued"], 1)
        self.assertFalse((await self.item("policy"))["old_chunks"])
        self.assertTrue(run)

    async def test_one_extraction_per_document(self) -> None:
        self.gate.clear()
        await self.send("operator", "/api/pipeline/start", 202, sha256=self.sha["policy"])
        self.assertEqual((await self.item("policy"))["step"], "working")
        await self.send("operator", "/api/pipeline/start", 409, sha256=self.sha["policy"])
        self.gate.set()

    async def test_new_run_replaces_an_approved_version(self) -> None:
        await self.approve(await self.extract("policy"), "admin")
        await asyncio.sleep(1.1)  # run IDs are named to the second
        run = await self.extract("policy")
        self.assertEqual((await self.item("policy"))["step"], "review")
        await self.approve(run, "admin")
        self.assertTrue((await self.item("policy"))["approved_id"].endswith("-2"))
        self.assertEqual(len(bm25_index.newest_approved(self.root / "reviewed")), 1)

    async def test_paths_outside_runs_are_refused(self) -> None:
        for run in ("../../raw/forms", "forms/policy", "", "/etc/passwd"):
            await self.send("admin", f"/api/pipeline/run?id={run}", 404)
        run = await self.extract("policy")
        for page in ("0", "99", "-1", "x", "1/../../input"):
            await self.send("admin", f"/api/pipeline/page?id={run}&page={page}", 404)


if __name__ == "__main__":
    unittest.main()
