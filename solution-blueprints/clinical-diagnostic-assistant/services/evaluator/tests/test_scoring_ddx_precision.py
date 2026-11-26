# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from unittest.mock import AsyncMock

from app.orchestrator_client import AnalyzeResult, IntakeGateInfo, PredictedDiagnosis
from app.scoring.base import CaseInput, CaseRecord, DdxRubricScores, EvalTargets, GoldenDdx, GoldenDdxEntry, Sufficiency
from app.scoring.ddx_precision import DdxPrecisionScorer


def _make_case(ddx_precision_flag: bool, golden_ddx):
    return CaseRecord(
        id="0001",
        input=CaseInput(text="note text", specialty=None, case_tag=None),
        sufficiency=Sufficiency(sufficient=True, soap_quality=4, rationale=None),
        ddx=GoldenDdx(golden_ddx=golden_ddx, golden_ddx_raw=None, rubric=None) if golden_ddx is not None else None,
        eval_targets=EvalTargets(
            sufficiency_classification=True, ddx_precision=ddx_precision_flag, insufficient_degradation=False
        ),
    )


def test_applies_to_only_ddx_precision_cases():
    scorer = DdxPrecisionScorer(judge=AsyncMock())
    assert scorer.applies_to(_make_case(True, [GoldenDdxEntry(rank=1, icd10=["A00"], label="x", snomed=[])])) is True
    assert scorer.applies_to(_make_case(False, None)) is False


async def test_score_calls_judge_and_returns_three_results():
    judge = AsyncMock()
    judge.judge_ddx.return_value = DdxRubricScores(completeness=4, cleanliness=5, prioritization=3)
    scorer = DdxPrecisionScorer(judge=judge)
    golden = [GoldenDdxEntry(rank=1, icd10=["A69.2"], label="Lyme disease", snomed=["23502006"])]
    case = _make_case(True, golden)
    output = AnalyzeResult(diagnoses=[PredictedDiagnosis(name="Lyme disease", confidence=0.8)], raw={})

    results = await scorer.score(case, output)

    judge.judge_ddx.assert_awaited_once_with(output.diagnoses, golden)
    metrics = {r.metric: r.value for r in results}
    assert metrics == {"ddx_completeness": 4, "ddx_cleanliness": 5, "ddx_prioritization": 3}


async def test_score_reports_error_when_case_has_no_golden_ddx():
    scorer = DdxPrecisionScorer(judge=AsyncMock())
    case = _make_case(True, None)
    output = AnalyzeResult(diagnoses=[], raw={})

    results = await scorer.score(case, output)

    assert len(results) == 1
    assert results[0].metric == "ddx_precision_error"
    assert results[0].value is False


async def test_score_short_circuits_when_intake_gate_rejected():
    judge = AsyncMock()
    scorer = DdxPrecisionScorer(judge=judge)
    golden = [GoldenDdxEntry(rank=1, icd10=["A69.2"], label="Lyme disease", snomed=["23502006"])]
    case = _make_case(True, golden)
    output = AnalyzeResult(
        diagnoses=[], intake_gate=IntakeGateInfo(verdict="off_topic", reason="Not clinical."), raw={}
    )

    results = await scorer.score(case, output)

    judge.judge_ddx.assert_not_awaited()
    assert len(results) == 1
    assert results[0].metric == "ddx_precision_error"
    assert results[0].value is False
    assert "intake gate" in results[0].detail.lower()
