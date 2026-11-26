# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Step 12 – Diagnosis Coding

Attaches a UMLS/SNOMED concept ID (`cui`) to each final diagnosis. Runs after step 11
(confidence filter), enriching its output before step 13 (diagnosis subgraph), step 14
(diagnosis grounding), and the response assembly.

Two-path lookup:
  1. Case-insensitive name match against the already-coded `NormalizedEntity`
     list (cheap, no extra network call — covers diagnoses that are also
     entities explicitly mentioned in the note).
  2. For diagnoses with no match (differentials the LLM inferred but that
     weren't literally extracted from the note), fall back to a direct MedCAT
     lookup on the diagnosis name, run concurrently across all unmatched
     diagnoses.

Skipped entirely when MedCAT is disabled (standard profile, `medcat_client` is None): no entity
carries a code to match against either, so diagnoses are returned uncoded.
"""

from __future__ import annotations

import asyncio
import logging
from typing import List, Optional

from app.clients.medcat_client import MedCATClient
from app.schemas import Diagnosis, NormalizedEntity
from app.utils.text import normalize_for_comparison as _name_key

logger = logging.getLogger(__name__)


async def attach_diagnosis_codes(
    diagnoses: List[Diagnosis],
    normalized: List[NormalizedEntity],
    medcat_client: Optional[MedCATClient],
) -> List[Diagnosis]:
    if not diagnoses or medcat_client is None:
        return diagnoses

    code_by_name = {_name_key(n.canonical): n.cui for n in normalized if n.cui}

    unmatched: List[Diagnosis] = []
    for d in diagnoses:
        code = code_by_name.get(_name_key(d.name))
        if code:
            d.cui = code
        else:
            unmatched.append(d)

    if unmatched:
        results = await asyncio.gather(
            *[medcat_client.process(d.name) for d in unmatched],
            return_exceptions=True,
        )
        for d, result in zip(unmatched, results):
            if isinstance(result, BaseException):
                logger.warning("[DiagnosisCoding] MedCAT lookup failed for %r: %s", d.name, result)
                continue
            # `confidence` isn't reliably populated on RawEntity today (see medcat_client.py /
            # step2_ner.py), so rank by nothing more than "first annotation MedCAT returned"
            # rather than pretending to pick a "best" one.
            match = next((e for e in result if e.cui), None)
            if match:
                d.cui = match.cui

    coded = sum(1 for d in diagnoses if d.cui)
    logger.info(
        "[DiagnosisCoding] %d/%d diagnoses coded (%d via name match)",
        coded,
        len(diagnoses),
        len(diagnoses) - len(unmatched),
    )
    return diagnoses
