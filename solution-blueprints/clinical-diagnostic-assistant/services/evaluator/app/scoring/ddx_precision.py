# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

from typing import List

from ..judge_client import RubricJudge
from ..orchestrator_client import AnalyzeResult
from .base import CaseRecord, ScoreResult


class DdxPrecisionScorer:
    name = "ddx_precision"

    def __init__(self, judge: RubricJudge) -> None:
        self._judge = judge

    def applies_to(self, case: CaseRecord) -> bool:
        return case.eval_targets.ddx_precision

    async def score(self, case: CaseRecord, output: AnalyzeResult) -> List[ScoreResult]:
        if output.intake_gate is not None:
            return [
                ScoreResult(
                    metric="ddx_precision_error",
                    value=False,
                    detail=f"intake gate rejected this case (verdict={output.intake_gate.verdict}) -- pipeline never ran, not a real precision miss",
                )
            ]
        golden = case.ddx.golden_ddx if case.ddx else None
        if not golden:
            return [
                ScoreResult(
                    metric="ddx_precision_error",
                    value=False,
                    detail="case routed to ddx_precision but has no golden_ddx",
                )
            ]
        scores = await self._judge.judge_ddx(output.diagnoses, golden)
        return [
            ScoreResult(metric="ddx_completeness", value=scores.completeness),
            ScoreResult(metric="ddx_cleanliness", value=scores.cleanliness),
            ScoreResult(metric="ddx_prioritization", value=scores.prioritization),
        ]
