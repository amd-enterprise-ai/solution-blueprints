# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from app.orchestrator_client import AnalyzeResult, IntakeGateInfo
from app.scoring.base import CaseInput, CaseRecord, EvalTargets, Sufficiency
from app.scoring.intake_gate import IntakeGateScorer


def _make_case(case_id: str) -> CaseRecord:
    return CaseRecord(
        id=case_id,
        input=CaseInput(text="note text", specialty=None, case_tag=None),
        sufficiency=Sufficiency(sufficient=True, soap_quality=4, rationale=None),
        ddx=None,
        eval_targets=EvalTargets(sufficiency_classification=True, ddx_precision=False, insufficient_degradation=False),
    )


def test_applies_to_every_case():
    scorer = IntakeGateScorer()
    assert scorer.applies_to(_make_case("0001")) is True
    assert scorer.applies_to(_make_case("9999")) is True


async def test_reports_not_rejected_when_gate_passed():
    scorer = IntakeGateScorer()
    case = _make_case("0001")
    output = AnalyzeResult(diagnoses=[], raw={})

    results = await scorer.score(case, output)

    metrics = {r.metric: r.value for r in results}
    assert metrics == {"intake_gate_rejected": False}


async def test_reports_rejected_with_detail_when_gate_rejected():
    scorer = IntakeGateScorer()
    case = _make_case("0001")
    output = AnalyzeResult(
        diagnoses=[], intake_gate=IntakeGateInfo(verdict="off_topic", reason="Not clinical."), raw={}
    )

    results = await scorer.score(case, output)

    metrics = {r.metric: r.value for r in results}
    assert metrics["intake_gate_rejected"] is True
    rejected_result = next(r for r in results if r.metric == "intake_gate_rejected")
    assert "off_topic" in rejected_result.detail
    assert "Not clinical." in rejected_result.detail


async def test_no_calibration_metric_for_unknown_case_id():
    scorer = IntakeGateScorer()
    case = _make_case("9999")
    output = AnalyzeResult(diagnoses=[], raw={})

    results = await scorer.score(case, output)

    metrics = {r.metric for r in results}
    assert "intake_gate_calibration_match" not in metrics


async def test_calibration_match_for_known_case_that_should_reject():
    scorer = IntakeGateScorer()
    case = _make_case("0004")
    output = AnalyzeResult(
        diagnoses=[], intake_gate=IntakeGateInfo(verdict="insufficient", reason="Too sparse."), raw={}
    )

    results = await scorer.score(case, output)

    metrics = {r.metric: r.value for r in results}
    assert metrics["intake_gate_calibration_match"] is True


async def test_calibration_mismatch_for_known_case_that_should_not_reject():
    scorer = IntakeGateScorer()
    case = _make_case("0031")
    output = AnalyzeResult(
        diagnoses=[], intake_gate=IntakeGateInfo(verdict="insufficient", reason="Wrongly rejected."), raw={}
    )

    results = await scorer.score(case, output)

    metrics = {r.metric: r.value for r in results}
    # 0031 is a known "must NOT reject" case -- expected verdict is "sufficient",
    # actual verdict here is "insufficient", so this must report a mismatch.
    assert metrics["intake_gate_calibration_match"] is False


async def test_calibration_match_for_known_case_that_should_not_reject_and_did_not():
    scorer = IntakeGateScorer()
    case = _make_case("0059")
    output = AnalyzeResult(diagnoses=[], raw={})  # no intake_gate -- gate passed, actual verdict is "sufficient"

    results = await scorer.score(case, output)

    metrics = {r.metric: r.value for r in results}
    assert metrics["intake_gate_calibration_match"] is True
