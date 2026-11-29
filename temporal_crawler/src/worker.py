"""Start the project-local document worker or submit benchmark workflows."""
import argparse
import asyncio
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import nullcontext
from datetime import timedelta
import multiprocessing as mp
import time
from uuid import uuid4

from temporalio.client import Client
from temporalio.worker import SharedStateManager, Worker

from chunks import chunk_document, index_chunks, query_index
from cohere_index import (build_canonical_local_index, embed_cohere_batch, finalize_cohere_index,
                          prepare_cohere_index, query_cohere_index)
from contextual_chunks import contextualize_fireworks_chunk, initialize_context_catalog
from approval_gate import check_document_chunk_approval
from common import ADDRESS, OUTPUT, QUEUE, active_documents, local_cache, write_json
from crawl_workflow import CrawlWorkflow
from crawler import download_pdf, ensure_document_pdf, publish_downloads
from documents import detect_document, extract_region
from evaluate import evaluate_retrieval
from export_document_verification import convert_document_to_markdown
from export_page_aware_chunks import export_canonical_chunks
from pipeline_workflows import (
    ChunkifyWorkflow, CohereIndexWorkflow, CohereSearchWorkflow, DetectionWorkflow, DurableDocumentPipelineWorkflow,
    DurableDocumentPipelineV2Workflow, PipelineStageWorkflow,
    ContextualizeChunkWorkflow, ContextualizeFirstTenWorkflow, ContextualizeRangeWorkflow, PageExtractionWorkflow,
    RagasWorkflow, SearchWorkflow,
)
from pipeline_stage_validation import validate_pipeline_stage


async def main(command):
    local_cache()
    client = await Client.connect(ADDRESS)
    if command == "worker":
        with ThreadPoolExecutor(max_workers=3) as executor:
            print(f"Listening on {QUEUE}", flush=True)
            await Worker(client, task_queue=QUEUE, activity_executor=executor,
                         workflows=[CrawlWorkflow, DetectionWorkflow, PageExtractionWorkflow,
                                    ChunkifyWorkflow, DurableDocumentPipelineWorkflow, CohereIndexWorkflow, CohereSearchWorkflow,
                                    DurableDocumentPipelineV2Workflow, PipelineStageWorkflow,
                                    ContextualizeChunkWorkflow, ContextualizeFirstTenWorkflow, ContextualizeRangeWorkflow,
                                    RagasWorkflow, SearchWorkflow],
                         activities=[download_pdf, ensure_document_pdf, publish_downloads, detect_document, extract_region, chunk_document,
                                     index_chunks, query_index, prepare_cohere_index, embed_cohere_batch,
                                     finalize_cohere_index, query_cohere_index, check_document_chunk_approval,
                                     evaluate_retrieval, initialize_context_catalog,
                                     contextualize_fireworks_chunk, convert_document_to_markdown,
                                     export_canonical_chunks, build_canonical_local_index,
                                     validate_pipeline_stage],
                         max_concurrent_activities=3).run()
        return
    documents = active_documents()
    if not documents:
        raise SystemExit("No input PDFs are available")
    if command == "benchmark":
        results = []
        for mode in ("serial", "parallel"):
            context = mp.get_context("spawn")
            with (context.Manager() if mode == "parallel" else nullcontext()) as manager:
                executor = (ProcessPoolExecutor(max_workers=2, mp_context=context) if manager
                            else ThreadPoolExecutor(max_workers=1))
                with executor:
                    queue = f"sec-detect-{mode}-{uuid4().hex[:8]}"
                    extra = ({"shared_state_manager": SharedStateManager.create_from_multiprocessing(manager)}
                             if manager else {})
                    worker = Worker(client, task_queue=queue, activities=[detect_document],
                                    workflows=[DetectionWorkflow], activity_executor=executor, **extra)
                    async with worker:
                        start = time.perf_counter()
                        data = await client.execute_workflow(
                            DetectionWorkflow.run, args=[documents, mode], id=queue, task_queue=queue,
                            execution_timeout=timedelta(minutes=15),
                        )
                        results.append({"mode": mode, "workflow": queue, "documents": data,
                                        "seconds": round(time.perf_counter() - start, 4)})
                        write_json(OUTPUT / "detection-benchmark.json", results)
                        print(results[-1], flush=True)
        return
    workflow = {"chunk": ChunkifyWorkflow.run, "cohere-index": CohereIndexWorkflow.run,
                "evaluate": RagasWorkflow.run}[command]
    identifier = f"sec-{command}-{uuid4().hex[:8]}"
    print(identifier, flush=True)
    arguments = [] if command == "cohere-index" else [documents]
    timeout = timedelta(days=7) if command in {"chunk", "cohere-index"} else timedelta(minutes=35)
    result = await client.execute_workflow(workflow, *arguments, id=identifier, task_queue=QUEUE,
                                           execution_timeout=timeout)
    print(result["summary"] if command == "evaluate" else result, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["worker", "benchmark", "chunk", "cohere-index", "evaluate"])
    asyncio.run(main(parser.parse_args().command))
