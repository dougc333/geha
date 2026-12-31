"""The web API with a fake queue: what it accepts, what it refuses and which files it shows. No model is called."""
from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from aiohttp.test_utils import AioHTTPTestCase

from . import backend
from .run_store import RunStore


class ApiTests(AioHTTPTestCase):
    async def get_application(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.store, self.queue = RunStore(self.folder / "state.sqlite3"), Mock()
        self.enterContext(patch.dict(os.environ, {"MOCK_LLM": "1"}))
        self.enterContext(patch.object(backend, "mock_llm_enabled", return_value=True))
        with patch.object(backend, "RunStore", return_value=self.store), \
                patch.object(backend, "ElasticJobQueue", return_value=self.queue):
            return backend.create_app()

    async def test_a_new_run_is_saved_and_queued(self):
        response = await self.client.post("/api/runs", json={"document": backend.DEFAULT_DOCUMENT, "delay_seconds": 0})
        self.assertEqual(response.status, 202)
        run_id = (await response.json())["run_id"]
        self.assertEqual(self.store.get(run_id)["status"], "queued")
        self.assertEqual(self.queue.send.call_args.args[0]["run_id"], run_id)

    async def test_bad_requests_never_reach_the_queue(self):
        for body in ({"document": "../../etc/passwd"}, {"provider": "other"}, {"layout": "other"}, {"delay_seconds": 99}):
            with self.subTest(body=body):
                self.assertEqual((await self.client.post("/api/runs", json=body)).status, 400)
        self.queue.send.assert_not_called()

    async def test_a_broken_queue_marks_the_run_failed(self):
        self.queue.send.side_effect = OSError("queue is down")
        response = await self.client.post("/api/runs", json={})
        self.assertEqual(response.status, 503)
        self.assertEqual(self.store.get((await response.json())["run_id"])["status"], "failed")

    async def test_events_go_on_from_the_last_one_seen(self):
        self.store.create("run-1", backend.DEFAULT_DOCUMENT)
        for page in (1, 2, 3):
            self.store.append_event("run-1", {"type": "page_ready", "page": page})
        self.store.finish("run-1", "succeeded")
        response = await self.client.get("/api/runs/run-1/events", headers={"Last-Event-ID": "2"})
        text = await response.text()
        pages = [json.loads(line[6:]).get("page") for line in text.splitlines() if line.startswith("data: ")]
        self.assertEqual(pages, [3, None])
        self.assertEqual((await self.client.get("/api/runs/missing/events")).status, 404)

    async def test_only_files_in_the_allowed_folders_are_shown(self):
        allowed, private = self.folder / "runs", self.folder / "private.html"
        allowed.mkdir()
        (allowed / "page.html").write_text("<p>page</p>")
        private.write_text("private")
        (allowed / "link.html").symlink_to(private)
        with patch.object(backend, "ALLOWED_ARTIFACT_ROOTS", (allowed.resolve(),)):
            async def get(path):
                return await self.client.get("/api/artifact", params={"path": str(path)})

            page = await get(allowed / "page.html")
            self.assertEqual((page.status, await page.text()), (200, "<p>page</p>"))
            self.assertIn("default-src 'none'", page.headers["Content-Security-Policy"])
            self.assertEqual((await get(private)).status, 403)
            self.assertEqual((await get(allowed / ".." / "private.html")).status, 403)
            self.assertEqual((await get(allowed / "link.html")).status, 403)
            self.assertEqual((await get(allowed / "missing.html")).status, 404)


if __name__ == "__main__":
    import unittest

    unittest.main()
