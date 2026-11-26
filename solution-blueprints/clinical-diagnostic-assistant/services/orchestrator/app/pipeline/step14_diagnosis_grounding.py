# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Step 14 – Diagnosis Grounding

Runs last, after step 13 (diagnosis subgraph). Applies a small, boost-only confidence
adjustment to diagnoses with genuine note-corroborated graph support: a diagnosis whose
supporting_subgraph is in_graph AND note_grounded gets its confidence increased by
`boost`, clamped to 1.0.

Every other case -- supporting_subgraph is None, in_graph=False, or in_graph=True with
note_grounded=False -- is left completely untouched, never penalized. note_grounded is
step13's own internal signal (true when at least one of the diagnosis's direct graph
neighbors is also an entity this note's own extraction pipeline independently found) --
it deliberately ignores layer1_edges/layer2_edges (the always-populated visualization
data), since a diagnosis's concept merely having neighbors elsewhere in SNOMED isn't
evidence this specific note corroborates it.

No I/O here (this only reads what step 13 already computed), so there's no failure mode
to gracefully degrade from -- unlike steps 6/13, a bug in this module is a real bug, not
a dependency failure, and should surface normally rather than being swallowed.
"""

from __future__ import annotations

import logging
from typing import List, Optional

from app.config import settings
from app.schemas import Diagnosis

logger = logging.getLogger(__name__)


def _is_grounded(d: Diagnosis) -> bool:
    subgraph = d.supporting_subgraph
    return bool(subgraph and subgraph.in_graph and subgraph.note_grounded)


def apply_graph_grounding(diagnoses: List[Diagnosis], boost: Optional[float] = None) -> List[Diagnosis]:
    if not diagnoses:
        return []

    if boost is None:
        boost = settings.diagnosis_grounding_boost

    for d in diagnoses:
        if _is_grounded(d):
            old = d.confidence
            d.confidence = min(1.0, old + boost)
            logger.info(
                "[Grounding] %s: %.2f → %.2f (%+.2f) | layer1=%d",
                d.name,
                old,
                d.confidence,
                d.confidence - old,
                len(d.supporting_subgraph.layer1_nodes),
            )

    return sorted(diagnoses, key=lambda d: d.confidence, reverse=True)
