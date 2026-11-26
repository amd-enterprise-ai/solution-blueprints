# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import pytest
from app.pipeline.step12_diagnosis_coding import attach_diagnosis_codes
from app.schemas import Diagnosis


@pytest.mark.asyncio
async def test_returns_diagnoses_uncoded_when_medcat_disabled():
    diagnoses = [Diagnosis(name="Lyme disease", confidence=0.8, evidence=[])]

    result = await attach_diagnosis_codes(diagnoses, [], None)

    assert result == diagnoses
    assert result[0].cui is None
