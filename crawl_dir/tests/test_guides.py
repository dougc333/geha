"""The guide footnote harness on small PDFs, and the Guide Footnotes tab's routes."""

from __future__ import annotations

import importlib.util
import json
import shutil
import tempfile
import unittest
from pathlib import Path

import pymupdf
from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer

from crawl_dir.src.appdb import auth
from crawl_dir.src.appdb.api import APP_HEADER, DB, run_sync
from crawl_dir.src.stats_server import create_app

CODE = Path(__file__).resolve().parents[1] / "guide_tables" / "guide_harness.py"
spec = importlib.util.spec_from_file_location("guide_harness", CODE)
harness = importlib.util.module_from_spec(spec)
spec.loader.exec_module(harness)
NAME, HEADERS = "2027-geha-sample-benefits-guide", {APP_HEADER: "1"}


def make_guide(path: Path, amount: str, note: str = "1 Calendar year deductible applies to this.") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        for y in (100, 130, 160):
            page.draw_line((72, y), (400, y))
        for x in (72, 236, 400):
            page.draw_line((x, 100), (x, 160))
        page.insert_htmlbox((76, 104, 232, 126), "Benefit")
        page.insert_htmlbox((240, 104, 396, 126), "You pay")
        page.insert_htmlbox((76, 134, 232, 156), "Hearing aid")
        page.insert_htmlbox((240, 134, 396, 156), f'<span style="font-size:6px">{amount}</span>')
        page.insert_text((72, 700), note, fontsize=7)
        pdf.save(path)


class HarnessTests(unittest.TestCase):
    def read(self, amount: str, **options: str) -> dict:
        with tempfile.TemporaryDirectory() as folder:
            make_guide(Path(folder) / "x.pdf", amount, **options)
            return harness.extract(Path(folder) / "x.pdf")["pages"][0]

    def test_worded_marks_are_taken_out_and_linked(self) -> None:
        for words in ("Note 1, Page 1", "Superscript 1 refers to footnote 1 on page 1.", "Superscripts 1 refer to 1 on page no 1"):
            page = self.read(f"$2,500 {words}")
            table = page["tables"][0]
            self.assertEqual(table["rows"][1][1]["runs"], [{"text": "$2,500"}, {"mark": "1", "page": "1"}])
            self.assertEqual([(note["text"], note["applies_to"]) for note in table["footnotes"]], [("Calendar year deductible applies to this.", [[2, 2]])])
            self.assertEqual(page["problems"], [])

    def test_a_raised_number_is_not_part_of_the_amount(self) -> None:
        page = self.read("$2,500<sup>1</sup>")
        self.assertEqual(harness.plain(page["tables"][0]["rows"][1][1]["runs"]), "$2,500")
        self.assertEqual([(item["reads_as"], item["is"], item["mark"]) for item in page["amounts_fixed"]], [("$2,5001", "$2,500", "1")])

    def test_a_mark_without_a_note_and_a_note_without_a_mark_are_reported(self) -> None:
        self.assertIn("No note 3", self.read("$5 Note 3, Page 1")["problems"][0])
        self.assertEqual([note["used"] for note in self.read("$2,5001")["notes"]], [False])  # an amount is never split by guessing

    def test_a_phone_number_is_not_a_note(self) -> None:
        self.assertEqual(self.read("$5", note="1-800-821-6136 is the number to call")["notes"], [])


class TabTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "crawl"
        original = auth._ITERATIONS
        auth.hash_password.__kwdefaults__["iterations"] = 1000
        self.addCleanup(auth.hash_password.__kwdefaults__.__setitem__, "iterations", original)
        self.pdf = self.root / "raw" / "medical" / "fehb" / f"{NAME}.pdf"
        make_guide(self.pdf, "$2,500 Note 1, Page 1")
        (self.root / "guide_tables").mkdir()
        shutil.copy(CODE, self.root / "guide_tables" / CODE.name)
        self.app = create_app(self.root / "runs", crawl_root=self.root)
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

    async def test_build_read_and_approve(self) -> None:
        self.assertEqual(await self.send("operator", "/api/guides"), [])
        first = await self.send("operator", "/api/guides/build", method="POST")
        self.assertEqual(first["summary"], "1 guides read: 0 the same as before, 1 changed.")
        self.assertEqual((await self.send("operator", "/api/guides"))[0]["with_footnotes"], 1)
        detail = await self.send("operator", f"/api/guides/document?id={NAME}")
        self.assertTrue((await self.send("operator", f"/api/guides/image?id={NAME}&page=1")).startswith(b"\x89PNG"))
        await self.send("admin", f"/api/guides/image?id={NAME}&page=9", 404)
        approve = {"method": "POST", "id": NAME, "approved": True}
        await self.send("operator", "/api/guides/approve", 403, spec_sha256=detail["spec_sha256"], **approve)
        await self.send("admin", "/api/guides/approve", 409, spec_sha256="another", **approve)
        await self.send("admin", "/api/guides/approve", spec_sha256=detail["spec_sha256"], **approve)
        self.assertTrue((await self.send("operator", "/api/guides"))[0]["approved"])

        # The same PDF gives the same spec, so the approval stays. A new PDF ends it.
        self.assertIn("1 the same", (await self.send("admin", "/api/guides/build", method="POST"))["summary"])
        self.assertTrue((await self.send("operator", "/api/guides"))[0]["approved"])
        make_guide(self.pdf, "$3,000 Note 1, Page 1")
        await self.send("admin", "/api/guides/build", method="POST")
        self.assertFalse((await self.send("operator", "/api/guides"))[0]["approved"])

    async def test_a_guide_that_is_not_public_is_for_admins(self) -> None:
        await self.send("admin", "/api/guides/build", method="POST")
        self.label("internal")
        await self.send("operator", f"/api/guides/document?id={NAME}", 403)
        await self.send("admin", f"/api/guides/document?id={NAME}")


if __name__ == "__main__":
    unittest.main()
