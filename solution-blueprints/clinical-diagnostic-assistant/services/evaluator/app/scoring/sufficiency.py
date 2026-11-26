# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Ported from services/ui/frontend/src/utils/sufficiency.ts (checkSufficiency).

IMPORTANT: this is a line-for-line port of the frontend's heuristic, not a
new/independent implementation -- the orchestrator's own $analyze-note response
has no sufficiency signal (see that file's own header comment), so this is
what "the system's sufficiency prediction" means for this benchmark's
sufficiency_classification task. If the frontend's heuristic changes, port
the change here too, or this scorer silently drifts from the real product.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Pattern, Tuple

from ..orchestrator_client import AnalyzeResult
from .base import CaseRecord, ScoreResult

MIN_USEFUL_LENGTH = 120


@dataclass
class _SectionCheck:
    label: str
    headings: List[Pattern[str]]
    content: List[Pattern[str]]


_REQUIRED_SECTIONS: List[_SectionCheck] = [
    _SectionCheck(
        label="Vital Signs",
        headings=[
            re.compile(r"\bvital\s*signs?\b", re.I),
            re.compile(r"\bvitals\b", re.I),
            re.compile(r"\bV/S\b"),
        ],
        content=[
            re.compile(r"\bBP\b[\s:]*\d{2,3}\s*/\s*\d{2,3}", re.I),
            re.compile(r"\bblood\s+pressure\b[\s:]*\d{2,3}\s*/\s*\d{2,3}", re.I),
            re.compile(r"\b(HR|heart\s+rate)\b[\s:]*\d{2,3}", re.I),
            re.compile(r"\b(RR|respiratory\s+rate)\b[\s:]*\d{1,2}", re.I),
            re.compile(r"\b(temp(erature)?|T)\b[\s:]*\d{2,3}(\.\d)?\s*°?\s*[CF]", re.I),
            re.compile(r"\bSpO2?\b[\s:]*\d{2,3}\s*%", re.I),
        ],
    ),
    _SectionCheck(
        label="Physical Examination",
        headings=[
            re.compile(r"\bphysical\s+exam(ination)?\b", re.I),
            re.compile(r"\bexam(ination)?\b\s*:", re.I),
            re.compile(r"\bP/?E\b\s*:"),
            re.compile(r"\bon\s+examination\b", re.I),
        ],
        content=[
            re.compile(r"\bauscultation\b", re.I),
            re.compile(r"\bpalpation\b", re.I),
            re.compile(r"\bpercussion\b", re.I),
            re.compile(r"\bbreath\s+sounds\b", re.I),
        ],
    ),
    _SectionCheck(
        label="Labs / ECG",
        headings=[
            re.compile(r"\blab(oratory)?\s*(results?|findings?|data)?\b", re.I),
            re.compile(r"\bECG\b"),
            re.compile(r"\bEKG\b"),
            re.compile(r"\bimaging\b", re.I),
            re.compile(r"\binvestigations?\b", re.I),
        ],
        content=[
            re.compile(r"\bWBC\b[\s:]*\d", re.I),
            re.compile(r"\bCRP\b[\s:]*\d", re.I),
            re.compile(r"\bESR\b[\s:]*\d", re.I),
            re.compile(r"\btroponin\b", re.I),
            re.compile(r"\bX-?ray\b", re.I),
            re.compile(r"\bST\s+elevation\b", re.I),
        ],
    ),
]


def _section_present(text: str, section: _SectionCheck) -> bool:
    return any(p.search(text) for p in section.headings) or any(p.search(text) for p in section.content)


def check_sufficiency(text: str) -> Tuple[bool, List[str]]:
    trimmed = text.strip()
    if len(trimmed) < MIN_USEFUL_LENGTH:
        return False, [s.label for s in _REQUIRED_SECTIONS]
    missing = [s.label for s in _REQUIRED_SECTIONS if not _section_present(trimmed, s)]
    return len(missing) == 0, missing


class SufficiencyScorer:
    name = "sufficiency_classification"

    def applies_to(self, case: CaseRecord) -> bool:
        return case.eval_targets.sufficiency_classification

    async def score(self, case: CaseRecord, output: AnalyzeResult) -> List[ScoreResult]:
        predicted, missing = check_sufficiency(case.input.text or "")
        golden = case.sufficiency.sufficient
        return [
            ScoreResult(
                metric="sufficiency_match",
                value=predicted == golden,
                detail=f"predicted={predicted} golden={golden} missing={missing}",
            )
        ]
