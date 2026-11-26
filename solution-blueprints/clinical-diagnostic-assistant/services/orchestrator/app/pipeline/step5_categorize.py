# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Step 5 – Entity Categorization

Sends canonical entities (non-negated) to the LLM for classification into:
symptoms / diseases / findings / procedures / other. Entities the LLM judges
clinically irrelevant (common non-clinical words with no diagnostic value) are
dropped from the response entirely rather than assigned to any of the above.

Negated entities are excluded from LLM input and placed in 'other' automatically.
"""

from __future__ import annotations

import logging
from typing import List

from app.clients.llm_client import LLMClient
from app.prompts import categorization as cat_prompt
from app.schemas import CategorizedEntities, NormalizedEntity

logger = logging.getLogger(__name__)

_VALID_KEYS = {"symptoms", "diseases", "findings", "procedures", "other"}
_IRRELEVANT_KEY = "irrelevant"


def _make_empty() -> CategorizedEntities:
    return CategorizedEntities()


async def categorize_entities(
    entities: List[NormalizedEntity],
    client: LLMClient,
) -> CategorizedEntities:
    if not entities:
        return _make_empty()

    positive = [e for e in entities if not e.negated]
    negated_names = [e.canonical for e in entities if e.negated]

    if not positive:
        return CategorizedEntities(other=negated_names)

    entity_names = [e.canonical for e in positive]
    messages = cat_prompt.build_messages(entity_names)

    # The LLM must emit one JSON entry per entity across 5 buckets, so the
    # token budget must scale with entity count -- a flat 1024 truncates the
    # response mid-array for notes with ~120+ extracted entities, producing
    # invalid JSON and collapsing the whole categorization to empty. Floored above the orchestrator's global default (2048) for
    # small notes; capped at 4096 to bound cost/latency for pathological cases.
    max_tokens = max(2048, min(4096, len(positive) * 24))

    try:
        raw = await client.chat_json(messages, temperature=0.0, max_tokens=max_tokens, trace_name="step5_categorize")
    except ValueError as exc:
        # LLM returned unparseable JSON – fall back to 'other' for all
        logger.error("[Categorize] LLM parse error: %s", exc)
        return CategorizedEntities(other=entity_names + negated_names)

    # Validate and sanitise the returned structure
    result = _make_empty()
    for key in _VALID_KEYS:
        if key in raw and isinstance(raw[key], list):
            setattr(result, key, [str(v) for v in raw[key]])

    # Entities the LLM judged clinically irrelevant (e.g. common non-clinical words) are
    # excluded from the response entirely — never assigned onto `result`, never shown to
    # the end customer. Kept separate from `other`, which is reserved for real clinical
    # entities (comorbidities, risk factors, etc.) that just don't fit the first four buckets.
    irrelevant_raw = raw.get(_IRRELEVANT_KEY, [])
    irrelevant = {str(v) for v in irrelevant_raw} if isinstance(irrelevant_raw, list) else set()
    if irrelevant:
        logger.info("[Categorize] %d entities marked irrelevant and excluded: %s", len(irrelevant), sorted(irrelevant))

    # Any entity the LLM silently dropped (neither categorized nor marked irrelevant) goes
    # into 'other' — a safety net for LLM mistakes, not for intentional exclusions.
    accounted = {item for key in _VALID_KEYS for item in getattr(result, key)} | irrelevant
    dropped = [name for name in entity_names if name not in accounted]
    if dropped:
        logger.warning("[Categorize] LLM dropped %d entities, placing in 'other': %s", len(dropped), dropped)
        result.other.extend(dropped)

    # Append negated names to other
    result.other.extend(negated_names)

    logger.info(
        "[Categorize] symptoms=%d diseases=%d findings=%d procedures=%d other=%d",
        len(result.symptoms),
        len(result.diseases),
        len(result.findings),
        len(result.procedures),
        len(result.other),
    )
    return result
