# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Report generation and retrieval endpoints.

Reports are rendered to PDF and stored under ``/app/data/reports/``
(configurable via the ``REPORTS_DIR`` environment variable).
No database persistence is used for report content.

Files are ``{report_id}__{YYYYMMDD_HHMMSS}.pdf``; no request data reaches a path.

Generation is asynchronous: ``POST /reports/generate`` returns a job
immediately (status ``pending``); the LLM + PDF work runs in the
background.  Poll ``GET /reports/{report_id}/status`` until status is
``completed`` or ``failed``, then fetch the PDF via
``GET /reports/{report_id}/download``.

Agent handoffs are visible via ``GET /reports/{report_id}/trace``.
"""

import asyncio
import logging
import os
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional, Set

import asyncpg
import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from smart_city.api.models import AgentTraceStep, ReportJobResponse, ReportRequest
from smart_city.core.stream_allocation import load_active_streams
from smart_city.llm.pdf_renderer import markdown_to_pdf

logger = logging.getLogger(__name__)

# Canonical UUID shape (8-4-4-4-12 hex). The ``report_id`` path parameter is validated
# against it before any filesystem operation.
_REPORT_ID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-" r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

# A finished job and its PDF are kept this long after the job ends, then removed when
# the next report is requested.
_FINISHED_JOB_TTL = timedelta(hours=1)

# The longest date range a report may cover: the period the database keeps
# (storage.schemas.RETENTION_SQL).
_MAX_RANGE_DAYS = 90

# The loop holds only a weak reference to a task, so running jobs are kept here.
_job_tasks: Set[asyncio.Task] = set()


def _validate_report_id(report_id: str) -> str:
    """Reject any report_id that isn't a canonical UUID string.

    Args:
        report_id: Value supplied via the URL path.

    Returns:
        The validated report_id (unchanged).

    Raises:
        HTTPException: 400 when the value is not a UUID.
    """
    if not isinstance(report_id, str) or not _REPORT_ID_RE.fullmatch(report_id):
        raise HTTPException(status_code=400, detail="Invalid report_id.")
    return report_id


@lru_cache(maxsize=1)
def _location_index() -> Dict[str, dict]:
    """Map each active zone_id to its location_name, city, lat and lon."""
    return {
        str(s["zone_id"]): {
            "location_name": s.get("location_name", ""),
            "city": s.get("city", ""),
            "lat": s.get("lat"),
            "lon": s.get("lon"),
        }
        for s in load_active_streams()
        if s.get("zone_id")
    }


def _resolve_location(zone_id: str, cache: dict) -> dict:
    """Return location metadata for a zone_id, from the metadata or the live cache."""
    meta = _location_index().get(zone_id)
    if meta is not None:
        return meta
    for data in cache.values():
        if data.get("zone_id") == zone_id:
            return {
                "location_name": data.get("location_name") or zone_id,
                "city": data.get("city"),
                "lat": data.get("lat"),
                "lon": data.get("lon"),
            }
    return {"location_name": zone_id, "city": None, "lat": None, "lon": None}


def _known_zone_ids(cache: dict) -> Set[str]:
    """Zone ids a report may target: the active metadata zones plus synthesised streams."""
    return set(_location_index()) | {str(d["zone_id"]) for d in cache.values() if d.get("zone_id")}


router = APIRouter(tags=["reports"])

REPORTS_DIR = Path(os.environ.get("REPORTS_DIR", "/app/data/reports"))


def _ensure_reports_dir() -> None:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)


def _find_pdf(report_id: str) -> Optional[Path]:
    """Return the PDF for report_id, or None. The resolved path must stay under REPORTS_DIR."""
    if not _REPORT_ID_RE.fullmatch(report_id):
        return None
    base = REPORTS_DIR.resolve()
    for pdf in REPORTS_DIR.glob(f"{report_id}__*.pdf"):
        try:
            resolved = pdf.resolve()
        except OSError:
            continue
        if base == resolved.parent or base in resolved.parents:
            return pdf
    return None


def _get_jobs(request: Request) -> Dict[str, dict]:
    """Return the in-memory job registry from app state."""
    return request.app.state.report_jobs  # type: ignore[return-value]


def _prune_finished_jobs(jobs: Dict[str, dict], now: datetime) -> None:
    """Drop the jobs that finished more than _FINISHED_JOB_TTL ago, with their PDFs."""
    for report_id, job in list(jobs.items()):
        finished_at = job.get("finished_at")
        if finished_at is None or now - finished_at <= _FINISHED_JOB_TTL:
            continue
        del jobs[report_id]
        pdf = _find_pdf(report_id)
        if pdf is not None:
            try:
                pdf.unlink()
            except OSError as exc:
                logger.warning("Could not remove the report file %s: %s", pdf.name, exc)


def _format_trace(steps: list) -> List[dict]:
    """Convert agent trace steps into AgentTraceStep dicts for the job state."""
    return [
        {"agent": step.agent, "tool": step.tool, "summary": step.summary, "timestamp": step.timestamp} for step in steps
    ]


async def _run_report_job(
    app,
    report_id: str,
    zone_id: str,
    hours: int,
    from_date: Optional[str],
    to_date: Optional[str],
    location_name: Optional[str],
) -> None:
    """Generate the report, render PDF, and update job state."""
    jobs: dict = app.state.report_jobs
    jobs[report_id]["status"] = "processing"
    latest_steps: list = []

    def _flush_trace(partial_steps: list) -> None:
        """Write partial trace steps to job state for live polling."""
        latest_steps[:] = partial_steps
        jobs[report_id]["agent_trace"] = _format_trace(partial_steps)

    def _fail(error: str) -> None:
        jobs[report_id].update({"status": "failed", "error": error, "finished_at": datetime.now(tz=timezone.utc)})

    try:
        generator = app.state.report_generator
        if generator is None:
            raise RuntimeError("Report generator not ready.")

        content = await generator.generate_incident_report(
            zone_id=zone_id,
            hours=hours,
            from_date=from_date,
            to_date=to_date,
            on_trace_update=_flush_trace,
            location_name=location_name,
        )
        # agent_trace lives on the generator every job shares, so it is read before the
        # next await gives another job the chance to overwrite it.
        final_steps = getattr(generator, "agent_trace", None) or latest_steps

        generated_at = datetime.now(tz=timezone.utc)
        pdf_bytes = await asyncio.to_thread(
            markdown_to_pdf,
            markdown_text=content,
            zone_id=zone_id,
            generated_at=generated_at.strftime("%Y-%m-%d %H:%M UTC"),
            location_name=location_name,
        )
        _ensure_reports_dir()
        filename = f"{report_id}__{generated_at.strftime('%Y%m%d_%H%M%S')}.pdf"
        (REPORTS_DIR / filename).write_bytes(pdf_bytes)
        logger.info("Report saved for report_id=%s (%d bytes)", report_id, len(pdf_bytes))

        jobs[report_id].update(
            {
                "status": "completed",
                "generated_at": generated_at,
                "finished_at": generated_at,
                "content": content,
                "agent_trace": _format_trace(final_steps),
            }
        )

    except (
        asyncpg.PostgresError,
        httpx.HTTPError,
        AttributeError,
        KeyError,
        OSError,
        RuntimeError,
        TypeError,
        ValueError,
    ) as exc:
        logger.error("Report job %s failed: %s", report_id, exc, exc_info=True)
        # A timeout carries no message of its own.
        _fail(str(exc) or f"Report generation failed ({type(exc).__name__}).")
    except Exception:
        logger.exception("Report job %s failed unexpectedly", report_id)
        _fail("Report generation failed.")


@router.post("/reports/generate", response_model=ReportJobResponse, status_code=202)
async def generate_report(body: ReportRequest, request: Request) -> ReportJobResponse:
    """Submit an async report generation job.

    Returns immediately with ``status: pending`` and a stable
    ``report_id``.  The LLM inference and PDF rendering happen in the
    background.  Poll ``GET /reports/{report_id}/status`` to track
    progress.

    Raises:
        HTTPException: 503 if the report generator is not ready.
        HTTPException: 422 if the zone is unknown or the dates are invalid.
    """
    if getattr(request.app.state, "report_generator", None) is None:
        raise HTTPException(status_code=503, detail="Report generator not ready.")

    cache: dict = getattr(request.app.state, "density_cache", {})
    if body.zone_id not in _known_zone_ids(cache):
        raise HTTPException(status_code=422, detail="Unknown zone_id.")

    if bool(body.from_date) != bool(body.to_date):
        raise HTTPException(status_code=422, detail="Provide both from_date and to_date, or neither.")
    if body.from_date and body.to_date:
        try:
            dt_from = date.fromisoformat(body.from_date)
            dt_to = date.fromisoformat(body.to_date)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=f"Invalid date format: {exc}") from exc
        if dt_from > dt_to:
            raise HTTPException(
                status_code=422,
                detail=(f"from_date ({body.from_date}) must not be " f"after to_date ({body.to_date})."),
            )
        # The report window is counted in UTC days.
        if dt_from > datetime.now(tz=timezone.utc).date():
            raise HTTPException(
                status_code=422,
                detail=(f"from_date ({body.from_date}) is in the future; " "no data will exist for that range."),
            )
        if (dt_to - dt_from).days >= _MAX_RANGE_DAYS:
            raise HTTPException(
                status_code=422,
                detail=f"The date range covers more than {_MAX_RANGE_DAYS} days, the period the database keeps.",
            )

    report_id = str(uuid.uuid4())
    submitted_at = datetime.now(tz=timezone.utc)
    jobs = _get_jobs(request)
    _prune_finished_jobs(jobs, submitted_at)

    loc = _resolve_location(body.zone_id, cache)
    resolved_name = loc["location_name"] or body.zone_id

    jobs[report_id] = {
        "status": "pending",
        "zone_id": body.zone_id,
        "location_name": resolved_name,
        "city": loc["city"],
        "lat": loc["lat"],
        "lon": loc["lon"],
        "submitted_at": submitted_at,
        "generated_at": None,
        "finished_at": None,
        "error": None,
        "content": None,
        "agent_trace": None,
    }

    task = asyncio.create_task(
        _run_report_job(
            app=request.app,
            report_id=report_id,
            zone_id=body.zone_id,
            hours=body.hours,
            from_date=body.from_date,
            to_date=body.to_date,
            location_name=resolved_name,
        )
    )
    _job_tasks.add(task)
    task.add_done_callback(_job_tasks.discard)

    return ReportJobResponse(
        report_id=report_id,
        status="pending",
        zone_id=body.zone_id,
        location_name=resolved_name,
        city=loc["city"],
        lat=loc["lat"],
        lon=loc["lon"],
        submitted_at=submitted_at,
    )


@router.get("/reports/{report_id}/status", response_model=ReportJobResponse)
async def get_report_status(report_id: str, request: Request) -> ReportJobResponse:
    """Poll the status of an async report generation job.

    Returns:
        Current job status.  ``status`` is one of:
        ``pending`` | ``processing`` | ``completed`` | ``failed``.

    Raises:
        HTTPException: 400 if report_id is not a valid UUID.
        HTTPException: 404 if the report_id is unknown.
    """
    _validate_report_id(report_id)
    jobs = _get_jobs(request)
    job = jobs.get(report_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Report job not found.")

    return ReportJobResponse(report_id=report_id, **job)


@router.get("/reports/{report_id}/trace", response_model=List[AgentTraceStep])
async def get_report_trace(report_id: str, request: Request) -> List[AgentTraceStep]:
    """Return the agent trace of a report: each step's agent, the tool it called and a
    summary of the result, in order. Steps appear while the job is processing.

    Raises:
        HTTPException: 400 if report_id is not a valid UUID.
        HTTPException: 404 if the report_id is unknown.
    """
    _validate_report_id(report_id)
    jobs = _get_jobs(request)
    job = jobs.get(report_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Report job not found.")
    return [AgentTraceStep(**step) for step in (job.get("agent_trace") or [])]


@router.get("/reports/{report_id}/download")
async def download_report(report_id: str) -> FileResponse:
    """Download a completed report as a PDF file.

    Raises:
        HTTPException: 400 if report_id is not a valid UUID.
        HTTPException: 404 if the report file does not exist.
    """
    _validate_report_id(report_id)
    _ensure_reports_dir()
    pdf_path = _find_pdf(report_id)
    if pdf_path is None:
        raise HTTPException(status_code=404, detail="Report not found.")

    return FileResponse(
        path=str(pdf_path),
        media_type="application/pdf",
        filename=pdf_path.name,
    )
