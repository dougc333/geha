"""Chunk Review through the HTTP API, on the same folders the Pipeline tests use."""

from __future__ import annotations

import unittest

from crawl_dir.tests import test_workflow
from crawl_dir.tests.test_workflow import HEADERS, SECRET, make_run
from crawl_dir.src.appdb.api import run_sync


class ChunkReviewTests(test_workflow.WorkflowTests):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.run_id = {}
        for name in ("policy", "guide"):
            self.run_id[name] = f"forms/{name}/run-1"
            make_run(self.root, {"run_id": self.run_id[name], "rel_path": f"forms/{name}.pdf", "version": "1"})
        await run_sync(self.app)

    async def call(self, role: str, method: str, path: str, **options):
        response = await self.clients[role].request(method, path, headers=HEADERS, **options)
        return response.status, (await response.json() if response.content_type == "application/json" else await response.read())

    async def test_verdicts_are_saved_shown_and_undone(self) -> None:
        run = self.run_id["policy"]
        _, data = await self.call("reviewer", "GET", "/api/chunk-review/run", params={"id": run})
        ids = [chunk["id"] for chunk in data["chunks"]]
        self.assertEqual((len(data["page_sizes"]), [chunk["pages"] for chunk in data["chunks"]]), (2, [[1], [2]]))
        for verdict, chunk_ids in (("good", ids), ("problem", ids[:1])):
            body = {"id": run, "chunk_ids": chunk_ids, "verdict": verdict, "note": f"cut off {SECRET}" if verdict == "problem" else ""}
            self.assertEqual((await self.call("reviewer", "POST", "/api/chunk-review", json=body))[0], 200)
        _, data = await self.call("operator", "GET", "/api/chunk-review/run", params={"id": run})
        self.assertEqual([chunk["verdict"] for chunk in data["chunks"]], ["problem", "good"])
        self.assertNotIn(SECRET, data["chunks"][0]["note"])
        self.assertFalse(data["can_review"])
        _, docs = await self.call("operator", "GET", "/api/chunk-review")
        self.assertEqual([(doc["reviewed"], doc["problems"]) for doc in docs if doc["id"] == run], [(2, 1)])
        await self.call("reviewer", "POST", "/api/chunk-review", json={"id": run, "chunk_ids": ids, "verdict": None})
        self.assertEqual(self.db.rows("SELECT * FROM chunk_reviews"), [])

    async def test_who_sees_what(self) -> None:
        status, _ = await self.call("operator", "POST", "/api/chunk-review", json={"id": self.run_id["policy"], "chunk_ids": ["x"], "verdict": "good"})
        self.assertEqual(status, 403)
        _, data = await self.call("reviewer", "GET", "/api/chunk-review/run", params={"id": self.run_id["guide"]})
        self.assertNotIn(SECRET, str(data))
        for name, page, expected in (("policy", "1", 200), ("policy", "3", 404), ("policy", "0", 404), ("guide", "1", 403)):
            status, _ = await self.call("reviewer", "GET", "/api/chunk-review/image", params={"id": self.run_id[name], "page": page})
            self.assertEqual(status, expected, (name, page))

    async def test_bad_requests_are_refused(self) -> None:
        run = self.run_id["policy"]
        for body in ({"chunk_ids": ["nope"], "verdict": "good"}, {"chunk_ids": [], "verdict": "good"}, {"chunk_ids": ["x"], "verdict": "meh"}):
            self.assertEqual((await self.call("reviewer", "POST", "/api/chunk-review", json={"id": run, **body}))[0], 422)


# Only this file's tests: the inherited ones already run in test_workflow.
for _name in dir(test_workflow.WorkflowTests):
    if _name.startswith("test_"):
        setattr(ChunkReviewTests, _name, None)
del _name


if __name__ == "__main__":
    unittest.main()
