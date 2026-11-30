"""Dedicated MCP 2 server for Temporal-backed Cohere indexing and retrieval."""
from datetime import timedelta
from typing import Literal
from uuid import uuid4

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from temporalio.client import Client
from temporalio.service import RPCError
from typing_extensions import TypedDict

from common import ADDRESS, QUEUE
from pipeline_workflows import CohereIndexWorkflow, CohereSearchWorkflow


server = MCPServer(
    "cohere-retrieval",
    title="Cohere Financial Filing Retrieval",
    description="Build and query Cohere and BM25 indexes over approved Docling hierarchical chunks.",
    instructions=(
        "Build the index once with index_cohere_embeddings. Use BM25 for exact terminology, "
        "vector search for semantic similarity, and hybrid search as the default retrieval mode."
    ),
    version="1.0.0",
)


class WorkflowResult(TypedDict):
    workflow_id: str


class SearchResult(WorkflowResult):
    matches: list[dict]


async def temporal_client() -> Client:
    try:
        return await Client.connect(ADDRESS)
    except RPCError as error:
        raise ToolError("Temporal is unavailable at 127.0.0.1:7243") from error


@server.tool()
async def index_cohere_embeddings() -> WorkflowResult:
    """Start a durable build of Cohere vectors and SQLite BM25 over the canonical chunks."""
    client = await temporal_client()
    try:
        handle = await client.start_workflow(
            CohereIndexWorkflow.run,
            id=f"sec-cohere-index-{uuid4().hex}",
            task_queue=QUEUE,
            execution_timeout=timedelta(days=7),
        )
    except RPCError as error:
        raise ToolError("Temporal could not start Cohere indexing") from error
    return {"workflow_id": handle.id}


async def search(method: Literal["bm25", "vector", "hybrid"],
                 query: str, limit: int) -> SearchResult:
    if not query.strip():
        raise ToolError("Query must not be empty")
    if not 1 <= limit <= 20:
        raise ToolError("Limit must be between 1 and 20")
    client = await temporal_client()
    try:
        handle = await client.start_workflow(
            CohereSearchWorkflow.run,
            args=[method, query, limit],
            id=f"sec-cohere-query-{uuid4().hex}",
            task_queue=QUEUE,
            execution_timeout=timedelta(minutes=4),
        )
        matches = await handle.result()
    except RPCError as error:
        raise ToolError("Temporal could not run Cohere retrieval") from error
    except Exception as error:
        raise ToolError(str(error)) from error
    return {"workflow_id": handle.id, "matches": matches}


@server.tool()
async def search_cohere_bm25(query: str, limit: int = 5) -> SearchResult:
    """Retrieve chunks by exact-term and lexical relevance using SQLite FTS5 BM25."""
    return await search("bm25", query, limit)


@server.tool()
async def search_cohere_vector(query: str, limit: int = 5) -> SearchResult:
    """Retrieve semantically similar chunks using a Cohere search_query embedding."""
    return await search("vector", query, limit)


@server.tool()
async def search_cohere_hybrid(query: str, limit: int = 5) -> SearchResult:
    """Retrieve chunks by reciprocal-rank fusion of Cohere vector and BM25 rankings."""
    return await search("hybrid", query, limit)


if __name__ == "__main__":
    server.run(transport="stdio")
