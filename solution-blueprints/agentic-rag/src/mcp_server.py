# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import json
from typing import Any, List, Optional

import uvicorn
from backend import KnowledgeBase
from mcp.server.mcpserver import MCPServer

from utils import setup_logging  # type: ignore[attr-defined]

# This file defines the MCP (Model Context Protocol) server.
# It exposes tools (build, retrieve, clear, stats) that the agent calls over
# MCP Streamable HTTP.
# The agent discovers these tools via the MCP handshake and uses them at runtime.

logger = setup_logging("mcp_server")

# The name "AgenticRAG-Backend" is sent to the agent during tool discovery.
mcp = MCPServer("AgenticRAG-Backend")
kb = KnowledgeBase()  # Singleton DB wrapper, shared across all tool calls.


@mcp.tool(description="Indexes text chunks into the vector database. Use this when new files are uploaded.")
def build_knowledge_base(
    texts: List[Any],
    source_name: str = "default",
    collection_name: str = "default",
    chunk_size: Optional[int] = None,
    chunk_overlap: Optional[int] = None,
) -> str:
    """
    Indexes text chunks into the vector database.
    Use this when new files are uploaded or information needs to be stored.
    """
    logger.info(f"MCP Tool Call: [build_knowledge_base] Source: {source_name}")
    try:
        result = kb.build_from_texts(texts, source_name, collection_name, chunk_size, chunk_overlap)
        return result
    except Exception:
        logger.exception("Failed to build knowledge base")
        return "Error: Could not build the knowledge base."


@mcp.tool(
    description="Performs semantic search and returns JSON retrieval records with text, citation IDs, provenance metadata, and scores."
)
def retrieve_documents(query: str, top_k: int = 0, collection_names: Optional[List[str]] = None) -> str:
    """
    Performs a semantic search and returns structured, citeable document records.
    Use this to gather facts before answering a user's question.
    """
    logger.info(f"MCP Tool Call: [retrieve_documents] Query: {query[:50]}...")
    try:
        context = kb.retrieve(query, top_k, collection_names)
        return context
    except Exception as e:
        logger.error(f"Retrieval tool error: {e}")
        return "Error: Could not access the vector database."


@mcp.tool(description="Wipes all indexed documents. Use this only when a fresh start is requested.")
def clear_database(collection_name: Optional[str] = None) -> str:
    """
    Wipes all indexed documents. Use this only when a fresh start is requested.
    """
    logger.warning("MCP Tool Call: [clear_database] Wiping collection.")
    try:
        kb.clear(collection_name)
        return "Database successfully cleared."
    except Exception:
        logger.exception("Failed to clear database")
        return "Error: Could not clear the database."


@mcp.tool(description="Returns the current number of chunks in the vector database.")
def get_database_stats() -> str:
    """Returns the total count of documents in the vector store."""
    try:
        count = kb.count()  # type: ignore[attr-defined]
        return f"ChromaDB Status: {count} chunks indexed."
    except Exception:
        return "ChromaDB Status: Empty / Not Initialized"


@mcp.tool(description="Creates a named collection with optional per-collection chunk settings.")
def create_collection(name: str, chunk_size: Optional[int] = None, chunk_overlap: Optional[int] = None) -> str:
    try:
        return f"Collection created: {kb.create_collection(name, chunk_size, chunk_overlap, exist_ok=False)}"
    except ValueError as exc:
        return f"Error: {exc}"
    except Exception:
        logger.exception("Failed to create collection")
        return "Error: Could not create the collection."


@mcp.tool(description="Lists available vector-store collections.")
def list_collections() -> str:
    try:
        return ", ".join(kb.list_collections()) or "No collections."
    except Exception:
        logger.exception("Failed to list collections")
        return "Error: Could not list collections."


@mcp.tool(description="Lists unique source documents in a collection.")
def list_documents(collection_name: str) -> str:
    try:
        documents = kb.list_documents(collection_name)
        return json.dumps(documents, ensure_ascii=False)
    except Exception:
        logger.exception("Failed to list documents")
        return "Error: Could not list documents."


@mcp.tool(description="Deletes a named collection.")
def delete_collection(name: str) -> str:
    try:
        kb.clear(name)
        return f"Collection deleted: {name}"
    except Exception:
        logger.exception("Failed to delete collection")
        return "Error: Could not delete the collection."


class MCPNetworkMiddleware:
    """
    Ensures that the MCP handshake is not rejected by MCPServer due to
    mismatched Host/Origin headers caused by Kubernetes Service routing.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            # K8s internal DNS names (e.g. "knowledge-mcp.default.svc.cluster.local")
            # cause MCPServer's host/origin check to reject the connection.
            # We replace Host/Origin with localhost to bypass this check.
            headers = [(k, v) for k, v in scope.get("headers", []) if k.lower() not in (b"host", b"origin")]
            headers.append((b"host", b"localhost:8000"))
            headers.append((b"origin", b"http://localhost:8000"))
            scope["headers"] = headers
        await self.app(scope, receive, send)


if __name__ == "__main__":
    # Create the Starlette app using MCP 2.x Streamable HTTP.
    app = mcp.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        host="0.0.0.0",
    )

    logger.info("Starting Agentic RAG MCP Server on port 8000")

    # Keep connections alive longer than the Agent's 60s request timeout so
    # long-running tool calls are not interrupted by the HTTP server.
    uvicorn.run(
        MCPNetworkMiddleware(app), host="0.0.0.0", port=8000, log_level="info", timeout_keep_alive=65, access_log=True
    )
