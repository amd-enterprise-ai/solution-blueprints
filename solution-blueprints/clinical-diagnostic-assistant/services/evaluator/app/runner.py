# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel

from .orchestrator_client import AnalyzeResult, IntakeGateInfo, OrchestratorClient, PredictedDiagnosis
from .scoring.base import CaseRecord, Scorer

logger = logging.getLogger(__name__)


@dataclass
class RunConfig:
    dataset_name: str
    run_name: str
    concurrency: int = 5


@dataclass
class RunSummary:
    run_name: str
    total_items: int
    succeeded: int
    failed: int
    dataset_run_url: Optional[str] = None


class TaskOutput(BaseModel):
    status: Literal["ok", "error"]
    diagnoses: List[PredictedDiagnosis] = []
    intake_gate: Optional[IntakeGateInfo] = None
    error: Optional[str] = None


def _build_task(orchestrator: OrchestratorClient):
    """Returns an async task function matching the langfuse SDK's
    TaskFunction protocol: `async def task(*, item, **kwargs) -> TaskOutput`.
    Never raises -- neither a malformed `item.input` nor an orchestrator
    failure is allowed to propagate into `dataset.run_experiment()`; both
    become a `status="error"` TaskOutput instead. This matters beyond this
    service's standing "per-item failure is never fatal to the run"
    requirement: the SDK's internal `asyncio.gather(..., return_exceptions=True)`
    catches a raised exception but then drops that item out of
    `valid_results` entirely, so it would silently vanish from
    `result.item_results` (undercounting `RunSummary.total_items`) rather
    than being counted as a failure."""

    async def _task(*, item: Any, **kwargs: Any) -> TaskOutput:
        case: Optional[CaseRecord] = None
        try:
            case = CaseRecord.model_validate(item.input)
            result = await orchestrator.analyze(case.input.text or "")
            return TaskOutput(status="ok", diagnoses=result.diagnoses, intake_gate=result.intake_gate)
        except Exception as exc:
            if case is not None:
                logger.exception("Case %s failed during analysis", case.id)
            else:
                logger.exception("Case failed to validate item.input: %r", item.input)
            return TaskOutput(status="error", error=str(exc))

    _task.__name__ = "analyze"
    return _task


def _build_evaluator(scorer: Scorer):
    """Returns an async evaluator function matching the langfuse SDK's
    EvaluatorFunction protocol: `async def evaluator(*, input, output,
    expected_output=None, metadata=None, **kwargs) -> List[Evaluation]`.
    Re-derives `CaseRecord` from `input` (the same JSON seed_dataset.py
    uploaded) rather than threading it through `output`, so the evaluator's
    only inputs are what the SDK protocol itself hands it.

    When the task failed for this item (`output.status == "error"`), every
    evaluator short-circuits to a single error Evaluation instead of calling
    `scorer.score(...)` -- a failed orchestrator call skips scoring entirely
    for that case, including for scorers like SufficiencyScorer that don't
    actually read `output`, so a failed case is reported as an error by every
    applicable scorer rather than being partially scored.

    `scorer.score(...)` itself is also guarded: RubricJudge.judge_ddx (used by
    DdxPrecisionScorer/InsufficientDegradationScorer) raises JudgeError on
    connection errors, HTTP failures, or unparsable judge responses. Left
    unguarded, that exception would propagate out of this closure; the SDK
    catches it internally and only logs it, so the failure would never reach
    `ExperimentItemResult`/`RunSummary` and a run could report full success
    while silently producing zero scores for the affected items. The
    `_judge_error` suffix used below is deliberately distinct from both this
    function's own `_error` suffix (for `output.status == "error"`, above)
    and from the `_error` suffix DdxPrecisionScorer/InsufficientDegradationScorer
    use internally for "case routed here but missing golden_ddx/rubric data"
    -- three unrelated failure modes that must stay distinguishable by name,
    not just by comment text.

    A fourth case deliberately reuses one of these names rather than adding a new
    one: `DdxPrecisionScorer`/`InsufficientDegradationScorer` also return their own
    `ddx_precision_error`/`insufficient_degradation_error` when `output.intake_gate
    is not None` (the intake gate rejected this case before the pipeline ran). This
    is safe because `IntakeGateScorer`'s `intake_gate_rejected=True` is always
    co-emitted on the same item, so cross-referencing separates "missing golden_ddx/
    rubric" from "gate rejected" without needing a new metric name."""

    async def _evaluator(
        *, input: Any, output: TaskOutput, expected_output: Any = None, metadata: Any = None, **kwargs: Any
    ) -> List[Dict[str, Any]]:
        case = CaseRecord.model_validate(input)
        if not scorer.applies_to(case):
            return []
        if output.status == "error":
            return [{"name": f"{scorer.name}_error", "value": False, "comment": output.error}]
        analyze_result = AnalyzeResult(diagnoses=output.diagnoses, intake_gate=output.intake_gate, raw={})
        try:
            scores = await scorer.score(case, analyze_result)
        except Exception as exc:
            logger.exception("Scorer %s failed for case %s", scorer.name, case.id)
            return [{"name": f"{scorer.name}_judge_error", "value": False, "comment": str(exc)}]
        return [{"name": s.metric, "value": s.value, "comment": s.detail} for s in scores]

    _evaluator.__name__ = f"{scorer.name}_evaluator"
    return _evaluator


async def run_evaluation(
    dataset: Any,
    config: RunConfig,
    scorers: List[Scorer],
    orchestrator: OrchestratorClient,
) -> RunSummary:
    task = _build_task(orchestrator)
    evaluators = [_build_evaluator(s) for s in scorers]

    result = await asyncio.to_thread(
        dataset.run_experiment,
        name=config.run_name,
        # run_name is an exact override -- without it, run_experiment appends
        # an ISO timestamp to `name` instead of using it verbatim, which
        # would break the CLI/webhook contract of the caller choosing the
        # run's exact display name.
        run_name=config.run_name,
        task=task,
        evaluators=evaluators,
        max_concurrency=config.concurrency,
    )

    succeeded = sum(1 for r in result.item_results if r.output.status == "ok")
    failed = len(result.item_results) - succeeded
    return RunSummary(
        run_name=config.run_name,
        total_items=len(result.item_results),
        succeeded=succeeded,
        failed=failed,
        dataset_run_url=result.dataset_run_url,
    )
