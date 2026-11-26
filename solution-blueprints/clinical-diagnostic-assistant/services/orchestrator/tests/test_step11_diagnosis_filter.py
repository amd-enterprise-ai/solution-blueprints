# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT


def test_filter_low_confidence_drops_below_threshold(monkeypatch):
    from app.config import settings
    from app.pipeline.step11_diagnosis_filter import filter_low_confidence
    from app.schemas import Diagnosis

    monkeypatch.setattr(settings, "diagnosis_min_confidence", 0.25)

    diagnoses = [
        Diagnosis(name="A", confidence=0.9, evidence=[]),
        Diagnosis(name="B", confidence=0.1, evidence=[]),
    ]

    filtered = filter_low_confidence(diagnoses)

    assert [d.name for d in filtered] == ["A"]


def test_filter_low_confidence_empty_list():
    from app.pipeline.step11_diagnosis_filter import filter_low_confidence

    assert filter_low_confidence([]) == []
