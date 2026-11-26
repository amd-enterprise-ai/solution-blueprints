# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from app.orchestrator_client import AnalyzeResult
from app.scoring.base import CaseInput, CaseRecord, EvalTargets, Sufficiency
from app.scoring.sufficiency import SufficiencyScorer, check_sufficiency

SUFFICIENT_NOTE = """
PATIENT: Male, 34 years old.
VITAL SIGNS: Temperature 38.1C, Blood Pressure 118/76 mmHg, Heart Rate 92 bpm,
Respiratory Rate 16/min, SpO2 98% on room air.
PHYSICAL EXAMINATION: On examination, auscultation reveals normal breath sounds.
LABS: WBC 11.2, CRP 40, ESR 30.
""".strip()

INSUFFICIENT_NOTE = "PATIENT: Male, 28 years old. CHIEF COMPLAINT: Chest pain."


def test_check_sufficiency_true_when_all_sections_present():
    sufficient, missing = check_sufficiency(SUFFICIENT_NOTE)
    assert sufficient is True
    assert missing == []


def test_check_sufficiency_false_for_short_note():
    sufficient, missing = check_sufficiency(INSUFFICIENT_NOTE)
    assert sufficient is False
    assert "Vital Signs" in missing
    assert "Physical Examination" in missing
    assert "Labs / ECG" in missing


def _make_case(text: str, golden_sufficient: bool) -> CaseRecord:
    return CaseRecord(
        id="0001",
        input=CaseInput(text=text, specialty=None, case_tag=None),
        sufficiency=Sufficiency(sufficient=golden_sufficient, soap_quality=None, rationale=None),
        ddx=None,
        eval_targets=EvalTargets(sufficiency_classification=True, ddx_precision=False, insufficient_degradation=False),
    )


async def test_sufficiency_scorer_applies_to_every_case():
    scorer = SufficiencyScorer()
    case = _make_case(SUFFICIENT_NOTE, golden_sufficient=True)
    assert scorer.applies_to(case) is True


async def test_sufficiency_scorer_reports_match():
    scorer = SufficiencyScorer()
    case = _make_case(SUFFICIENT_NOTE, golden_sufficient=True)
    output = AnalyzeResult(diagnoses=[], raw={})

    results = await scorer.score(case, output)

    assert len(results) == 1
    assert results[0].metric == "sufficiency_match"
    assert results[0].value is True


async def test_sufficiency_scorer_reports_mismatch():
    scorer = SufficiencyScorer()
    # Golden says sufficient, but the note text is actually short -- predicted
    # sufficiency will be False, so this should score as a mismatch.
    case = _make_case(INSUFFICIENT_NOTE, golden_sufficient=True)
    output = AnalyzeResult(diagnoses=[], raw={})

    results = await scorer.score(case, output)

    assert results[0].value is False
