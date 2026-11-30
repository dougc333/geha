"""Activity orchestration. All file, model, and network work stays in Activities."""
import asyncio
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy


async def operation(name, *args, seconds=180, result_type=dict):
    return await workflow.execute_activity(
        name, args=args, result_type=result_type,
        start_to_close_timeout=timedelta(seconds=seconds),
        schedule_to_close_timeout=timedelta(seconds=seconds + 60),
        retry_policy=RetryPolicy(maximum_attempts=1),
    )


async def cohere_operation(name, *args, seconds=300, result_type=dict):
    return await workflow.execute_activity(
        name, args=args, result_type=result_type,
        start_to_close_timeout=timedelta(seconds=seconds),
        schedule_to_close_timeout=timedelta(seconds=seconds + 300),
        heartbeat_timeout=timedelta(seconds=90),
        retry_policy=RetryPolicy(
            initial_interval=timedelta(seconds=2), backoff_coefficient=2,
            maximum_interval=timedelta(seconds=30), maximum_attempts=5,
        ),
    )


async def wait_for_chunk_approval(document: str) -> dict:
    while True:
        status = await operation("check_document_chunk_approval", document, seconds=30)
        if status["approved"]:
            return status
        await workflow.sleep(timedelta(seconds=30))


STAGE_NAMES = {
    1: "download",
    2: "markdown",
    3: "approval",
    4: "chunks",
    5: "indexes",
}


@workflow.defn
class PipelineStageWorkflow:
    """One independently runnable, queryable, and restartable pipeline stage."""

    def __init__(self):
        self._state = {
            "stage": None,
            "name": None,
            "status": "pending",
            "message": "Waiting",
            "result": None,
        }

    def _update(self, status: str, message: str, **values):
        self._state.update({"status": status, "message": message, **values})
        self._state["updated_at"] = workflow.now().isoformat()

    @workflow.query
    def state(self) -> dict:
        return self._state

    @workflow.run
    async def run(self, request: dict) -> dict:
        stage = int(request["stage"])
        if stage not in STAGE_NAMES:
            raise ValueError("Pipeline stage must be between 1 and 5")
        backend = request.get("index_backend", "local")
        method = request.get("retrieval_method", "hybrid")
        self._state.update({
            "stage": stage,
            "name": STAGE_NAMES[stage],
            "config": {"index_backend": backend, "retrieval_method": method},
            "started_at": workflow.now().isoformat(),
        })
        self._update("running", f"Validating prerequisites for stage {stage}")
        try:
            prerequisites = await operation("validate_pipeline_stage", stage, request, seconds=60)
            self._update("running", f"Stage {stage} prerequisites validated", prerequisites=prerequisites)
            if stage == 1:
                snapshot = "stage" + workflow.info().run_id.replace("-", "")[:12]
                result = await operation("ensure_document_pdf", "microsoft", snapshot, "sec", seconds=180)
                message = f"Source PDF {result['status']} and checksum validated"
            elif stage == 2:
                self._update("running", "Detecting the PDF and converting it to Markdown")
                detection = await operation("detect_document", "microsoft", "standard", seconds=600)
                markdown = await operation("convert_document_to_markdown", "microsoft", seconds=1200)
                result = {"detection": detection, "markdown": markdown}
                message = f"Converted {markdown['pages']} pages to pdf/microsoft/microsoft.md"
            elif stage == 3:
                while True:
                    approval = await operation("check_document_chunk_approval", "microsoft", seconds=30)
                    if approval["approved"]:
                        break
                    self._update(
                        "running",
                        f"Waiting: {approval['approved_pages']} of {approval['expected_pages']} pages approved",
                        approval=approval,
                    )
                    await workflow.sleep(timedelta(seconds=30))
                result = approval
                message = f"Approval gate opened by {approval['approved_by']}"
            elif stage == 4:
                self._update("running", "Generating canonical Docling hierarchical chunks")
                chunks = await operation("export_canonical_chunks", "microsoft", seconds=1800)
                result = {key: value for key, value in chunks.items() if key != "chunks"}
                message = f"Generated {chunks['chunk_count']} canonical chunks"
            else:
                self._update("running", f"Building {backend} indexes for {method} retrieval")
                if backend == "local":
                    result = await operation("build_canonical_local_index", seconds=600)
                else:
                    plan = await operation("prepare_cohere_index", seconds=60)
                    self._update(
                        "running",
                        f"Embedding {plan['chunks']} chunks in {plan['batches']} Cohere batches",
                        plan=plan,
                    )
                    batches = await asyncio.gather(*(
                        cohere_operation("embed_cohere_batch", plan["id"], batch, seconds=300)
                        for batch in range(plan["batches"])
                    ))
                    result = await operation("finalize_cohere_index", plan["id"], seconds=180)
                    result["batch_results"] = batches
                result["selected_retrieval_method"] = method
                message = f"{backend.title()} indexes ready for {method} retrieval"
            self._update(
                "completed", message, result=result,
                completed_at=workflow.now().isoformat(),
            )
            return {"stage": stage, "name": STAGE_NAMES[stage], "message": message, "result": result}
        except Exception as error:
            self._update(
                "failed", str(error), error=str(error),
                completed_at=workflow.now().isoformat(),
            )
            raise


@workflow.defn
class DurableDocumentPipelineV2Workflow:
    """Five-stage parent pipeline composed from independently restartable children."""

    def __init__(self):
        self._state = {
            "version": 2,
            "phase": "not-started",
            "current_stage": None,
            "message": "Workflow has not started",
            "config": {},
            "stages": [
                {"number": number, "name": name, "status": "pending", "message": "Waiting"}
                for number, name in STAGE_NAMES.items()
            ],
            "result": None,
        }

    @workflow.query
    def state(self) -> dict:
        return self._state

    @workflow.run
    async def run(self, request: dict) -> dict:
        backend = request.get("index_backend", "local")
        method = request.get("retrieval_method", "hybrid")
        if backend not in {"local", "cohere"} or method not in {"bm25", "vector", "hybrid"}:
            raise ValueError("Invalid index backend or retrieval method")
        self._state.update({
            "phase": "running",
            "config": {"index_backend": backend, "retrieval_method": method},
            "started_at": workflow.now().isoformat(),
        })
        results = {}
        try:
            for number, name in STAGE_NAMES.items():
                child_id = f"{workflow.info().workflow_id}-stage-{number}"
                stage = self._state["stages"][number - 1]
                stage.update({
                    "status": "running",
                    "message": f"Running stage {number}: {name}",
                    "child_workflow_id": child_id,
                    "started_at": workflow.now().isoformat(),
                })
                self._state.update({
                    "current_stage": number,
                    "message": stage["message"],
                    "updated_at": workflow.now().isoformat(),
                })
                child = await workflow.execute_child_workflow(
                    PipelineStageWorkflow.run,
                    args=[{
                        "stage": number,
                        "document": "microsoft",
                        "index_backend": backend,
                        "retrieval_method": method,
                    }],
                    id=child_id,
                    execution_timeout=timedelta(days=7 if number == 3 else 1),
                )
                results[name] = child["result"]
                stage.update({
                    "status": "completed",
                    "message": child["message"],
                    "result": child["result"],
                    "completed_at": workflow.now().isoformat(),
                })
            self._state.update({
                "phase": "completed",
                "current_stage": None,
                "message": "Durable document pipeline completed",
                "result": results,
                "completed_at": workflow.now().isoformat(),
                "updated_at": workflow.now().isoformat(),
            })
            return results
        except Exception as error:
            number = self._state.get("current_stage")
            if number:
                self._state["stages"][number - 1].update({
                    "status": "failed", "message": str(error), "error": str(error),
                    "completed_at": workflow.now().isoformat(),
                })
            self._state.update({
                "phase": "failed", "message": str(error), "error": str(error),
                "updated_at": workflow.now().isoformat(),
            })
            raise


@workflow.defn
class DurableDocumentPipelineWorkflow:
    """Canonical PDF -> Markdown -> approval -> chunks -> indexes pipeline."""

    def __init__(self):
        self._state = {
            "phase": "not-started",
            "current_stage": None,
            "message": "Workflow has not started",
            "config": {},
            "stages": [
                {"number": 1, "name": "download", "status": "pending", "message": "Waiting"},
                {"number": 2, "name": "markdown", "status": "pending", "message": "Waiting"},
                {"number": 3, "name": "approval", "status": "pending", "message": "Waiting"},
                {"number": 4, "name": "chunks", "status": "pending", "message": "Waiting"},
                {"number": 5, "name": "indexes", "status": "pending", "message": "Waiting"},
            ],
            "result": None,
        }

    def _updated(self):
        self._state["updated_at"] = workflow.now().isoformat()

    def _stage(self, number: int) -> dict:
        return self._state["stages"][number - 1]

    def _start(self, number: int, message: str):
        self._state["phase"] = "running"
        self._state["current_stage"] = number
        self._state["message"] = message
        self._stage(number).update({"status": "running", "message": message, "started_at": workflow.now().isoformat()})
        self._updated()

    def _progress(self, number: int, message: str, **details):
        self._state["message"] = message
        self._stage(number).update({"message": message, **details})
        self._updated()

    def _complete(self, number: int, message: str, result: dict):
        self._stage(number).update({
            "status": "completed", "message": message, "result": result,
            "completed_at": workflow.now().isoformat(),
        })
        self._state["message"] = message
        self._updated()

    @workflow.query
    def state(self) -> dict:
        return self._state

    @workflow.run
    async def run(self, request: dict) -> dict:
        backend = request.get("index_backend", "local")
        method = request.get("retrieval_method", "hybrid")
        if backend not in {"local", "cohere"} or method not in {"bm25", "vector", "hybrid"}:
            raise ValueError("Invalid index backend or retrieval method")
        self._state["config"] = {"index_backend": backend, "retrieval_method": method}
        self._state["started_at"] = workflow.now().isoformat()
        results = {}
        try:
            self._start(1, "Ensuring the Microsoft source PDF is available and checksum-valid")
            snapshot = "pipeline" + workflow.info().run_id.replace("-", "")[:12]
            downloaded = await operation("ensure_document_pdf", "microsoft", snapshot, "sec", seconds=180)
            results["download"] = downloaded
            self._complete(1, f"Source PDF {downloaded['status']} and checksum validated", downloaded)

            self._start(2, "Rendering pages and converting the whole PDF to Markdown")
            detection = await operation("detect_document", "microsoft", "standard", seconds=600)
            markdown = await operation("convert_document_to_markdown", "microsoft", seconds=1200)
            results["detection"] = detection
            results["markdown"] = markdown
            self._complete(2, f"Converted {markdown['pages']} pages to pdf/microsoft/microsoft.md", markdown)

            self._start(3, "Waiting for checksum-bound page or Markdown approval")
            while True:
                approval = await operation("check_document_chunk_approval", "microsoft", seconds=30)
                self._progress(
                    3,
                    "Approval gate open" if approval["approved"] else
                    f"Waiting: {approval['approved_pages']} of {approval['expected_pages']} pages approved",
                    approval=approval,
                )
                if approval["approved"]:
                    break
                await workflow.sleep(timedelta(seconds=30))
            results["approval"] = approval
            self._complete(3, f"Approval gate opened by {approval['approved_by']}", approval)

            self._start(4, "Generating canonical Docling hierarchical chunks")
            chunks = await operation("export_canonical_chunks", "microsoft", seconds=1800)
            chunk_summary = {key: value for key, value in chunks.items() if key != "chunks"}
            results["chunks"] = chunk_summary
            self._complete(4, f"Generated {chunks['chunk_count']} canonical chunks", chunk_summary)

            self._start(5, f"Building {backend} indexes for {method} retrieval")
            if backend == "local":
                indexes = await operation("build_canonical_local_index", seconds=600)
            else:
                plan = await operation("prepare_cohere_index", seconds=60)
                self._progress(5, f"Embedding {plan['chunks']} chunks in {plan['batches']} Cohere batches", plan=plan)
                batches = await asyncio.gather(*(
                    cohere_operation("embed_cohere_batch", plan["id"], batch, seconds=300)
                    for batch in range(plan["batches"])
                ))
                indexes = await operation("finalize_cohere_index", plan["id"], seconds=180)
                indexes["batch_results"] = batches
            indexes["selected_retrieval_method"] = method
            results["indexes"] = indexes
            self._complete(5, f"{backend.title()} indexes ready for {method} retrieval", indexes)

            self._state.update({
                "phase": "completed", "current_stage": None,
                "message": "Durable document pipeline completed",
                "completed_at": workflow.now().isoformat(), "result": results,
            })
            self._updated()
            return results
        except Exception as error:
            number = self._state.get("current_stage")
            if number:
                self._stage(number).update({
                    "status": "failed", "message": str(error), "error": str(error),
                    "completed_at": workflow.now().isoformat(),
                })
            self._state.update({"phase": "failed", "message": str(error), "error": str(error)})
            self._updated()
            raise


@workflow.defn
class DetectionWorkflow:
    @workflow.run
    async def run(self, documents: list[str], mode: str) -> list[dict]:
        if mode == "parallel":
            return await asyncio.gather(*(operation("detect_document", key, mode) for key in documents))
        return [await operation("detect_document", key, mode) for key in documents]


@workflow.defn
class PageExtractionWorkflow:
    @workflow.run
    async def run(self, request: dict) -> list[dict]:
        # Legacy workflow requests omitted both fields; preserve their defaults explicitly.
        attempt = request.get("attempt", 0)
        mode = request.get("verification_mode", "both")
        return [await operation("extract_region", request["document"], request["page"],
                                request["revision"], box, attempt, mode, seconds=900) for box in request["boxes"]]


@workflow.defn
class ChunkifyWorkflow:
    @workflow.run
    async def run(self, documents: list[str]) -> dict:
        approvals = await asyncio.gather(*(wait_for_chunk_approval(key) for key in documents))
        pages = [await operation("chunk_document", key, seconds=900) for key in documents]
        return {"approvals": approvals, "documents": pages,
                "index": await operation("index_chunks", documents)}


@workflow.defn
class CohereIndexWorkflow:
    @workflow.run
    async def run(self) -> dict:
        approval = await wait_for_chunk_approval("microsoft")
        plan = await operation("prepare_cohere_index", seconds=60)
        batches = await asyncio.gather(*(
            cohere_operation("embed_cohere_batch", plan["id"], batch, seconds=300)
            for batch in range(plan["batches"])
        ))
        result = await operation("finalize_cohere_index", plan["id"], seconds=180)
        return {**result, "approval": approval, "batch_results": batches}


@workflow.defn
class RagasWorkflow:
    @workflow.run
    async def run(self, documents: list[str]) -> dict:
        return await operation("evaluate_retrieval", documents, seconds=360)


@workflow.defn
class SearchWorkflow:
    @workflow.run
    async def run(self, strategy: str, method: str, query: str, limit: int) -> list[dict]:
        return await operation("query_index", strategy, method, query, limit, result_type=list[dict])


@workflow.defn
class CohereSearchWorkflow:
    @workflow.run
    async def run(self, method: str, query: str, limit: int) -> list[dict]:
        return await cohere_operation("query_cohere_index", method, query, limit,
                                      seconds=120, result_type=list[dict])


@workflow.defn
class ContextualizeFirstTenWorkflow:
    @workflow.run
    async def run(self) -> dict:
        manifest = await operation("initialize_context_catalog", seconds=60)
        results = []
        # Deliberately sequential: every request has the same document prefix so
        # Fireworks can reuse the previous prefix cache for the next chunk.
        for number in range(1, min(10, manifest["chunk_count"]) + 1):
            results.append(await operation("contextualize_fireworks_chunk", number, False, seconds=240))
        return {"manifest": manifest, "results": results}


@workflow.defn
class ContextualizeChunkWorkflow:
    @workflow.run
    async def run(self, number: int, force: bool = True) -> dict:
        await operation("initialize_context_catalog", seconds=60)
        return await operation("contextualize_fireworks_chunk", number, force, seconds=240)


@workflow.defn
class ContextualizeRangeWorkflow:
    @workflow.run
    async def run(self, start: int, end: int) -> dict:
        manifest = await operation("initialize_context_catalog", seconds=60)
        first = max(1, start)
        last = min(end, manifest["chunk_count"])
        if first > last:
            return {"manifest": manifest, "range": [first, last], "results": []}
        results = []
        # Sequential calls preserve the identical document prefix for Fireworks
        # prompt caching. force=False guarantees completed chunks are skipped.
        for number in range(first, last + 1):
            results.append(await operation("contextualize_fireworks_chunk", number, False, seconds=240))
        return {"manifest": manifest, "range": [first, last], "results": results}
