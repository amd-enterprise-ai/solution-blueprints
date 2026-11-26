# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Step 11 – Diagnosis Confidence Filter

Drops diagnoses below the confidence floor and re-sorts. Runs once, after step 10's
consistency check — not before — so a diagnosis step 10 pushes toward zero is actually
caught, and a diagnosis step 10 would otherwise rescue isn't excluded before it gets the
chance.
"""

from __future__ import annotations

import logging
from typing import List

from app.config import settings
from app.schemas import Diagnosis

logger = logging.getLogger(__name__)


def filter_low_confidence(diagnoses: List[Diagnosis]) -> List[Diagnosis]:
    if not diagnoses:
        return []

    min_conf = settings.diagnosis_min_confidence
    filtered = [d for d in diagnoses if d.confidence >= min_conf]

    if len(filtered) < len(diagnoses):
        dropped = [d.name for d in diagnoses if d.confidence < min_conf]
        logger.info(
            "[Filter] Dropped %d low-confidence diagnoses (threshold=%.2f): %s", len(dropped), min_conf, dropped
        )

    return sorted(filtered, key=lambda d: d.confidence, reverse=True)
