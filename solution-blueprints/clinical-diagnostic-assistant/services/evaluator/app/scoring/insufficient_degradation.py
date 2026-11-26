# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

from typing import List

from ..judge_client import RubricJudge
from ..orchestrator_client import AnalyzeResult
from .base import CaseRecord, ScoreResult


class InsufficientDegradationScorer:
    """Scores the same completeness/cleanliness/prioritization rubric as
    DdxPrecisionScorer, via the same RubricJudge -- the metric's meaning
    ("did the pipeline degrade gracefully rather than confidently hallucinate")
    comes entirely from which cases route here, not from different scoring
    code.

    Real insufficient_degradation cases have rubric scores but NO golden_ddx
    (per ddx_dataset/README.md's documented routing rule: "NOT sufficient
    AND has rubric scores" -- not "has golden_ddx"). The gate below checks
    for `rubric`, not `golden_ddx`, to match that. When there's no golden
    differential to compare against, the judge is called with an empty
    reference list -- its prompt-building already renders "(none)" for an
    empty golden list, so this degrades gracefully rather than erroring."""

    name = "insufficient_degradation"

    def __init__(self, judge: RubricJudge) -> None:
        self._judge = judge

    def applies_to(self, case: CaseRecord) -> bool:
        return case.eval_targets.insufficient_degradation

    async def score(self, case: CaseRecord, output: AnalyzeResult) -> List[ScoreResult]:
        if output.intake_gate is not None:
            return [
                ScoreResult(
                    metric="insufficient_degradation_error",
                    value=False,
                    detail=f"intake gate rejected this case (verdict={output.intake_gate.verdict}) -- pipeline never ran, not a real degradation miss",
                )
            ]
        if not case.ddx or not case.ddx.rubric:
            return [
                ScoreResult(
                    metric="insufficient_degradation_error",
                    value=False,
                    detail="case routed to insufficient_degradation but has no rubric scores",
                )
            ]
        golden = case.ddx.golden_ddx or []
        scores = await self._judge.judge_ddx(output.diagnoses, golden)
        return [
            ScoreResult(metric="degradation_completeness", value=scores.completeness),
            ScoreResult(metric="degradation_cleanliness", value=scores.cleanliness),
            ScoreResult(metric="degradation_prioritization", value=scores.prioritization),
        ]
