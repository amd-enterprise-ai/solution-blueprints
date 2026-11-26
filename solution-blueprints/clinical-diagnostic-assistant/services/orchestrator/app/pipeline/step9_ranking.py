# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Step 9 – Ranking & Structuring

  1. Clamp confidence to [0, 1].
  2. Sort diagnoses by confidence descending.

Confidence-floor filtering does NOT happen here — see step11_diagnosis_filter.py, which
runs after step 10's consistency check. Filtering before step 10 would mean a diagnosis
step 10 would otherwise raise above the floor (a legitimate "missed supporting evidence"
rescue) never reaches step 10's evaluation at all — it would already be gone.
"""

from __future__ import annotations

import logging
from typing import List

from app.schemas import Diagnosis

logger = logging.getLogger(__name__)


def rank_diagnoses(diagnoses: List[Diagnosis]) -> List[Diagnosis]:
    if not diagnoses:
        return []

    # Clamp
    for d in diagnoses:
        d.confidence = max(0.0, min(1.0, d.confidence))

    # Sort
    ranked = sorted(diagnoses, key=lambda d: d.confidence, reverse=True)

    logger.info(
        "[Ranking] Diagnoses after clamp/sort: %s",
        [(d.name, round(d.confidence, 2)) for d in ranked],
    )
    return ranked
