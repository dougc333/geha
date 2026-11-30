"""MCP stdio interface to the local document workflows."""
from datetime import timedelta
from typing import Literal
from uuid import uuid4

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from typing_extensions import TypedDict
from temporalio.client import Client
from temporalio.service import RPCError

from common import ADDRESS, QUEUE, active_documents, page_dir
from crawl_workflow import CrawlWorkflow
from extraction_runs import start_extraction
from pipeline_workflows import (
    ChunkifyWorkflow, CohereIndexWorkflow, CohereSearchWorkflow, DetectionWorkflow,
    RagasWorkflow, SearchWorkflow,
)

server = MCPServer("sec-crawler")


class WorkflowResult(TypedDict):
    workflow_id: str


class SearchResult(WorkflowResult):
    matches: list[dict]


async def submit(entry, *args, seconds=1800) -> WorkflowResult:
    client = await Client.connect(ADDRESS)
    handle = await client.start_workflow(entry, args=args, id=f"sec-tool-{uuid4().hex}",
                                         task_queue=QUEUE, execution_timeout=timedelta(seconds=seconds))
    return {"workflow_id": handle.id}


@server.tool()
async def crawl_sec_pdfs() -> WorkflowResult:
    """Download the two pinned EDGAR PDFs and return the Temporal run handle."""
    return await submit(CrawlWorkflow.run, uuid4().hex[:10], "sec", True, seconds=120)


@server.tool()
async def detect_pdf_regions() -> WorkflowResult:
    """Split local PDFs, render page previews, and propose tables and figures."""
    # One document at a time in the standard threaded worker. Use the benchmark CLI for process workers.
    return await submit(DetectionWorkflow.run, active_documents(), "standard")


@server.tool()
async def extract_approved_page(document: str, page: int) -> WorkflowResult:
    """Extract tables and tabulatable figures only from the current human-approved revision."""
    try:
        folder = page_dir(document, page)
        client = await Client.connect(ADDRESS)
        run = await start_extraction(client, folder, document, page)
    except RPCError as error:
        raise ToolError("Temporal could not start extraction. Try again.") from error
    except (ValueError, RuntimeError) as error:
        raise ToolError(str(error)) from error
    return {"workflow_id": run["workflow_id"]}


@server.tool()
async def chunkify_pdfs(documents: list[str] | None = None) -> WorkflowResult:
    """Wait for document approval, then build Docling and native page chunk indexes."""
    selected = documents or active_documents()
    if not selected or any(key not in active_documents() for key in selected):
        raise ToolError("Choose one or more active documents")
    return await submit(ChunkifyWorkflow.run, selected, seconds=7 * 24 * 60 * 60)


@server.tool()
async def index_cohere_embeddings() -> WorkflowResult:
    """Wait for Microsoft approval, then build Cohere vectors and SQLite BM25."""
    return await submit(CohereIndexWorkflow.run, seconds=7 * 24 * 60 * 60)


@server.tool()
async def evaluate_chunking() -> WorkflowResult:
    """Run non-LLM Ragas retrieval scoring for both chunk strategies."""
    return await submit(RagasWorkflow.run, active_documents())


async def search_pdf_chunks(strategy: Literal["docling", "single-page"],
                            method: Literal["bm25", "vector", "hybrid"],
                            query: str, limit: int = 3) -> SearchResult:
    """Retrieve source-page chunks and their rank through a Temporal search."""
    client = await Client.connect(ADDRESS)
    handle = await client.start_workflow(SearchWorkflow.run, args=[strategy, method, query, limit],
                                         id=f"sec-query-{uuid4().hex}", task_queue=QUEUE,
                                         execution_timeout=timedelta(seconds=240))
    return {"workflow_id": handle.id, "matches": await handle.result()}


@server.tool()
async def search_bm25(strategy: Literal["docling", "single-page"], query: str, limit: int = 3) -> SearchResult:
    """Retrieve source-page chunks through SQLite FTS5 BM25."""
    return await search_pdf_chunks(strategy, "bm25", query, limit)


@server.tool()
async def search_vector(strategy: Literal["docling", "single-page"], query: str, limit: int = 3) -> SearchResult:
    """Retrieve source-page chunks by cosine similarity of character TF-IDF vectors."""
    return await search_pdf_chunks(strategy, "vector", query, limit)


@server.tool()
async def search_hybrid(strategy: Literal["docling", "single-page"], query: str, limit: int = 3) -> SearchResult:
    """Retrieve source-page chunks by reciprocal rank fusion of BM25 and vector results."""
    return await search_pdf_chunks(strategy, "hybrid", query, limit)


async def search_cohere(method: Literal["bm25", "vector", "hybrid"],
                        query: str, limit: int = 3) -> SearchResult:
    client = await Client.connect(ADDRESS)
    handle = await client.start_workflow(
        CohereSearchWorkflow.run, args=[method, query, limit], id=f"sec-cohere-query-{uuid4().hex}",
        task_queue=QUEUE, execution_timeout=timedelta(seconds=240),
    )
    return {"workflow_id": handle.id, "matches": await handle.result()}


@server.tool()
async def search_cohere_bm25(query: str, limit: int = 3) -> SearchResult:
    """Search the canonical Docling chunks with SQLite FTS5 BM25."""
    return await search_cohere("bm25", query, limit)


@server.tool()
async def search_cohere_vector(query: str, limit: int = 3) -> SearchResult:
    """Search the canonical Docling chunks using Cohere query embeddings."""
    return await search_cohere("vector", query, limit)


@server.tool()
async def search_cohere_hybrid(query: str, limit: int = 3) -> SearchResult:
    """Fuse Cohere vector and SQLite BM25 rankings over the same canonical chunks."""
    return await search_cohere("hybrid", query, limit)


if __name__ == "__main__":
    server.run(transport="stdio")
