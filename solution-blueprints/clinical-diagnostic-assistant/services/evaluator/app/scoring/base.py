# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

from typing import List, Optional, Protocol, Union

from pydantic import BaseModel

from ..orchestrator_client import AnalyzeResult


class CaseInput(BaseModel):
    text: Optional[str] = None
    specialty: Optional[str] = None
    case_tag: Optional[str] = None


class Sufficiency(BaseModel):
    sufficient: bool
    soap_quality: Optional[int] = None
    rationale: Optional[str] = None


class GoldenDdxEntry(BaseModel):
    rank: int
    icd10: List[str]
    label: str
    snomed: List[str] = []


class DdxRubricScores(BaseModel):
    completeness: int
    cleanliness: int
    prioritization: int


class GoldenDdx(BaseModel):
    golden_ddx: Optional[List[GoldenDdxEntry]] = None
    golden_ddx_raw: Optional[str] = None
    rubric: Optional[DdxRubricScores] = None


class EvalTargets(BaseModel):
    sufficiency_classification: bool
    ddx_precision: bool
    insufficient_degradation: bool


class CaseRecord(BaseModel):
    id: str
    input: CaseInput
    sufficiency: Sufficiency
    ddx: Optional[GoldenDdx] = None
    eval_targets: EvalTargets


class ScoreResult(BaseModel):
    metric: str
    value: Union[float, bool]
    detail: Optional[str] = None


class Scorer(Protocol):
    name: str

    def applies_to(self, case: CaseRecord) -> bool:
        pass

    async def score(self, case: CaseRecord, output: AnalyzeResult) -> List[ScoreResult]:
        pass
