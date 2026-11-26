# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
The single place that turns Settings into real, concrete clients and runs an
evaluation. Both the webhook handler (app/main.py) and the CLI (app/cli.py)
call run_evaluation_from_config() -- neither contains any evaluation logic of
its own, so a live Langfuse-triggered run and a CI run execute identical code.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Awaitable, Dict, Optional

from .config import settings
from .judge_client import RubricJudge
from .langfuse_client import LangfuseRunClient
from .orchestrator_client import OrchestratorClient
from .runner import RunConfig, RunSummary, run_evaluation
from .scoring.base import Scorer
from .scoring.ddx_precision import DdxPrecisionScorer
from .scoring.insufficient_degradation import InsufficientDegradationScorer
from .scoring.intake_gate import IntakeGateScorer
from .scoring.sufficiency import SufficiencyScorer

logger = logging.getLogger(__name__)


def _load_rubric() -> Dict[str, Any]:
    path = settings.resolved_rubric_path()
    with Path(path).open("r", encoding="utf-8") as f:
        return json.load(f)


async def _close_ignoring_cross_loop_error(name: str, close: Awaitable[None]) -> None:
    """run_evaluation() drives the task/evaluator closures via
    asyncio.to_thread(dataset.run_experiment, ...), which -- since that
    worker thread has no event loop of its own -- makes the SDK create its
    OWN temporary event loop internally to run them, then closes that loop
    when run_experiment returns. orchestrator/judge's httpx.AsyncClient were
    constructed on the outer loop but do their actual HTTP calls on that now-
    dead temporary loop, so closing them here always raises a RuntimeError --
    an expected consequence of that architecture, not a real failure.

    The exact message depends on which event loop backend is active: plain
    asyncio raises "Event loop is closed", while uvicorn[standard]'s uvloop
    (uvloop.EventLoopPolicy, installed process-wide, so asyncio.run() inside
    the worker thread also creates a uvloop-based loop) raises a differently
    worded RuntimeError from its Cython transport instead ("unable to
    perform operation on <TCPTransport ...>; the handler is closed").
    Matching on message text is a losing game across backends/versions, so
    this catches RuntimeError categorically for this specific, well-
    understood cross-loop-close scenario. Swallowing it matters for its own
    sake too: letting it propagate would abort whichever `finally` steps
    come after it, most importantly the langfuse.flush() that actually gets
    a run's results visible."""
    try:
        await close
    except RuntimeError as exc:
        logger.debug("%s.close() hit the expected cross-loop RuntimeError (%s), ignoring", name, exc)


async def run_evaluation_from_config(
    dataset_name: str,
    run_name: str,
    concurrency: Optional[int] = None,
) -> RunSummary:
    rubric = _load_rubric()
    judge = RubricJudge(
        llm_base_url=settings.llm_base_url, model=settings.llm_model, rubric=rubric, timeout=settings.llm_timeout
    )
    scorers: list[Scorer] = [
        SufficiencyScorer(),
        DdxPrecisionScorer(judge=judge),
        InsufficientDegradationScorer(judge=judge),
        IntakeGateScorer(),
    ]

    langfuse = LangfuseRunClient(
        public_key=settings.langfuse_public_key,
        secret_key=settings.langfuse_secret_key,
        host=settings.langfuse_host,
    )
    orchestrator = OrchestratorClient(base_url=settings.orchestrator_base_url)

    try:
        dataset = langfuse.get_dataset(dataset_name)
        config = RunConfig(
            dataset_name=dataset_name,
            run_name=run_name,
            concurrency=concurrency if concurrency is not None else settings.eval_concurrency,
        )
        summary = await run_evaluation(dataset, config, scorers, orchestrator)
        if summary.dataset_run_url and settings.langfuse_public_url:
            summary.dataset_run_url = summary.dataset_run_url.replace(
                settings.langfuse_host.rstrip("/"), settings.langfuse_public_url.rstrip("/"), 1
            )
        return summary
    finally:
        await _close_ignoring_cross_loop_error("orchestrator", orchestrator.close())
        await _close_ignoring_cross_loop_error("judge", judge.close())
        langfuse.flush()
