# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import asyncio
import json
import os
import shutil
import tempfile
from collections.abc import AsyncIterator, Mapping
from pathlib import Path
from typing import Any

import rag_config
import uvicorn
from backend import ingest_files  # type: ignore[attr-defined]
from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from rag_agent import run_rag_agent

from utils import SESSION_INIT_TIMEOUT, get_service_health, setup_logging  # type: ignore[attr-defined]

# This file exposes the FastAPI service for the React client.

# Initialize centralized logging
logger = setup_logging(__name__)
app = FastAPI(title=rag_config.TITLE)


def _event_data(event) -> tuple[str, dict]:
    """Normalize typed events while tolerating legacy string stream items."""
    if isinstance(event, dict) and event.get("type"):
        data = event.get("data") or {}
        return str(event["type"]), data
    return "trace", {"event": "status", "data": {"message": str(event), "legacy": True}}


async def _read_json_body(request: Request) -> dict:
    """Parse JSON when present; treat empty bodies as {}."""
    body = await request.body()
    if not body:
        return {}
    try:
        payload = json.loads(body)
    except json.JSONDecodeError as exc:
        raise ValueError("Request body must be valid JSON") from exc
    return payload if isinstance(payload, dict) else {}


def _ndjson_line(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False) + "\n"


# Health endpoint for K8s liveness/readiness probes
# Returns 200 as long as the FastAPI process is alive.
@app.get("/healthz")
async def healthz():
    return JSONResponse({"status": "ok"})


@app.post("/process")
async def api_process(request: Request):
    """Programmatic API access for non-UI requests."""
    try:
        data = await _read_json_body(request)
        question = data.get("question", "")
        top_k, max_searches, temperature = rag_config.validate_runtime_config(
            data.get("top_k", rag_config.TOP_K_DOCS),
            data.get("max_searches", rag_config.MAX_SEARCHES),
            data.get("temperature", rag_config.LLM_TEMPERATURE),
        )
        collection_names = data.get("collections")
        if collection_names is not None and not isinstance(collection_names, list):
            raise ValueError("collections must be a list")
        final_event = None

        async for event in run_rag_agent(
            question,
            top_k=top_k,
            max_searches=max_searches,
            temperature=temperature,
            collection_names=collection_names,
        ):
            event_type, data = _event_data(event)
            if event_type == "final":
                final_event = data

        if final_event is None:
            return JSONResponse(status_code=502, content={"error": "Agent did not emit a final event"})

        # "result" remains for existing API clients; structured fields are additive.
        return {
            "result": final_event["answer"],
            "answer": final_event["answer"],
            "citations": final_event.get("citations", []),
            "retrieval_stats": final_event.get("retrieval_stats", {}),
        }
    except Exception:
        logger.exception("Error processing request")
        return JSONResponse(status_code=500, content={"error": "Internal server error"})


@app.post("/process/stream")
async def api_process_stream(request: Request):
    """Stream agent trace + final events as NDJSON for the React UI."""
    try:
        data = await _read_json_body(request)
    except ValueError:
        logger.warning("Invalid JSON body in /process/stream", exc_info=True)
        return JSONResponse(status_code=400, content={"error": "Request body must be valid JSON"})

    question = data.get("question", "")
    top_k, max_searches, temperature = rag_config.validate_runtime_config(
        data.get("top_k", rag_config.TOP_K_DOCS),
        data.get("max_searches", rag_config.MAX_SEARCHES),
        data.get("temperature", rag_config.LLM_TEMPERATURE),
    )
    collection_names = data.get("collections")
    if collection_names is not None and not isinstance(collection_names, list):
        return JSONResponse(status_code=400, content={"error": "collections must be a list"})

    async def generate() -> AsyncIterator[str]:
        try:
            async for event in run_rag_agent(
                question,
                top_k=top_k,
                max_searches=max_searches,
                temperature=temperature,
                collection_names=collection_names,
            ):
                yield _ndjson_line(
                    event if isinstance(event, dict) else {"type": "trace", "data": {"message": str(event)}}
                )
        except Exception:
            logger.exception("Error streaming process request")
            yield _ndjson_line({"type": "error", "data": {"message": "Internal server error"}})

    return StreamingResponse(generate(), media_type="application/x-ndjson")


@app.post("/api/kb/upload")
async def api_upload(
    files: list[UploadFile] = File(...),
    collection: str = Form("default"),
    chunk_size: int | None = Form(None),
    chunk_overlap: int | None = Form(None),
):
    """Stream upload/index stages as NDJSON for the React client."""
    temporary_sources: list[tuple[str, str]] = []
    temporary_dir = tempfile.mkdtemp(prefix="agentic-rag-upload-")
    try:
        for index, file in enumerate(files):
            filename = os.path.basename(file.filename or f"upload-{index}")
            path = os.path.join(temporary_dir, f"__upload_{index}__{filename}")
            with open(path, "wb") as temporary:
                temporary.write(await file.read())
            temporary_sources.append((path, filename))
    except Exception:
        shutil.rmtree(temporary_dir, ignore_errors=True)
        logger.exception("Failed to receive uploaded files")
        return JSONResponse(status_code=500, content={"error": "Failed to receive uploaded files"})

    async def generate() -> AsyncIterator[str]:
        try:
            yield _ndjson_line(
                {
                    "type": "trace",
                    "data": {
                        "event": "status",
                        "data": {"stage": "uploading", "message": f"Received {len(temporary_sources)} file(s)."},
                    },
                }
            )
            if not get_service_health(rag_config.MCP_URL):
                yield _ndjson_line(
                    {
                        "type": "error",
                        "data": {"message": "MCP Server not reachable. Please wait and try again."},
                    }
                )
                return

            async with streamable_http_client(rag_config.MCP_URL) as (read_stream, write_stream):
                async with ClientSession(read_stream, write_stream) as session:
                    await asyncio.wait_for(session.initialize(), timeout=30.0)
                    existing_names: set[str] = set()
                    try:
                        raw_documents = await _call_mcp_tool("list_documents", {"collection_name": collection})
                        if not raw_documents.startswith("Error:"):
                            existing_names = {
                                str(item.get("name", "")).casefold()
                                for item in json.loads(raw_documents)
                                if isinstance(item, dict)
                            }
                    except Exception:
                        logger.warning("Could not list existing documents before upload; using local names")

                    ingest_paths: list[str] = []
                    used_names: set[str] = set(existing_names)
                    for source_path, original_name in temporary_sources:
                        candidate = original_name
                        stem, suffix = os.path.splitext(original_name)
                        counter = 1
                        while candidate.casefold() in used_names:
                            candidate = f"{stem}_{counter}{suffix}"
                            counter += 1
                        used_names.add(candidate.casefold())
                        renamed_path = os.path.join(temporary_dir, candidate)
                        os.replace(source_path, renamed_path)
                        ingest_paths.append(renamed_path)
                        if candidate != original_name:
                            yield _ndjson_line(
                                {
                                    "type": "trace",
                                    "data": {
                                        "event": "status",
                                        "data": {
                                            "stage": "uploading",
                                            "message": f"Renamed duplicate {original_name} to {candidate}",
                                        },
                                    },
                                }
                            )

                    async for event in ingest_files(
                        session,
                        ingest_paths,
                        collection_name=collection,
                        chunk_size=chunk_size,
                        chunk_overlap=chunk_overlap,
                    ):
                        yield _ndjson_line(
                            event if isinstance(event, dict) else {"type": "trace", "data": {"message": str(event)}}
                        )
            yield _ndjson_line({"type": "final", "data": {"message": "Upload completed."}})
        except Exception:
            logger.exception("Upload error")
            yield _ndjson_line({"type": "error", "data": {"message": "Upload failed. Please try again."}})
        finally:
            shutil.rmtree(temporary_dir, ignore_errors=True)

    return StreamingResponse(generate(), media_type="application/x-ndjson")


@app.post("/api/kb/clear")
async def api_clear(request: Request):
    """Clear all collections or one named collection."""
    try:
        payload = await _read_json_body(request)
    except ValueError:
        logger.exception("Invalid request payload for /api/kb/clear")
        return JSONResponse(status_code=400, content={"error": "Invalid request payload"})
    collection = payload.get("collection") if isinstance(payload, dict) else None
    return {"message": await clear_kb(collection)}


async def _call_mcp_tool(tool_name: str, arguments: dict[str, Any]) -> str:
    if not get_service_health(rag_config.MCP_URL):
        raise RuntimeError("MCP Server not reachable")
    async with streamable_http_client(rag_config.MCP_URL) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await asyncio.wait_for(session.initialize(), timeout=SESSION_INIT_TIMEOUT)
            result = await session.call_tool(tool_name, arguments)
            return result.content[0].text if result.content else ""


@app.get("/api/kb/collections")
async def api_collections():
    """Return available knowledge-base collections."""
    try:
        raw = await _call_mcp_tool("list_collections", {})
        names = [] if raw in ("", "No collections.") else [name.strip() for name in raw.split(",") if name.strip()]
        if not names:
            created = await _call_mcp_tool(
                "create_collection",
                {"name": "default", "chunk_size": rag_config.CHUNK_SIZE, "chunk_overlap": rag_config.CHUNK_OVERLAP},
            )
            raw = await _call_mcp_tool("list_collections", {})
            names = [] if raw in ("", "No collections.") else [name.strip() for name in raw.split(",") if name.strip()]
            if not names and not str(created).startswith("Error:"):
                names = ["default"]
            elif not names:
                logger.warning("Could not bootstrap default collection: %s", created)
        return {"collections": names}
    except Exception:
        logger.exception("Failed to list knowledge-base collections")
        return JSONResponse(status_code=503, content={"error": "Knowledge base temporarily unavailable"})


@app.get("/api/kb/collections/{name}/documents")
async def api_collection_documents(name: str):
    """Return unique source documents for a collection so the UI can restore state."""
    try:
        raw = await _call_mcp_tool("list_documents", {"collection_name": name})
        if raw.startswith("Error:"):
            return JSONResponse(status_code=400, content={"error": raw})
        return {"documents": json.loads(raw)}
    except Exception:
        safe_name = str(name).replace("\r", "").replace("\n", "")
        logger.exception("Failed to list documents for collection %s", safe_name)
        return JSONResponse(status_code=503, content={"error": "Knowledge base temporarily unavailable"})


@app.post("/api/kb/collections")
async def api_create_collection(request: Request):
    """Create a named collection with optional chunking settings."""
    try:
        payload = await _read_json_body(request)
        name = str(payload.get("name", "")).strip()
        result = await _call_mcp_tool(
            "create_collection",
            {
                "name": name,
                "chunk_size": payload.get("chunk_size"),
                "chunk_overlap": payload.get("chunk_overlap"),
            },
        )
        if str(result).startswith("Error:"):
            return JSONResponse(status_code=400, content={"error": result})
        return {"message": result, "name": name}
    except Exception:
        logger.exception("Failed to create knowledge-base collection")
        return JSONResponse(status_code=400, content={"error": "Unable to create collection"})


@app.delete("/api/kb/collections/{name}")
async def api_delete_collection(name: str):
    """Delete one knowledge-base collection and its indexed documents."""
    try:
        result = await _call_mcp_tool("delete_collection", {"name": name})
        if str(result).startswith("Error:"):
            return JSONResponse(status_code=400, content={"error": result})
        return {"message": result, "name": name}
    except Exception:
        safe_name = str(name).replace("\r", "").replace("\n", "")
        logger.exception("Failed to delete knowledge-base collection %s", safe_name)
        return JSONResponse(status_code=400, content={"error": "Unable to delete collection"})


async def clear_kb(collection_name: str | None = None):
    """Clear the Knowledge Base or one collection."""
    if not get_service_health(rag_config.MCP_URL):
        return "MCP Server not reachable. Please wait and try again."

    try:
        async with streamable_http_client(rag_config.MCP_URL) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await asyncio.wait_for(session.initialize(), timeout=30.0)
                await session.call_tool("clear_database", {"collection_name": collection_name})
        target = f"collection '{collection_name}'" if collection_name else "Knowledge Base"
        return f"{target} cleared."
    except Exception:
        logger.exception("Clear KB error")
        return "Failed to clear the knowledge base. Please try again."


static_dir = Path(os.environ.get("STATIC_DIR", "/app/static"))
if static_dir.is_dir():
    app.mount("/", StaticFiles(directory=static_dir, html=True), name="ui")


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=rag_config.API_PORT)
