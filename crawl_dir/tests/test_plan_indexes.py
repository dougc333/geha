"""One BM25 index per plan group and year, through the HTTP API."""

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
from crawl_dir.src.pipeline import plan_indexes
from crawl_dir.src.stats_server import create_app

PASSWORD, HEADERS = "correct horse", {APP_HEADER: "1"}
FILES = {
    "medical/pshb/2026-geha-pshb-brochure.pdf": ("public", ["The copay is $20.", "Vision care"]),
    "medical/pshb/2027-geha-pshb-brochure.pdf": ("public", ["The copay is $35.", "Vision care"]),
    "medical/fehb/2027-geha-fehb-brochure.pdf": ("internal", ["The copay is $40. SSN: 123-45-6789.", ""]),
    "medical/fehb/2027-geha-fehb-letter.pdf": ("contains_pii", ["The copay letter"]),
    "medical/fehb/rights.pdf": ("public", ["The copay rights"]),
}


class PlanIndexTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "crawl"
        self.sha = {}
        for name, (_, pages) in FILES.items():
            path = self.root / "raw" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with pymupdf.open() as pdf:
                for text in pages:
                    pdf.new_page().insert_text((72, 72), text)
                pdf.save(path)
            self.sha[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        self.fail_on = ""

        async def extractor(crawl_root: Path, job: dict) -> None:
            if self.fail_on and self.fail_on in job["rel_path"]:
                raise RuntimeError("no text layer")
            self.make_run(job["rel_path"], job["run_id"])

        for name in list(FILES)[:-2]:
            self.make_run(name, f"medical/{Path(name).stem}/first")
        app = self.app = create_app(self.root / "runs", crawl_root=self.root, extractor=extractor)
        self.db = app[DB]
        server = TestServer(app)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        await run_sync(app)
        for name, (label, _) in FILES.items():
            self.label(name, label)
        self.clients = {}
        for role in auth.ROLES:
            auth.create_user(self.db, f"u-{role}", PASSWORD, role, by="test", must_change=False)
            client = TestClient(server, cookie_jar=CookieJar(unsafe=True))
            self.addAsyncCleanup(client.session.close)
            await client.post("/api/login", json={"username": f"u-{role}", "password": PASSWORD}, headers=HEADERS)
            self.clients[role] = client

    def make_run(self, name: str, run_id: str) -> None:
        run = self.root / "runs" / run_id
        family, document_id, run_name = run_id.split("/")
        chunks = [{"chunk_id": f"c{number}", "document_id": document_id, "pages": [number], "section": "Costs", "text": f"Costs {text}"}
                  for number, text in enumerate(FILES[name][1], 1) if text]
        chunks.append({"chunk_id": "toc", "document_id": document_id, "pages": [1], "section": "Contents", "text": "copay ......... 86"})
        (run / "candidate").mkdir(parents=True)
        for number in range(1, len(FILES[name][1]) + 1):
            (run / "pages" / f"page-{number:03d}").mkdir(parents=True)
        (run / "candidate" / "chunks.jsonl").write_text("".join(json.dumps(chunk) + "\n" for chunk in chunks))
        (run / "run-manifest.json").write_text(json.dumps({
            "run_id": run_name, "family": family, "document_id": document_id, "source_sha256": self.sha[name], "created_at": "2026-12-01"}))

    def label(self, name: str, label: str) -> None:
        with self.db.connect() as conn:
            conn.execute("UPDATE documents SET label = ? WHERE sha256 = ?", (label, self.sha[name]))

    async def search(self, query: str, keys: str) -> dict:
        response = await self.clients["reviewer"].get("/api/plan-indexes/search", params={"q": query, "in": keys})
        self.assertEqual(response.status, 200)
        return await response.json()

    async def build(self) -> None:
        response = await self.clients["admin"].post("/api/plan-indexes", json={}, headers=HEADERS)
        self.assertEqual(await response.json(), {"indexes": 3, "documents": 3})

    async def test_years_and_groups_never_share_an_index(self) -> None:
        self.assertIsNone((await self.search("copay", "pshb-2026"))["pshb-2026"])
        await self.build()
        found = await self.search("copay", "pshb-2026,pshb-2027,fehb-2027")
        self.assertEqual({key: [hit["rel_path"] for hit in hits] for key, hits in found.items()}, {
            "pshb-2026": ["medical/pshb/2026-geha-pshb-brochure.pdf"],
            "pshb-2027": ["medical/pshb/2027-geha-pshb-brochure.pdf"],
            "fehb-2027": ["medical/fehb/2027-geha-fehb-brochure.pdf"],
        })
        self.assertIn("$35", found["pshb-2027"][0]["snippet"])
        self.assertEqual((found["pshb-2027"][0]["page"], found["pshb-2027"][0]["section"]), ("1", "Costs"))

    async def test_overview_lists_what_is_in_and_out(self) -> None:
        await self.build()
        data = await (await self.clients["reviewer"].get("/api/plan-indexes")).json()
        self.assertEqual([index["key"] for index in data["indexes"]], ["fehb-2027", "pshb-2026", "pshb-2027"])
        self.assertEqual(data["indexes"][0]["documents"][0]["pages_without_text"], 1)
        self.assertEqual(data["no_year"], ["medical/fehb/rights.pdf"])
        self.assertFalse(any(index["stale"] for index in data["indexes"]))

    async def test_internal_text_is_masked_and_a_label_change_applies_at_once(self) -> None:
        await self.build()
        stored = (self.root / "index" / "plans" / "fehb-2027.sqlite").read_bytes()
        self.assertNotIn(b"123-45-6789", stored)
        self.assertNotIn(b"letter", stored)
        name = "medical/pshb/2027-geha-pshb-brochure.pdf"
        self.label(name, "contains_pii")
        self.assertEqual((await self.search("copay", "pshb-2027"))["pshb-2027"], [])

    async def test_who_can_build_search_and_open_the_pdf(self) -> None:
        for role, allowed in {"viewer": False, "operator": True}.items():
            status = (await self.clients[role].post("/api/plan-indexes", json={}, headers=HEADERS)).status
            self.assertEqual(status == 200, allowed, role)
        self.assertEqual((await self.clients["viewer"].get("/api/plan-indexes")).status, 403)
        for name, expected in {"medical/pshb/2026-geha-pshb-brochure.pdf": 200, "medical/fehb/2027-geha-fehb-brochure.pdf": 403,
                               "medical/fehb/rights.pdf": 404}.items():
            response = await self.clients["reviewer"].get("/api/plan-indexes/pdf", params={"sha256": self.sha[name]})
            self.assertEqual(response.status, expected, name)

    async def test_odd_queries_and_keys_are_safe(self) -> None:
        await self.build()
        found = await self.search('copay" OR (NEAR *', "pshb-2027,../../data/app,")
        self.assertEqual(len(found["pshb-2027"]), 1)
        self.assertIsNone(found["../../data/app"])

    async def test_chunking_queues_what_is_missing_and_rebuilds(self) -> None:
        new = {"dental/fedvip/2027-a.pdf": ("public", ["Crown copay"]), "dental/fedvip/2027-b.pdf": ("public", ["Implant copay"])}
        self.addCleanup(lambda: [FILES.pop(name) for name in new])
        FILES.update(new)
        for name in new:
            path = self.root / "raw" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with pymupdf.open() as pdf:
                pdf.new_page().insert_text((72, 72), name)
                pdf.save(path)
            self.sha[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        await run_sync(self.app)
        for name in new:
            self.label(name, "public")
        self.fail_on = "2027-b"
        self.assertEqual((await self.clients["viewer"].post("/api/plan-indexes/chunk", json={}, headers=HEADERS)).status, 403)
        response = await self.clients["operator"].post("/api/plan-indexes/chunk", json={}, headers=HEADERS)
        self.assertEqual(await response.json(), {"queued": 2})
        for _ in range(100):
            data = await (await self.clients["operator"].get("/api/plan-indexes")).json()
            if all(index["built_at"] for index in data["indexes"]):
                break
            await asyncio.sleep(0.05)
        self.assertEqual((data["indexes"][0]["key"], data["indexes"][0]["not_chunked"]), ("fedvip-2027", ["dental/fedvip/2027-b.pdf"]))
        self.assertEqual(data["chunking"], {"missing": 1, "waiting": 0, "now": None, "failed": [
            {"rel_path": "dental/fedvip/2027-b.pdf", "error": "no text layer"}]})
        self.assertFalse(any(index["stale"] for index in data["indexes"]))
        self.assertEqual(len((await self.search("copay", "fedvip-2027"))["fedvip-2027"]), 1)

    def test_contents_are_left_out_but_dotted_amounts_stay(self) -> None:
        self.assertTrue(plan_indexes.is_contents("Emergency room .......... 86"))
        self.assertFalse(plan_indexes.is_contents("Self only ........ $1,250"))


if __name__ == "__main__":
    unittest.main()
