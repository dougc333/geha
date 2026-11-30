"""Start and track extraction attempts for the current approved page revision."""
from datetime import timedelta

from temporalio.client import WorkflowExecutionStatus
from temporalio.common import WorkflowIDReusePolicy
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.service import RPCError, RPCStatusCode

from common import QUEUE, extraction_dir, read_json, write_json
from pipeline_workflows import PageExtractionWorkflow

APPROVAL_REQUIRED = "Approve the current boxes before extracting."


def approved_revision(folder, revision=None):
    review = folder / "review.json"
    if not review.is_file():
        raise ValueError(APPROVAL_REQUIRED)
    current = read_json(review)
    if current.get("approved") is not True or revision not in (None, current["revision"]):
        raise ValueError(APPROVAL_REQUIRED)
    snapshot = folder / "approvals" / f"{current['revision']}.json"
    if not snapshot.is_file():
        raise ValueError(APPROVAL_REQUIRED)
    approval = read_json(snapshot)
    if (approval.get("approved") is not True or approval.get("revision") != current["revision"]
        or approval["boxes"] != current["boxes"]):
        raise ValueError(APPROVAL_REQUIRED)
    if not approval["boxes"]:
        raise ValueError("Add and approve at least one box before extracting.")
    return current


def latest_attempt(folder, review):
    directory = extraction_dir(folder, review["revision"])
    records = directory.glob("attempt-*/run.json")
    latest = max(records, key=lambda path: int(path.parent.name.split("-")[1]), default=None)
    if latest:
        return read_json(latest)
    # Earlier releases recorded the initial run in review.json.
    return {"attempt": 0, "workflow_id": review.get("workflow_id")}


def latest_completed_extraction(folder):
    """Return the newest complete, persisted extraction without starting a workflow."""
    root = folder / "extractions"
    candidates = []
    if not root.is_dir():
        return None, []
    for revision_dir in root.iterdir():
        if not revision_dir.is_dir() or not revision_dir.name.isdigit():
            continue
        revision = int(revision_dir.name)
        approval_path = folder / "approvals" / f"{revision}.json"
        expected = len(read_json(approval_path).get("boxes", [])) if approval_path.is_file() else 0
        attempts = [item for item in revision_dir.glob("attempt-*") if item.is_dir()]
        # Earlier releases wrote result folders directly below the revision.
        attempts.append(revision_dir)
        for attempt_dir in attempts:
            attempt = int(attempt_dir.name.split("-")[1]) if attempt_dir.name.startswith("attempt-") else 0
            reports = list(attempt_dir.glob("*/verification.json"))
            if reports and (expected == 0 or len(reports) == expected):
                candidates.append(((revision, attempt), reports))
    if not candidates:
        return None, []
    (revision, attempt), reports = max(candidates, key=lambda item: item[0])
    return {"revision": revision, "attempt": attempt}, reports


async def extraction_status(client, folder, review):
    run = latest_attempt(folder, review)
    directory = extraction_dir(folder, review["revision"], run["attempt"])
    workflow_status = None
    error_status = None
    if run["workflow_id"]:
        try:
            handle = client.get_workflow_handle(run["workflow_id"])
            description = await handle.describe(rpc_timeout=timedelta(seconds=3))
            workflow_status = description.status
        except RPCError as error:
            error_status = error.status

    # The worker can publish its final report while the status request is in flight.
    reports = list(directory.glob("*/verification.json"))
    complete = bool(reports) and len(reports) == len(review["boxes"])
    state = "completed" if complete else "not-started"
    if workflow_status == WorkflowExecutionStatus.RUNNING:
        state = "running"
    elif workflow_status is not None and (workflow_status != WorkflowExecutionStatus.COMPLETED or not complete):
        state = "failed"
    elif error_status is not None and not complete:
        state = "failed" if error_status == RPCStatusCode.NOT_FOUND else "unavailable"
    return {**run, "state": state}, reports


def extraction_progress(folder, review, attempt):
    directory = extraction_dir(folder, review["revision"], attempt)
    progress = []
    for number, box in enumerate(review["boxes"], start=1):
        path = directory / box["id"] / "progress.json"
        if path.is_file():
            progress.append({"box": number, "events": read_json(path)})
    return progress


async def start_extraction(client, folder, document, page, revision=None, verification_mode="both"):
    if verification_mode != "both":
        raise ValueError("Figure extraction now creates both visual and text reconstructions.")
    review = approved_revision(folder, revision)
    previous, _ = await extraction_status(client, folder, review)
    if previous["state"] == "running":
        return previous
    if previous["state"] == "unavailable":
        raise RuntimeError("Temporal could not confirm the previous extraction status. Try again.")
    revision = review["revision"]
    approved_revision(folder, revision)
    attempt = previous["attempt"] + 1
    workflow_id = f"sec-extract-{document}-{page}-{revision}-attempt-{attempt}"
    try:
        await client.start_workflow(
            PageExtractionWorkflow.run,
            {"document": document, "page": page, "revision": revision, "attempt": attempt,
             "boxes": [box["id"] for box in review["boxes"]],
             "verification_mode": verification_mode},
            id=workflow_id, id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE, task_queue=QUEUE,
            execution_timeout=timedelta(minutes=40), rpc_timeout=timedelta(seconds=5),
        )
    except WorkflowAlreadyStartedError:
        # Another caller already submitted this attempt. Its artifacts remain isolated.
        pass
    run = {"attempt": attempt, "workflow_id": workflow_id,
           "verification_mode": verification_mode}
    write_json(extraction_dir(folder, revision, attempt) / "run.json", run)
    return {**run, "state": "running"}
