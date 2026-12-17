# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""FastAPI application factory for the Smart City platform."""

import logging
import os
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from smart_city import __version__
from smart_city.api.gpu_identity import read_gpu_identity
from smart_city.api.routes.alerts import router as alerts_router
from smart_city.api.routes.analytics import router as analytics_router
from smart_city.api.routes.dashboard import router as dashboard_router
from smart_city.api.routes.reports import router as reports_router
from smart_city.api.routes.streams import router as streams_router
from smart_city.api.routes.ws import router as ws_router
from smart_city.api.startup import init_app_state, shutdown_app_state
from smart_city.observability.metrics import HTTP_REQUEST_DURATION

logger = logging.getLogger(__name__)

# The methods a request is labelled with in the duration metric. A client can put any
# token in the request line, and each new label value is a new series kept for the life
# of the process, so every other method shares one value.
_LABELLED_METHODS = frozenset({"GET", "HEAD", "POST", "PATCH", "OPTIONS"})


def _build_lifespan(config: Any):
    """Return an asynccontextmanager lifespan bound to config.

    Args:
        config: Loaded AppSettings.

    Returns:
        Async context manager for FastAPI lifespan.
    """

    @asynccontextmanager
    async def _lifespan(app: FastAPI):
        await init_app_state(app, config)
        logger.info("Smart City platform ready.")
        yield
        await shutdown_app_state(app)
        logger.info("Smart City platform stopped.")

    return _lifespan


def create_app(config: Any) -> FastAPI:
    """Build and configure the FastAPI application.

    Args:
        config: Loaded AppSettings instance.

    Returns:
        Configured FastAPI application.
    """
    app = FastAPI(
        title=f"{config.api.title} API",
        version=__version__,
        docs_url="/api/docs",
        redoc_url="/api/redoc",
        openapi_url="/api/openapi.json",
        lifespan=_build_lifespan(config),
    )

    @app.middleware("http")
    async def _record_http_duration(request: Request, call_next):
        start = time.time()
        status_code = "500"
        try:
            response = await call_next(request)
            status_code = str(response.status_code)
            return response
        finally:
            # Labelled by route template rather than raw path, so ids in the URL do not
            # create a new series per request.
            route = request.scope.get("route")
            HTTP_REQUEST_DURATION.labels(
                method=request.method if request.method in _LABELLED_METHODS else "OTHER",
                path=getattr(route, "path", "unmatched"),
                status_code=status_code,
            ).observe(time.time() - start)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=config.api.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-Requested-With"],
    )

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
        # Only the fields that are always JSON: an error also carries the rejected input,
        # which is raw bytes for a body sent with the wrong content type.
        detail = [
            {"type": error.get("type"), "loc": error.get("loc"), "msg": error.get("msg")} for error in exc.errors()
        ]
        return JSONResponse(status_code=422, content={"error": "Validation error", "detail": detail})

    @app.exception_handler(Exception)
    async def _unhandled(_request: Request, exc: Exception) -> JSONResponse:
        error_id = str(uuid.uuid4())
        logger.error("Unhandled exception %s: %s", error_id, exc, exc_info=True)
        return JSONResponse(
            status_code=500,
            content={
                "error": "Internal server error",
                "error_id": error_id,
            },
        )

    @app.get("/metrics", include_in_schema=False)
    async def _metrics() -> PlainTextResponse:
        try:
            return PlainTextResponse(
                generate_latest().decode("utf-8"),
                media_type=CONTENT_TYPE_LATEST,
            )
        except (OSError, ValueError, UnicodeDecodeError):
            logger.exception("Prometheus metrics generation failed")
            return PlainTextResponse("# metrics unavailable\n", status_code=503)

    _start_time = time.time()

    @app.get("/api/v1/health", tags=["system"])
    async def _health() -> dict:
        """Liveness only: checks no dependency."""
        return {
            "status": "ok",
            "title": config.api.title,
            "version": __version__,
            "uptime_s": round(time.time() - _start_time, 1),
        }

    @app.get("/api/v1/ready", tags=["system"])
    async def _ready(response: Response) -> dict:
        """Readiness: the database, vector store and report generator are initialised.

        The server takes requests only once startup has connected the database and the
        vector store and indexed the policy documents, so those two read true whenever
        this answers. The LLM is not checked; it can finish loading long after the API
        is up.
        """
        subsystems = {
            "database": getattr(app.state, "db_pool", None) is not None,
            "vector_store": getattr(app.state, "vector_store", None) is not None,
            "report_generator": getattr(app.state, "report_generator", None) is not None,
        }
        ready = all(subsystems.values())
        if not ready:
            response.status_code = 503
        return {
            "status": "ready" if ready else "not_ready",
            "subsystems": subsystems,
            "uptime_s": round(time.time() - _start_time, 1),
        }

    stats_file = os.environ.get("PIPELINE_STATS_FILE", "/pipeline_stats/pipeline_stats.json")

    @app.get("/api/v1/system/gpu", tags=["system"])
    async def _system_gpu() -> dict:
        return {**read_gpu_identity(stats_file), "platform": config.api.gpu_platform or None}

    prefix = "/api/v1"
    app.include_router(streams_router, prefix=prefix)
    app.include_router(alerts_router, prefix=prefix)
    app.include_router(analytics_router, prefix=prefix)
    app.include_router(dashboard_router, prefix=prefix)
    app.include_router(reports_router, prefix=prefix)
    # WebSocket routes carry their full paths internally
    app.include_router(ws_router)

    return app
