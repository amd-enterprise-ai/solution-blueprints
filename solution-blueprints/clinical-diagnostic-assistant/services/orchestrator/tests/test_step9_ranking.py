# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT


def test_rank_diagnoses_sorts_and_clamps():
    from app.pipeline.step9_ranking import rank_diagnoses
    from app.schemas import Diagnosis

    # Diagnosis.confidence has Field(ge=0.0, le=1.0), which pydantic enforces at
    # construction time -- so an out-of-range value can only arrive via direct
    # attribute mutation after construction (pydantic v2 doesn't validate on
    # assignment by default), not via Diagnosis(confidence=1.5, ...) directly.
    a = Diagnosis(name="A", confidence=0.3, evidence=[])
    b = Diagnosis(name="B", confidence=0.9, evidence=[])
    b.confidence = 1.5  # simulates an out-of-range value arriving via mutation
    c = Diagnosis(name="C", confidence=0.1, evidence=[])
    c.confidence = -0.2

    ranked = rank_diagnoses([a, b, c])

    assert [d.name for d in ranked] == ["B", "A", "C"]
    assert ranked[0].confidence == 1.0
    assert ranked[2].confidence == 0.0


def test_rank_diagnoses_empty_list():
    from app.pipeline.step9_ranking import rank_diagnoses

    assert rank_diagnoses([]) == []
