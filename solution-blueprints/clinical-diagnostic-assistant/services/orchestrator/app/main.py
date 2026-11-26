# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Clinical Diagnostic Assistant Orchestrator – FastAPI application.

Endpoints
---------
POST /Composition/$analyze-note   Run the intake gate, then the full 14-step pipeline, on a clinical note (FHIR Operation)
GET  /concepts/{cui}  UMLS/SNOMED concept metadata lookup
GET  /health         Liveness probe (fast – no downstream calls)
GET  /sys/health     System health – probes all downstream services
GET  /pipeline       Describe pipeline stages
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from contextlib import asynccontextmanager
from typing import Any, Dict, Optional

import httpx
from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from langfuse import get_client, propagate_attributes

from .config import settings
from .fhir.bundle_builder import build_analysis_bundle
from .fhir.errors import build_error_outcome, build_intake_gate_outcome
from .pipeline import PipelineOrchestrator
from .schemas import AnalyzeResponse, ConceptMetadata, ErrorResponse
from .utils.logging import configure_root, set_request_id

configure_root(settings.log_level)
logger = logging.getLogger(__name__)


def _sanitize_for_log(value: object) -> str:
    """Return a single-line representation safe for plain-text logs.

    Caller-supplied values (e.g. the X-Trace-Environment header) must not be
    logged raw -- a caller could otherwise forge extra log lines (CRLF log
    injection)."""
    return str(value).replace("\r", "").replace("\n", "")


# ── shared state ──────────────────────────────────────────────────────────────
_orchestrator: PipelineOrchestrator | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _orchestrator
    logger.info("Initialising pipeline orchestrator …")
    _orchestrator = PipelineOrchestrator()
    logger.info("Orchestrator ready.")
    yield
    if _orchestrator.neo4j is not None:
        await _orchestrator.neo4j.close()
    try:
        get_client().flush()
    except Exception as exc:
        logger.warning("[Tracing] Failed to flush Langfuse client on shutdown: %s", exc)
    _orchestrator = None
    logger.info("Orchestrator shut down.")


# ── app ───────────────────────────────────────────────────────────────────────
app = FastAPI(
    title="Clinical Diagnostic Assistant Orchestrator",
    description="Clinical NLP and differential-diagnosis pipeline",
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
)

# ── CORS ──────────────────────────────────────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list(),
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
    expose_headers=["X-Pipeline-Duration-Ms", "X-Request-Id"],
)


# ── middleware: request timing + correlation ID ───────────────────────────────
@app.middleware("http")
async def request_middleware(request: Request, call_next):
    rid = request.headers.get("X-Request-Id") or set_request_id()
    set_request_id(rid)
    t0 = time.perf_counter()
    response = await call_next(request)
    duration_ms = round((time.perf_counter() - t0) * 1000, 1)
    response.headers["X-Pipeline-Duration-Ms"] = str(duration_ms)
    response.headers["X-Request-Id"] = rid
    return response


# ── routes ────────────────────────────────────────────────────────────────────


async def _run_with_optional_environment(text: str, environment: Optional[str]) -> AnalyzeResponse:
    """Runs the orchestrator's pipeline, optionally tagging this request's Langfuse traces with
    a specific environment (e.g. "evaluation" for the eval harness's calls) instead of the
    process-level default. Setup/teardown of the environment override is guarded in ISOLATION
    from the real pipeline call -- a real pipeline exception must propagate normally exactly
    once, never be mistaken for a tracing failure and cause the pipeline to run a second time."""
    assert _orchestrator is not None, "caller must check orchestrator readiness before invoking"
    cm = None
    if environment:
        try:
            cm = propagate_attributes(environment=environment, as_baggage=True)
            cm.__enter__()
        except Exception as exc:
            logger.warning(
                "[Tracing] Failed to apply environment override '%s': %s", _sanitize_for_log(environment), exc
            )
            cm = None
    try:
        return await _orchestrator.run(text)
    finally:
        if cm is not None:
            try:
                cm.__exit__(None, None, None)
            except Exception as exc:
                logger.warning("[Tracing] Failed to exit environment override scope: %s", exc)


def _extract_parameter(params: Dict[str, Any], name: str) -> Optional[Any]:
    for p in params.get("parameter", []):
        if p.get("name") == name:
            # An explicitly-supplied empty valueString is "present but empty", not
            # "absent" -- it must not fall through to the valueReference branch.
            if "valueString" in p:
                return p["valueString"]
            return p.get("valueReference", {}).get("reference")
    return None


def _fhir_json(resource, status_code: int) -> JSONResponse:
    """Every response from a FHIR endpoint carries `application/fhir+json`, not the
    default `application/json` -- required for conformance. Serialization goes
    through the resource's own model_dump_json (not model_dump) so FHIR-typed values
    such as Bundle.timestamp reach the wire in their FHIR representation; a bare
    model_dump leaves real datetime objects that JSONResponse cannot encode."""
    return JSONResponse(
        content=json.loads(resource.model_dump_json()),
        status_code=status_code,
        media_type="application/fhir+json",
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    """FastAPI's own body-validation failure (e.g. a JSON array where an object is
    required) fires before analyze_note runs -- without this handler such requests
    would answer with FastAPI's `{"detail": [...]}` shape instead of an
    OperationOutcome, making OperationOutcome non-universal."""
    return _fhir_json(build_error_outcome("error", "invalid", "Malformed request body."), 422)


@app.post(
    "/Composition/$analyze-note",
    summary="Run clinical NLP pipeline on a SOAP note (FHIR Operation)",
    responses={
        422: {"description": "Validation error (OperationOutcome)"},
        500: {"description": "Pipeline error (OperationOutcome)"},
        503: {"description": "Service unavailable (OperationOutcome)"},
    },
)
async def analyze_note(
    parameters: Dict[str, Any],
    trace_env: Optional[str] = Header(None, alias="X-Trace-Environment"),
):
    if parameters.get("resourceType") != "Parameters":
        return _fhir_json(
            build_error_outcome("error", "invalid", "Request body must be a FHIR Parameters resource."), 422
        )

    note = _extract_parameter(parameters, "note")
    if not note or not (1 <= len(note) <= 50_000):
        return _fhir_json(
            build_error_outcome("error", "invalid", "The 'note' parameter is required and must be 1-50000 characters."),
            422,
        )
    patient_reference = _extract_parameter(parameters, "patient")

    if _orchestrator is None:
        return _fhir_json(build_error_outcome("error", "transient", "Orchestrator not initialised."), 503)

    try:
        response = await _run_with_optional_environment(note, trace_env)
    except Exception as exc:
        logger.exception("Pipeline error")
        return _fhir_json(build_error_outcome("error", "exception", str(exc)), 500)

    if response.intake_gate is not None:
        return _fhir_json(build_intake_gate_outcome(response.intake_gate), 200)

    # Bundle construction validates every resource against the FHIR models, so it can fail
    # on content the pipeline produced (e.g. an unexpected value from the LLM). Guarded like
    # the pipeline itself, so even that failure is a FHIR OperationOutcome -- never a bare,
    # non-FHIR 500 from FastAPI's default handler.
    try:
        return _fhir_json(build_analysis_bundle(response, patient_reference), 200)
    except Exception as exc:
        logger.exception("FHIR bundle construction error")
        return _fhir_json(build_error_outcome("error", "exception", f"Failed to build the FHIR result: {exc}"), 500)


@app.get(
    "/concepts/{cui}",
    response_model=ConceptMetadata,
    summary="Fetch stored metadata for a single curated-graph concept",
    responses={
        404: {"model": ErrorResponse, "description": "Concept not found"},
        500: {"model": ErrorResponse, "description": "Concept lookup error"},
        503: {"model": ErrorResponse, "description": "Service unavailable"},
    },
)
async def get_concept(cui: str):
    if _orchestrator is None or _orchestrator.neo4j is None:
        return JSONResponse(
            status_code=503,
            content=ErrorResponse(error="Knowledge graph is disabled or unavailable.", stage="concepts").model_dump(),
        )
    try:
        concept = await _orchestrator.neo4j.get_concept(cui)
    except Exception as exc:
        logger.exception("Concept lookup error")
        return JSONResponse(
            status_code=500,
            content=ErrorResponse(error=str(exc), stage="concepts").model_dump(),
        )
    if concept is None:
        return JSONResponse(
            status_code=404,
            content=ErrorResponse(
                error=f"Concept {cui} not found in the curated graph.", stage="concepts"
            ).model_dump(),
        )
    return ConceptMetadata(
        cui=concept.cui,
        preferred_name=concept.preferred_name,
        synonyms=concept.synonyms,
    )


@app.get("/health", summary="Liveness probe (fast)")
async def health() -> Dict[str, Any]:
    return {
        "status": "ok",
        "orchestrator_ready": _orchestrator is not None,
    }


@app.get("/sys/health", summary="Full system health — probes all downstream services")
async def sys_health() -> Dict[str, Any]:
    """
    Concurrently probes NER, embedding, LLM, and Neo4j.
    Returns individual service status and latency, plus the display title.
    Used by the UI header to show live service dots and the title.
    """
    probe_timeout = 5.0  # seconds per service

    async def probe(name: str, url: str) -> Dict[str, Any]:
        t0 = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=probe_timeout) as client:
                resp = await client.get(url)
            latency_ms = round((time.perf_counter() - t0) * 1000, 1)
            ok = resp.status_code < 400
            return {"status": "ok" if ok else "degraded", "latency_ms": latency_ms, "http_status": resp.status_code}
        except Exception as exc:
            latency_ms = round((time.perf_counter() - t0) * 1000, 1)
            return {"status": "down", "latency_ms": latency_ms, "error": str(exc)[:120]}

    async def probe_neo4j() -> Dict[str, Any]:
        if _orchestrator is None or _orchestrator.neo4j is None:
            return {"status": "disabled", "latency_ms": 0}
        t0 = time.perf_counter()
        try:
            await _orchestrator.neo4j.verify_connectivity()
            latency_ms = round((time.perf_counter() - t0) * 1000, 1)
            return {"status": "ok", "latency_ms": latency_ms}
        except Exception as exc:
            latency_ms = round((time.perf_counter() - t0) * 1000, 1)
            return {"status": "down", "latency_ms": latency_ms, "error": str(exc)[:120]}

    results = await asyncio.gather(
        probe("ner", f"{settings.ner_base_url}/health"),
        probe("embedding", f"{settings.embedding_base_url}/health"),
        probe("llm", f"{settings.llm_base_url}/health"),
        probe_neo4j(),
        return_exceptions=False,
    )

    ner_r, emb_r, llm_r, neo4j_r = results
    # "disabled" (graph feature off by config) isn't a failure -- only count real
    # down/degraded results against overall system status.
    all_up = all(r["status"] in ("ok", "disabled") for r in results)

    return {
        "status": "ok" if all_up else "degraded",
        "title": settings.app_title,
        "services": {
            "orchestrator": {"status": "ok", "latency_ms": 0},
            "ner": ner_r,
            "embedding": emb_r,
            "llm": llm_r,
            "neo4j": neo4j_r,
        },
    }


@app.get("/pipeline", summary="Describe pipeline stages")
async def pipeline_info() -> Dict[str, Any]:
    # Reflects what will actually run for THIS deployment, not a hypothetical maximal
    # pipeline -- the frontend's StageProgress animates every stage in this list as if it
    # really executes (there's no live per-stage channel from the backend), so a step that's
    # really a no-op here (standard profile: GRAPH_ENABLED=false) must not appear, or it renders as a real,
    # completed step the user never actually got.
    stages = [
        {"step": 0, "name": "intake_gate", "type": "llm", "service": "medgemma"},
        {"step": 1, "name": "preprocess", "type": "deterministic", "service": "local"},
        {"step": 2, "name": "ner", "type": "deterministic", "service": "ner-service"},
        {"step": 3, "name": "aggregate", "type": "deterministic", "service": "local"},
        {"step": 4, "name": "embed", "type": "deterministic", "service": "embedding-service"},
        {"step": 5, "name": "categorize", "type": "llm", "service": "medgemma"},
        {"step": 6, "name": "graph_context", "type": "deterministic", "service": "neo4j (optional)"},
        {"step": 7, "name": "candidates", "type": "llm", "service": "medgemma"},
        {"step": 8, "name": "reasoning", "type": "llm", "service": "medgemma"},
        {"step": 9, "name": "ranking", "type": "deterministic", "service": "local"},
        {"step": 10, "name": "consistency", "type": "llm", "service": "medgemma"},
        {"step": 11, "name": "diagnosis_filter", "type": "deterministic", "service": "local"},
        {"step": 12, "name": "diagnosis_coding", "type": "deterministic", "service": "medcat-service"},
        {"step": 13, "name": "diagnosis_subgraph", "type": "deterministic", "service": "neo4j (optional)"},
        {"step": 14, "name": "diagnosis_grounding", "type": "deterministic", "service": "local"},
    ]
    if not settings.graph_enabled:
        stages = [s for s in stages if s["name"] not in ("graph_context", "diagnosis_subgraph")]
    if not settings.medcat_enabled:
        stages = [s for s in stages if s["name"] != "diagnosis_coding"]
    return {"stages": stages}


# ── global exception handler ──────────────────────────────────────────────────
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.error("Unhandled exception: %s", exc, exc_info=True)
    return JSONResponse(
        status_code=500,
        content=ErrorResponse(error="Internal server error", detail=str(exc)).model_dump(),
    )


# ── dev entry-point ───────────────────────────────────────────────────────────
if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host="0.0.0.0", port=settings.app_port, reload=False)
