# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import logging
import time
from typing import Optional

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request

from .config import settings
from .security import verify_signature
from .wiring import run_evaluation_from_config

logging.basicConfig(level=settings.log_level.upper())
logger = logging.getLogger(__name__)

app = FastAPI(title="Clinical DDx Eval Runner", version="1.0.0")


def _sanitize_for_log(value: object) -> str:
    """Return a single-line representation safe for plain-text logs.

    dataset_name/run_name come straight from an external webhook payload, so
    logging them raw would let a caller forge extra log lines (CRLF log
    injection)."""
    return str(value).replace("\r", "").replace("\n", "")


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


async def _run_and_log(dataset_name: str, run_name: str) -> None:
    """BackgroundTasks swallows this coroutine's return value entirely, and
    an exception here only surfaces as a raw ASGI-level traceback (or,
    depending on what raised, not at all) -- neither gives an operator any
    signal from `docker compose logs evaluator` about whether a
    webhook-triggered run is still working, finished, or died. Wrapping it
    here so every run's outcome is always visible, matching what the CLI
    already prints for the same code path."""
    logger.info(
        "Starting eval run '%s' for dataset '%s'",
        _sanitize_for_log(run_name),
        _sanitize_for_log(dataset_name),
    )
    try:
        summary = await run_evaluation_from_config(dataset_name, run_name)
    except Exception:
        logger.exception(
            "Eval run '%s' for dataset '%s' failed",
            _sanitize_for_log(run_name),
            _sanitize_for_log(dataset_name),
        )
        return
    logger.info(
        "Finished eval run '%s': %d/%d succeeded, %d failed%s",
        _sanitize_for_log(summary.run_name),
        summary.succeeded,
        summary.total_items,
        summary.failed,
        f" -- {summary.dataset_run_url}" if summary.dataset_run_url else "",
    )


@app.post("/webhook/langfuse-run", status_code=202)
async def langfuse_run_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    x_langfuse_signature: Optional[str] = Header(default=None),
) -> dict:
    body = await request.body()
    if not verify_signature(body, x_langfuse_signature, settings.langfuse_webhook_secret):
        raise HTTPException(status_code=401, detail="invalid signature")

    try:
        payload = await request.json()
        if not isinstance(payload, dict):
            raise ValueError("payload must be a JSON object")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"invalid JSON payload: {exc}") from exc

    dataset_name = payload.get("dataset_name") or payload.get("datasetName")
    if not dataset_name:
        raise HTTPException(status_code=422, detail="dataset_name is required")
    # Langfuse's own "Run Experiment" UI button never sends a run_name in its
    # webhook payload, so every UI-triggered run falls through to this default.
    # run_experiment(dataset, run_name) treats that pair as a stable identity, so
    # a static default would merge repeated UI-triggered runs into one
    # ever-growing dataset run. The timestamp suffix keeps each UI-triggered
    # invocation distinct.
    run_name = payload.get("run_name") or payload.get("runName") or f"run-{dataset_name}-{int(time.time() * 1000)}"

    background_tasks.add_task(_run_and_log, dataset_name, run_name)
    logger.info(
        "Accepted eval run '%s' for dataset '%s'",
        _sanitize_for_log(run_name),
        _sanitize_for_log(dataset_name),
    )
    return {"status": "accepted", "run_name": run_name}
