"""The worker's handling of each kind of job, with a fake queue and a fake agent. Nothing is sent and no model is called."""
from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from . import worker
from .backend import DEFAULT_DOCUMENT
from .job_queue import ReceivedJob
from .run_store import RunStore


class Stop(Exception):
    """Ends the worker's endless loop when the fake queue is empty."""


class FakeQueue:
    queue_url = "test"

    def __init__(self, payload):
        self.jobs = [ReceivedJob("receipt", payload)]
        self.acknowledged = []

    def receive(self):
        if not self.jobs:
            raise Stop
        return self.jobs.pop()

    def acknowledge(self, job):
        self.acknowledged.append(job.payload["run_id"])


class WorkerTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = RunStore(Path(folder.name) / "state.sqlite3")
        self.store.create("run-1", DEFAULT_DOCUMENT)
        self.enterContext(self.assertLogs(worker.LOGGER))

    def work(self, run_id="run-1", document=DEFAULT_DOCUMENT, error=None):
        queue, runs = FakeQueue({"run_id": run_id, "document": document}), []

        class FakeAgent:
            def __init__(self, run, *args, **kwargs):
                self.run = run

            def execute(self):
                runs.append(self.run.run_id)
                if error:
                    raise error
                self.run.finish()

        with patch.object(worker, "RunStore", return_value=self.store), \
                patch.object(worker, "ElasticJobQueue", return_value=queue), \
                patch.object(worker, "IngestionDemoAgent", FakeAgent), self.assertRaises(Stop):
            worker.main()
        return runs, queue.acknowledged

    def test_a_finished_job_leaves_the_queue(self):
        self.assertEqual(self.work(), (["run-1"], ["run-1"]))
        self.assertEqual(self.store.get("run-1")["status"], "succeeded")

    def test_a_job_delivered_twice_runs_once(self):
        self.work()
        self.assertEqual(self.work(), ([], ["run-1"]))

    def test_an_unknown_run_is_dropped(self):
        self.assertEqual(self.work(run_id="missing"), ([], ["missing"]))

    def test_an_unknown_document_fails_without_running(self):
        self.assertEqual(self.work(document="forms/other.pdf"), ([], ["run-1"]))
        self.assertEqual(self.store.get("run-1")["status"], "failed")

    def test_an_error_marks_the_run_failed_and_the_worker_goes_on(self):
        runs, _ = self.work(error=RuntimeError("broken page"))
        self.assertEqual(runs, ["run-1"])
        record = self.store.get("run-1")
        self.assertEqual(record["status"], "failed")
        self.assertIn("broken page", record["error"])


if __name__ == "__main__":
    unittest.main()
