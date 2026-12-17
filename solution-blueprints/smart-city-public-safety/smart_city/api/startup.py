# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Application startup: initialise all subsystems and attach to app.state."""

import asyncio
import json
import logging
import os
import time
from datetime import datetime, timezone
from typing import Any, Optional

import asyncpg
import httpx
from fastapi import FastAPI
from pymilvus.exceptions import MilvusException
from smart_city.analytics.alerts.threshold_engine import ThresholdAlertEngine
from smart_city.analytics.crowd.density_analyzer import CrowdDensityResult, SeverityHysteresis
from smart_city.analytics.crowd.pattern_analyzer import HistoricalPatternAnalyzer
from smart_city.api.liveness import awaiting_pipeline_status, is_live
from smart_city.api.websocket import WebSocketHub
from smart_city.core.stream_allocation import configured_stream_count, load_active_streams, stream_entry
from smart_city.llm.doc_ingestor import ingest_documents
from smart_city.llm.embedder import Embedder
from smart_city.llm.report_generator import ReportGenerator
from smart_city.llm.vector_store import VectorStoreClient
from smart_city.observability.metrics import (
    ACTIVE_STREAMS,
    ALERTS_FIRED,
    CROWD_DENSITY_GAUGE,
    STREAM_FPS,
    TOTAL_CROWD_COUNT,
)
from smart_city.simulator.data_gen import LOCAL_TZ_NAME, _density_score, peak_capacity_for
from smart_city.simulator.runner import run_seed
from smart_city.storage.event_persistence import EventPersistence
from smart_city.storage.schemas import apply_schema, drop_expired_chunks

logger = logging.getLogger(__name__)

# TimescaleDB, Milvus and the embedding service may start after the API, so startup waits
# this long for each. It then gives up on TimescaleDB and Milvus, and uses the local
# embedding model in place of the service.
_DEPENDENCY_TIMEOUT_S = 120
_DEPENDENCY_RETRY_S = 5
_NOT_READY = "%s not ready (%s); retrying in %d s (%.0f of %d s waited)"

# Seconds between the counts stored for one stream. The push loop reads a count every 2 s,
# and storing each one would add about two million rows a day for 50 streams.
_COUNT_PERSIST_INTERVAL_S = 10.0

# Seconds between warnings about a stats file that cannot be read.
_STATS_WARNING_INTERVAL_S = 60.0


def _log_task_exit(task: asyncio.Task) -> None:
    if not task.cancelled() and task.exception() is not None:
        logger.error("Background task %s stopped", task.get_name(), exc_info=task.exception())


def _start_background(app: FastAPI, coro) -> None:
    """Run a coroutine as a task that shutdown cancels and whose failure is logged."""
    task = asyncio.create_task(coro)
    task.add_done_callback(_log_task_exit)
    app.state.background_tasks.append(task)


def _read_pipeline_stats(stats_file: str) -> dict[int, dict]:
    """Read the pipeline stats file as {0-based stream index: latest stats entry}.

    Returns an empty dict while the file does not exist, which is the case until the
    pipeline starts.

    Raises:
        OSError, ValueError: If the file exists and cannot be read or parsed.
    """
    try:
        with open(stats_file) as f:
            raw = json.load(f)
    except FileNotFoundError:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"expected a JSON object, found {type(raw).__name__}")
    return {int(k): v for k, v in raw.items()}


def _cache_entry(sid: int, cfg: dict, stats: dict, hysteresis: SeverityHysteresis) -> dict:
    """Build a stream's density_cache entry from its metadata and its pipeline stats.

    Args:
        sid: 1-based stream ID.
        cfg: The stream's streams_metadata.yaml entry.
        stats: The stream's entry in the pipeline stats file, or a placeholder holding
            only ``status`` and ``updated_at`` for a stream the pipeline has not reported.
        hysteresis: Grades the zone, holding its severity between calls.
    """
    location_name = cfg.get("location_name", f"Camera {sid}")
    city = cfg.get("city", "Unknown")
    threshold = int(cfg.get("threshold_critical", 15))
    # The zone_id is bound to the metadata entry (core.stream_allocation), so live rows and
    # seeded history share it.
    zone_id = cfg.get("zone_id") or f"cam{sid}_main"
    # count is what the pipeline displays: on density streams with density output, the
    # larger of the EMA-smoothed DM-Count estimate and the people detected, otherwise the
    # people detected.
    person_count = int(stats.get("count", 0))
    severity = hysteresis.grade((sid, zone_id), person_count, threshold, time.monotonic())
    return {
        "location_name": location_name,
        "lat": float(cfg.get("lat", 30.2672)),
        "lon": float(cfg.get("lon", -97.7431)),
        "city": city,
        "zone_id": zone_id,
        "zone_name": location_name,
        "zone_type": cfg.get("zone_type", "crowd_density"),
        "person_count": person_count,
        "density_score": _density_score(person_count, peak_capacity_for(threshold)),
        "severity": severity,
        "threshold": threshold,
        "paired_published": bool(stats.get("paired_published", False)),
        "violation_type": "crowd_density" if severity == "CRITICAL" else None,
        # The reported status and write time are kept as they are; liveness.stream_status
        # works the stream's status out from them on every read.
        "status": str(stats.get("status", "")) or None,
        "fps": float(stats.get("fps", 0.0)),
        "latency_ms": float(stats.get("latency_ms", 0.0)),
        "gpu_id": int(stats.get("gpu_id", 0) or 0),
        "updated_at": stats.get("updated_at"),
    }


async def _realtime_push_loop(app: FastAPI, stream_meta_cfg: dict[int, dict]) -> None:
    """Every 2 s, read the pipeline's stats file into density_cache and pass the counts of
    each LIVE stream to the WebSocket hub, the alert engine, the batch writer and the
    Prometheus gauges.

    Every configured stream gets a cache entry. One the pipeline has no stats for is
    STARTING or OFFLINE (see liveness.awaiting_pipeline_status) with a count of zero;
    nothing is made up for it.

    Args:
        app: The application, whose state holds the cache, hub, alert engine and writer.
        stream_meta_cfg: Active streams_metadata.yaml entries keyed by stream id.
    """
    stats_file = os.environ.get("PIPELINE_STATS_FILE", "/pipeline_stats/pipeline_stats.json")
    stream_count = max(configured_stream_count(), len(stream_meta_cfg))
    ws_hub = app.state.ws_hub
    alert_engine = app.state.alert_engine
    event_persistence = app.state.event_persistence

    # One tracker for the life of the loop, so a zone's grade persists across ticks.
    severity_hysteresis = SeverityHysteresis()
    # Monotonic time since which the pipeline has written no stats; None while it writes them.
    silent_since: Optional[float] = time.monotonic()
    # Per stream, when its count was last stored and the pipeline stamp it carried.
    stored: dict[int, tuple[float, Any]] = {}
    read_warned_at = float("-inf")

    while True:
        try:
            now = datetime.now(tz=timezone.utc)

            try:
                # In a thread: the file is on a volume shared with another pod, and a slow
                # mount must not stall the requests this event loop serves.
                pipeline_stats = await asyncio.to_thread(_read_pipeline_stats, stats_file)
            except (OSError, ValueError, TypeError, AttributeError) as exc:
                pipeline_stats = {}
                if time.monotonic() - read_warned_at >= _STATS_WARNING_INTERVAL_S:
                    read_warned_at = time.monotonic()
                    logger.warning("Cannot read the pipeline stats file %s: %s", stats_file, exc)
            if pipeline_stats:
                silent_since = None
            elif silent_since is None:
                silent_since = time.monotonic()
            unreported = {
                "status": awaiting_pipeline_status(None if silent_since is None else time.monotonic() - silent_since),
                "updated_at": now.timestamp(),
            }

            live_count = 0
            live_persons = 0
            # The pipeline numbers streams from 0 and the metadata from 1 (cam1..camN).
            for sid in sorted(set(range(1, stream_count + 1)) | {index + 1 for index in pipeline_stats}):
                cfg = stream_entry(sid, stream_meta_cfg)
                entry = _cache_entry(sid, cfg, pipeline_stats.get(sid - 1) or unreported, severity_hysteresis)
                app.state.density_cache[sid] = entry

                # Only a LIVE stream is persisted, alerted on, broadcast and counted. One
                # that is starting, stale or offline stays in the cache, where the routes
                # report its status.
                if not is_live(entry, now=now.timestamp()):
                    STREAM_FPS.labels(stream_id=str(sid)).set(0)
                    continue

                live_count += 1
                live_persons += entry["person_count"]
                result = CrowdDensityResult(
                    stream_id=sid,
                    zone_id=entry["zone_id"],
                    zone_name=entry["zone_name"],
                    zone_type=entry["zone_type"],
                    person_count=entry["person_count"],
                    density_score=entry["density_score"],
                    severity=entry["severity"],
                    timestamp=now.timestamp(),
                )
                # A count is stored once the interval has passed and the pipeline has
                # stamped the stream again, so a stream that stops is not stored twice.
                stored_at, stored_stamp = stored.get(sid, (float("-inf"), None))
                if time.monotonic() - stored_at >= _COUNT_PERSIST_INTERVAL_S and entry["updated_at"] != stored_stamp:
                    stored[sid] = (time.monotonic(), entry["updated_at"])
                    event_persistence.submit_count(
                        result,
                        city=entry["city"] or "Unknown",
                        lat=entry["lat"],
                        lon=entry["lon"],
                        fps=entry["fps"],
                    )

                CROWD_DENSITY_GAUGE.labels(stream_id=str(sid), zone_id=entry["zone_id"]).set(entry["person_count"])
                STREAM_FPS.labels(stream_id=str(sid)).set(entry["fps"])

                await ws_hub.broadcast_count_update(
                    stream_id=sid,
                    zone_id=entry["zone_id"],
                    zone_name=entry["zone_name"],
                    location_name=entry["location_name"],
                    lat=entry["lat"],
                    lon=entry["lon"],
                    count=entry["person_count"],
                    severity=entry["severity"],
                )

                if entry["severity"] == "CRITICAL":
                    alert_engine.evaluate(
                        result,
                        {
                            "location_name": entry["location_name"],
                            "lat": entry["lat"],
                            "lon": entry["lon"],
                            "threshold": entry["threshold"],
                        },
                    )

            TOTAL_CROWD_COUNT.set(live_persons)
            ACTIVE_STREAMS.set(live_count)

        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            RuntimeError,
        ) as exc:
            logger.error("Real-time push loop error: %s", exc, exc_info=True)

        await asyncio.sleep(2)


async def _create_db_pool(dsn: str) -> asyncpg.Pool:
    """Create the asyncpg pool, retrying while TimescaleDB is still starting.

    Raises:
        RuntimeError: If no connection succeeds within _DEPENDENCY_TIMEOUT_S.
    """
    started = time.monotonic()
    while True:
        try:
            pool = await asyncpg.create_pool(
                dsn=dsn,
                min_size=2,
                max_size=10,
                command_timeout=30,
                # Rows are stored as TIMESTAMPTZ, so this changes nothing about what is
                # written. It decides the clock EXTRACT and date_trunc read, which is what
                # turns "peak hour" and "peak day" into the zone's local time instead of UTC.
                server_settings={"timezone": LOCAL_TZ_NAME},
            )
            logger.info("TimescaleDB pool established.")
            return pool
        except (asyncpg.PostgresError, OSError) as exc:
            waited = time.monotonic() - started
            if waited >= _DEPENDENCY_TIMEOUT_S:
                raise RuntimeError(f"TimescaleDB unreachable after {waited:.0f}s: {exc}") from exc
            logger.warning(_NOT_READY, "TimescaleDB", exc, _DEPENDENCY_RETRY_S, waited, _DEPENDENCY_TIMEOUT_S)
            await asyncio.sleep(_DEPENDENCY_RETRY_S)


async def _connect_milvus(host: str, port: int) -> VectorStoreClient:
    """Connect to Milvus, retrying while it is still starting.

    Raises:
        RuntimeError: If Milvus is unreachable after _DEPENDENCY_TIMEOUT_S.
    """
    started = time.monotonic()
    while True:
        try:
            vector_store = VectorStoreClient(host=host, port=port)
            vector_store.connect()
            logger.info("Milvus connected after %.0fs.", time.monotonic() - started)
            return vector_store
        except (MilvusException, ImportError, OSError, RuntimeError) as exc:
            waited = time.monotonic() - started
            if waited >= _DEPENDENCY_TIMEOUT_S:
                raise RuntimeError(f"Milvus unreachable after {waited:.0f}s: {exc}") from exc
            logger.warning(_NOT_READY, "Milvus", exc, _DEPENDENCY_RETRY_S, waited, _DEPENDENCY_TIMEOUT_S)
            await asyncio.sleep(_DEPENDENCY_RETRY_S)


async def _wait_for_embedder(base_url: Optional[str]) -> Optional[str]:
    """Return base_url once the embedding service answers /health, else None.

    None selects the local sentence-transformers model.
    """
    if not base_url:
        return None
    started = time.monotonic()
    while (waited := time.monotonic() - started) < _DEPENDENCY_TIMEOUT_S:
        try:
            response = await asyncio.to_thread(
                httpx.get,
                f"{base_url.rstrip('/')}/health",
                timeout=5.0,
            )
            response.raise_for_status()
            logger.info("Embedder service ready after %.0fs.", waited)
            return base_url
        except (httpx.HTTPError, OSError) as exc:
            logger.warning(_NOT_READY, "Embedder service", exc, _DEPENDENCY_RETRY_S, waited, _DEPENDENCY_TIMEOUT_S)
            await asyncio.sleep(_DEPENDENCY_RETRY_S)
    logger.warning(
        "Embedder service not reachable after %ds; using the local embedding model.",
        _DEPENDENCY_TIMEOUT_S,
    )
    return None


async def init_app_state(app: FastAPI, config: Any) -> None:
    """Initialise all platform subsystems and attach to ``app.state``.

    Called once during the FastAPI lifespan startup hook. Raises when
    streams_metadata.yaml cannot be read, or when TimescaleDB or Milvus is still
    unreachable after the startup wait, so the process exits and is restarted
    instead of serving without them.

    Args:
        app: The application whose state receives the subsystems.
        config: Loaded ``AppSettings`` pydantic model.
    """
    app.state.background_tasks = []

    stream_meta_cfg = {int(s["id"]): s for s in load_active_streams()}

    db_pool = await _create_db_pool(config.storage.database_url)
    app.state.db_pool = db_pool
    async with db_pool.acquire() as conn:
        failed_statements = await apply_schema(conn)
    if failed_statements:
        logger.warning("Schema initialisation finished with %d failed statement(s).", failed_statements)
    else:
        logger.info("Schema initialisation complete.")

    async def _auto_seed_task() -> None:
        """Seed simulated history; run_seed skips a database that already has a seed."""
        try:
            await run_seed(db_pool)
        except (
            asyncpg.PostgresError,
            ImportError,
            ValueError,
            RuntimeError,
            OSError,
        ) as exc:
            logger.warning(
                "Auto-seed failed (non-fatal): %s",
                exc,
                exc_info=True,
            )

    _start_background(app, _auto_seed_task())
    logger.info("Auto-seed background task scheduled.")

    ws_hub = WebSocketHub()
    app.state.ws_hub = ws_hub

    # Document ingestion blocks startup: the API takes no traffic until every document
    # is embedded and stored.
    vector_store = await _connect_milvus(config.rag.milvus_host, config.rag.milvus_port)
    embed_base_url = await _wait_for_embedder(config.rag.embed_base_url or None)
    embedder = Embedder(model_name=config.rag.embedding_model, base_url=embed_base_url)

    # Drop and recreate the collection on every start so restarts never leave duplicate chunks.
    vector_store.drop_and_recreate()

    logger.info("RAG document ingestion starting (blocking startup).")
    n_chunks = await ingest_documents(
        docs_ingest_path=config.rag.docs_ingest_path,
        docs_glob=config.rag.docs_glob,
        embedder=embedder,
        vector_store=vector_store,
        chunk_size=config.rag.chunk_size,
        chunk_overlap=config.rag.chunk_overlap,
    )
    logger.info("RAG document ingestion complete: %d chunks indexed.", n_chunks)

    # /api/v1/ready reports on this.
    app.state.vector_store = vector_store

    # The LLM is first contacted when a report is requested.
    try:
        app.state.report_generator = ReportGenerator(
            vllm_base_url=config.llm.base_url,
            # Empty is valid: ReportGenerator then resolves the served model id itself.
            model_name=config.llm.model,
            embedder=embedder,
            vector_store=vector_store,
            db_pool=db_pool,
            api_key=config.llm.api_key,
        )
        logger.info("LLM / RAG subsystem initialised.")
    except (
        ImportError,
        ValueError,
        AttributeError,
        RuntimeError,
        OSError,
    ) as exc:
        # The API then reports itself not ready, and report requests get a 503.
        logger.error("ReportGenerator init failed: %s", exc, exc_info=True)
        app.state.report_generator = None

    event_persistence = EventPersistence(db_pool)
    _start_background(app, event_persistence.run())
    app.state.event_persistence = event_persistence
    logger.info("EventPersistence batch writer started.")

    alert_engine = ThresholdAlertEngine(cooldown_seconds=60.0)

    async def _on_alert(alert) -> None:
        ALERTS_FIRED.labels(
            stream_id=str(alert.stream_id),
            zone_id=alert.zone_id,
            severity=alert.severity,
            violation_type=alert.violation_type,
        ).inc()
        # Queued for the database first, so a slow dashboard connection cannot delay it.
        event_persistence.submit_alert(alert)
        await ws_hub.broadcast_alert(alert)

    alert_engine.register_callback(_on_alert)
    app.state.alert_engine = alert_engine
    logger.info("ThresholdAlertEngine initialised.")

    pattern_analyzer = HistoricalPatternAnalyzer(db_pool)

    async def _pattern_analysis_loop() -> None:
        """Detect recurring patterns in the stored history: first 60 s after startup,
        then every 6 hours."""
        await asyncio.sleep(60)
        while True:
            try:
                patterns = await pattern_analyzer.analyze_weekly_patterns(lookback_days=90)
                await pattern_analyzer.upsert_patterns(patterns)
                logger.info(
                    "Pattern analysis complete: %d patterns detected.",
                    len(patterns),
                )
            except (
                asyncpg.PostgresError,
                OSError,
                ValueError,
                RuntimeError,
            ) as exc:
                logger.error("Pattern analysis error: %s", exc, exc_info=True)
            await asyncio.sleep(6 * 3600)

    _start_background(app, _pattern_analysis_loop())
    logger.info("Pattern analysis background task started.")

    async def _retention_loop() -> None:
        """Drop expired chunks at startup, then once a day."""
        while True:
            try:
                async with db_pool.acquire() as conn:
                    dropped = await drop_expired_chunks(conn)
                logger.info("Retention: %d expired chunk(s) dropped.", dropped)
            except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError) as exc:
                logger.error("Retention error: %s", exc, exc_info=True)
            await asyncio.sleep(24 * 3600)

    _start_background(app, _retention_loop())
    logger.info("Retention background task started.")

    app.state.density_cache = {}  # stream_id -> density data
    app.state.report_jobs = {}  # report_id -> job state

    _start_background(app, _realtime_push_loop(app, stream_meta_cfg))
    logger.info("Real-time push loop started.")

    async def _ws_ping_loop() -> None:
        """Keep idle WebSocket connections open through proxies."""
        while True:
            try:
                await ws_hub.ping_all()
            except (RuntimeError, OSError, ValueError) as _e:
                logger.debug("WS ping error: %s", _e, exc_info=True)
            await asyncio.sleep(30)

    _start_background(app, _ws_ping_loop())
    logger.info("WebSocket ping task started.")

    logger.info("App state initialised successfully.")


async def shutdown_app_state(app: FastAPI) -> None:
    """Stop background tasks, flush buffered events and close the database pool and
    Milvus connection.

    Args:
        app: The FastAPI application instance.
    """
    tasks = getattr(app.state, "background_tasks", [])
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)

    # Flush buffered events before the pool closes.
    event_persistence = getattr(app.state, "event_persistence", None)
    if event_persistence:
        try:
            await event_persistence.flush()
        except (asyncpg.PostgresError, OSError, RuntimeError) as exc:
            logger.warning(
                "EventPersistence flush failed during shutdown: %s",
                exc,
                exc_info=True,
            )

    vector_store = getattr(app.state, "vector_store", None)
    if vector_store is not None:
        vector_store.disconnect()

    db_pool = getattr(app.state, "db_pool", None)
    if db_pool:
        await db_pool.close()
        logger.info("TimescaleDB pool closed.")

    logger.info("App state shut down.")
