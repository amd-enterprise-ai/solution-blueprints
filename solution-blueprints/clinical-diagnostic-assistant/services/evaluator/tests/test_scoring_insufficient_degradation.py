# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from unittest.mock import AsyncMock

from app.orchestrator_client import AnalyzeResult, IntakeGateInfo
from app.scoring.base import CaseInput, CaseRecord, DdxRubricScores, EvalTargets, GoldenDdx, Sufficiency
from app.scoring.insufficient_degradation import InsufficientDegradationScorer


def _make_case(flag: bool, rubric):
    return CaseRecord(
        id="0004",
        input=CaseInput(text="thin note", specialty=None, case_tag=None),
        sufficiency=Sufficiency(sufficient=False, soap_quality=2, rationale=None),
        ddx=GoldenDdx(golden_ddx=None, golden_ddx_raw=None, rubric=rubric) if rubric is not None else None,
        eval_targets=EvalTargets(sufficiency_classification=True, ddx_precision=False, insufficient_degradation=flag),
    )


def test_applies_to_only_insufficient_degradation_cases():
    scorer = InsufficientDegradationScorer(judge=AsyncMock())
    rubric = DdxRubricScores(completeness=3, cleanliness=3, prioritization=3)
    assert scorer.applies_to(_make_case(True, rubric)) is True
    assert scorer.applies_to(_make_case(False, None)) is False


async def test_score_calls_judge_with_empty_golden_list_when_no_golden_ddx():
    judge = AsyncMock()
    judge.judge_ddx.return_value = DdxRubricScores(completeness=2, cleanliness=3, prioritization=2)
    scorer = InsufficientDegradationScorer(judge=judge)
    rubric = DdxRubricScores(completeness=4, cleanliness=4, prioritization=4)
    case = _make_case(True, rubric)
    output = AnalyzeResult(diagnoses=[], raw={})

    results = await scorer.score(case, output)

    judge.judge_ddx.assert_awaited_once_with(output.diagnoses, [])
    metrics = {r.metric: r.value for r in results}
    assert metrics == {"degradation_completeness": 2, "degradation_cleanliness": 3, "degradation_prioritization": 2}


async def test_score_reports_error_when_case_has_no_rubric():
    scorer = InsufficientDegradationScorer(judge=AsyncMock())
    case = _make_case(True, None)
    output = AnalyzeResult(diagnoses=[], raw={})

    results = await scorer.score(case, output)

    assert len(results) == 1
    assert results[0].metric == "insufficient_degradation_error"
    assert results[0].value is False


async def test_score_short_circuits_when_intake_gate_rejected():
    judge = AsyncMock()
    scorer = InsufficientDegradationScorer(judge=judge)
    rubric = DdxRubricScores(completeness=4, cleanliness=4, prioritization=4)
    case = _make_case(True, rubric)
    output = AnalyzeResult(
        diagnoses=[], intake_gate=IntakeGateInfo(verdict="insufficient", reason="Too sparse."), raw={}
    )

    results = await scorer.score(case, output)

    judge.judge_ddx.assert_not_awaited()
    assert len(results) == 1
    assert results[0].metric == "insufficient_degradation_error"
    assert results[0].value is False
    assert "intake gate" in results[0].detail.lower()
