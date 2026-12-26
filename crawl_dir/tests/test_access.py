"""Accounts, roles, labels, PII masking and the document database, tested through the HTTP API."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import pymupdf
from aiohttp.test_utils import TestClient, TestServer

from crawl_dir.src.appdb import auth
from crawl_dir.src.appdb.api import APP_HEADER, DB, ROUTE_PERMISSIONS, run_sync
from crawl_dir.src.appdb.pii import mask, mask_corpus_json, mask_json
from crawl_dir.src.pipeline.promotion import promote_run, promotion_blockers
from crawl_dir.src.stats_server import create_app

PASSWORD = "correct horse battery"
HEADERS = {APP_HEADER: "1"}
SECRET = "123-45-6789"
PAGE = f"Prior authorization for infusion. Patient SSN {SECRET}. Call 800-821-6136."


def _write(path: Path, content: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")


class MaskTests(unittest.TestCase):
    def test_masks_personal_values(self) -> None:
        for text, kind in {
            "SSN: 123-45-6789": "ssn", "ref 123-45-6789 on file": "ssn", "Social Security Number 123456789": "ssn",
            "DOB: 01/02/1980": "date_of_birth", "Date of birth January 2, 1980": "date_of_birth",
            "Member ID: G1234567": "member_id", "MRN 00482913": "medical_record",
            "Patient name: Jane Q. Doe": "name", "write to jane.doe@example.com": "email",
            "call (816) 555-0142 now": "phone", "card 4111 1111 1111 1111": "card",
        }.items():
            masked, counts = mask(text)
            self.assertEqual(counts[kind], 1, text)
            self.assertIn("removed]", masked)
            self.assertFalse(any(value in masked for value in ("6789", "1980", "4567", "2913", "Doe", "0142", "1111")), masked)

    def test_leaves_policy_text_and_ids_alone(self) -> None:
        for text in (
            "HCPCS J9264, 1 mg. Effective 5/2/2022. Revised 7/1/2026.", "addb184326c16a940eeb8618808d120321f72d77",
            "Member ID card required", "4111 1111 1111 1112", "$1,234.56 per 100 units", "2026-12-20T02:36:19.443987",
            "Give the member number listed on the card", "pages 100-200-3000", "2005 2006 2007 2008 2009 2010 2011 2012 2013 2014 2015 2016",
            "2016-2017 2017-2018 2018-2019 2019-2020 2020-2021 2021-2022 2022-2023",
        ):
            self.assertEqual(mask(text), (text, {}))
        record = {"sha256": "1" * 64, "rel_path": "a/816-555-0142.pdf", "note": "816-555-0142"}
        self.assertEqual(mask_json(record), {**record, "note": "[phone removed]"})

    def test_pair_is_unmasked_only_if_both_files_are_public(self) -> None:
        pair = {"file_a": "a", "file_b": "b", "sample_only_a": ["SSN 123-45-6789"]}
        self.assertEqual(mask_corpus_json([pair], {"a", "b"}.__contains__), [pair])
        self.assertNotIn("6789", str(mask_corpus_json([pair], {"a"}.__contains__)))


class AccessTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "crawl"
        original = auth._ITERATIONS
        auth.hash_password.__kwdefaults__["iterations"] = 1000
        self.addCleanup(auth.hash_password.__kwdefaults__.__setitem__, "iterations", original)

        self.sha: dict[str, str] = {}
        for name in ("open", "inside", "personal", "new"):
            pdf = self.root / "raw" / "forms" / f"{name}.pdf"
            _write(pdf, f"%PDF {name}")
            self.sha[name] = hashlib.sha256(pdf.read_bytes()).hexdigest()
            folder_path = self.root / "reviewed" / "forms" / name / "v1"
            _write(folder_path / "manifest.json", {"source_sha256": self.sha[name], "promotion_status": "partial"})
            _write(folder_path / "pages" / "page-001.md", f"{name} {PAGE}")
            _write(folder_path / "source.pdf", f"%PDF {name}")
        self.run_dir = self.root / "runs" / "forms" / "new" / "run-1"
        _write(self.run_dir / "input" / "source.pdf", "%PDF new")
        _write(self.run_dir / "run-manifest.json", {
            "family": "forms", "document_id": "new", "document_version": "v2", "source_sha256": self.sha["new"],
            "created_at": "2026-01-01",
        })
        _write(self.run_dir / "qc-report.json", {
            "status": "passed", "page_count": 1, "structural_errors": [],
            "visual_verification": {"status": "passed", "passed_pages": 1, "total_pages": 1},
        })
        chunk = {"chunk_id": "c1", "document_id": "new", "pages": [1], "section": "s", "content_type": "text", "text": PAGE}
        _write(self.run_dir / "candidate" / "chunks.jsonl", json.dumps(chunk) + "\n")
        _write(self.run_dir / "candidate" / "document.md", PAGE)
        (self.run_dir / "candidate" / "tables").mkdir()
        page = self.run_dir / "pages" / "page-001"
        _write(page / "page-manifest.json", {"status": "passed"})
        for name in ("source.pdf", "page.md", "page.html"):
            _write(page / name, PAGE)

        self.app = create_app(self.root / "runs", crawl_root=self.root)
        self.db = self.app[DB]
        self.server = TestServer(self.app)
        await self.server.start_server()
        self.addAsyncCleanup(self.server.close)
        await run_sync(self.app)
        with self.db.connect() as conn:
            for name, label in (("open", "public"), ("inside", "internal"), ("personal", "contains_pii")):
                conn.execute("UPDATE documents SET label = ? WHERE sha256 = ?", (label, self.sha[name]))
        self.clients = {}
        for role in auth.ROLES:
            auth.create_user(self.db, f"u-{role}", PASSWORD, role, by="test", must_change=False)
            self.clients[role] = await self.sign_in(f"u-{role}")

    async def client(self) -> TestClient:
        from aiohttp import CookieJar

        client = TestClient(self.server, cookie_jar=CookieJar(unsafe=True))
        self.addAsyncCleanup(client.session.close)
        return client

    async def sign_in(self, name: str, password: str = PASSWORD) -> TestClient:
        client = await self.client()
        response = await client.post("/api/login", json={"username": name, "password": password}, headers=HEADERS)
        self.assertEqual(response.status, 200, await response.text())
        return client

    async def send(self, role: str, method: str, path: str, **kwargs):
        return await self.clients[role].request(method, path, headers=HEADERS, **kwargs)

    async def test_every_route_has_a_rule_and_refuses_strangers_and_wrong_roles(self) -> None:
        stranger = await self.client()
        seen = set()
        for route in self.app.router.routes():
            path = route.resource.canonical if route.resource else ""
            if not path.startswith("/api/") or route.method == "HEAD":
                continue
            seen.add((route.method, path))
            needed = ROUTE_PERMISSIONS[(route.method, path)]
            url = path.replace("{name}", "corpus_analysis").replace("{username}", "nobody")
            if needed == "public":
                continue
            response = await stranger.request(route.method, url, headers=HEADERS, json={})
            self.assertEqual(response.status, 401, path)
            if needed == "signed-in":
                continue
            for role, client in self.clients.items():
                if needed in auth.PERMISSIONS[role]:
                    continue
                response = await client.request(route.method, url, headers=HEADERS, json={})
                self.assertEqual(response.status, 403, f"{role} {route.method} {path}")
        self.assertEqual(seen, set(ROUTE_PERMISSIONS))

    async def test_other_sites_cannot_write_with_the_cookie(self) -> None:
        response = await self.clients["admin"].post("/api/sync")
        self.assertEqual(response.status, 403)
        response = await (await self.client()).post(
            "/api/login", json={"username": "u-admin", "password": PASSWORD}, headers=HEADERS
        )
        cookie = response.headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)

    async def test_labels_decide_who_sees_a_document(self) -> None:
        async def names(role: str, query: str = "") -> set[str]:
            rows = await (await self.send(role, "GET", "/api/approved" + query)).json()
            return {row["document_id"] for row in rows}

        for role in ("viewer", "operator"):
            self.assertEqual(await names(role), {"open", "inside"})
            self.assertEqual(await names(role, "?q=infusion"), {"open", "inside"})
            for hidden in ("personal", "new"):
                for path in ("document", "pdf"):
                    response = await self.send(role, "GET", f"/api/approved/{path}?id=forms/{hidden}/v1")
                    self.assertEqual(response.status, 404)
        self.assertEqual(await names("reviewer"), {"open", "inside", "personal", "new"})

    async def test_text_is_masked_unless_public_or_revealed(self) -> None:
        async def text(role: str, name: str, extra: str = "") -> str:
            response = await self.send(role, "GET", f"/api/approved/document?id=forms/{name}/v1{extra}")
            return await response.text()

        self.assertIn(SECRET, await text("viewer", "open"))
        for role, name in (("viewer", "inside"), ("reviewer", "personal"), ("reviewer", "new"), ("admin", "personal")):
            self.assertNotIn(SECRET, await text(role, name))
        response = await self.send("reviewer", "GET", "/api/approved/document?id=forms/personal/v1&reveal=1")
        self.assertEqual(response.status, 403)
        self.assertIn(SECRET, await text("admin", "personal", "&reveal=1"))
        self.assertEqual(len(self.db.rows("SELECT * FROM audit_log WHERE action = 'pii.reveal'")), 1)
        self.assertEqual((await self.send("viewer", "GET", "/api/approved/pdf?id=forms/open/v1")).status, 200)
        self.assertEqual((await self.send("viewer", "GET", "/api/approved/pdf?id=forms/inside/v1")).status, 403)

    async def test_search_cannot_find_a_masked_value(self) -> None:
        for query in ("123-45-6789", "6789", '" OR 1', "NEAR(", "a*"):
            response = await self.send("admin", "GET", "/api/approved", params={"q": query})
            self.assertEqual((response.status, await response.json()), (200, []), query)

    async def test_chunk_stats_and_promotion_are_not_served(self) -> None:
        for method, path in (("GET", "/api/runs"), ("GET", "/api/stats"), ("POST", "/api/stats"),
                             ("GET", "/api/promotion"), ("POST", "/api/promotion")):
            response = await self.send("admin", method, path + "?run=forms/new/run-1", json={"run": "forms/new/run-1"})
            self.assertEqual(response.status, 404, path)
        self.assertFalse((self.root / "reviewed" / "forms" / "new" / "v2").exists())

    async def test_gate_uses_the_file_named_in_the_page_manifest(self) -> None:
        page = self.run_dir / "pages" / "page-001"
        reviewed = self.root / "reviewed"
        for name in ("final.html", "../../input/source.pdf"):
            _write(page / "page-manifest.json", {"status": "passed", "html": name})
            self.assertEqual(promotion_blockers(self.run_dir), [f"page-001: missing {name}"])
            with self.assertRaises(ValueError):
                promote_run(self.run_dir, reviewed)
            self.assertFalse((reviewed / "forms" / "new" / "v2").exists())
        _write(page / "page-manifest.json", {"status": "passed", "html": "final.html"})
        _write(page / "final.html", PAGE)
        self.assertEqual(promotion_blockers(self.run_dir), [])
        self.assertTrue((promote_run(self.run_dir, reviewed) / "pages" / "page-001" / "final.html").is_file())
        await run_sync(self.app)
        self.assertIsNotNone(self.db.row("SELECT 1 FROM approved_documents WHERE id = 'forms/new/v2' AND page_count = 1"))

    async def test_new_pdf_is_scanned_before_any_run(self) -> None:
        for name, text in (("letter", f"SSN: {SECRET}"), ("scan", "")):
            with pymupdf.open() as pdf:
                pdf.new_page().insert_text((72, 72), text)
                pdf.save(self.root / "raw" / "forms" / f"{name}.pdf")
        await run_sync(self.app)
        with self.db.connect() as conn:
            conn.execute("DELETE FROM raw_scans")
        waiting = await (await self.send("admin", "GET", "/api/documents")).json()
        self.assertEqual({row["scan_pending"] for row in waiting}, {1})
        await run_sync(self.app)
        rows = {row["title"]: row for row in await (await self.send("admin", "GET", "/api/documents")).json()}
        self.assertEqual((rows["letter"]["scanned"], rows["letter"]["findings"], rows["letter"]["label"]), (1, {"ssn": 1}, None))
        self.assertEqual((rows["scan"]["scanned"], rows["scan"]["scan_pending"], rows["scan"]["findings"]), (0, 0, {}))
        self.assertNotIn(SECRET, str(self.db.rows("SELECT * FROM raw_scans")))
        body = {"sha256": [rows["letter"]["sha256"]], "label": "public"}
        self.assertEqual((await self.send("admin", "PATCH", "/api/documents/labels", json=body)).status, 409)

    async def test_label_change_needs_confirmation_and_is_logged(self) -> None:
        body = {"sha256": [self.sha["personal"]], "label": "public"}
        self.assertEqual((await self.send("admin", "PATCH", "/api/documents/labels", json=body)).status, 409)
        response = await self.send("admin", "PATCH", "/api/documents/labels", json={**body, "confirm_personal": True})
        self.assertEqual(await response.json(), {"changed": 1})
        await run_sync(self.app)
        row = self.db.row("SELECT label, labeled_by FROM documents WHERE sha256 = ?", (self.sha["personal"],))
        self.assertEqual(row, {"label": "public", "labeled_by": "u-admin"})
        with self.assertRaises(sqlite3.DatabaseError):
            with self.db.connect() as conn:
                conn.execute("DELETE FROM audit_log")

    async def test_account_rules(self) -> None:
        response = await self.send("admin", "POST", "/api/users", json={"username": "ann", "password": "7 chars", "role": "viewer"})
        self.assertEqual(response.status, 422)
        body = {"username": "ann", "password": PASSWORD, "role": "viewer"}
        self.assertEqual((await self.send("admin", "POST", "/api/users", json=body)).status, 201)
        ann = await self.sign_in("ann")
        self.assertEqual((await ann.get("/api/approved")).status, 403)
        change = {"current": PASSWORD, "new": "another long phrase"}
        self.assertEqual((await ann.post("/api/password", json=change, headers=HEADERS)).status, 200)
        self.assertEqual((await ann.get("/api/me")).status, 401)
        ann = await self.sign_in("ann", "another long phrase")
        self.assertEqual((await ann.get("/api/approved")).status, 200)
        self.assertEqual((await self.send("admin", "PATCH", "/api/users/ann", json={"active": False})).status, 200)
        self.assertEqual((await ann.get("/api/approved")).status, 401)
        response = await self.send("admin", "PATCH", "/api/users/u-admin", json={"role": "viewer"})
        self.assertEqual(response.status, 422)
        self.assertNotIn(PASSWORD, str(self.db.rows("SELECT * FROM users")) + str(self.db.rows("SELECT * FROM audit_log")))

    async def test_repeated_failures_are_blocked(self) -> None:
        client = await self.client()
        for _ in range(5):
            response = await client.post("/api/login", json={"username": "u-admin", "password": "wrong"}, headers=HEADERS)
            self.assertEqual(response.status, 401)
        response = await client.post("/api/login", json={"username": "u-admin", "password": PASSWORD}, headers=HEADERS)
        self.assertIn("Too many", await response.text())


if __name__ == "__main__":
    unittest.main()
