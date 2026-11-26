# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Step 6 – Graph Context

Resolves CUIs for step 5's categorized entities (symptoms, diseases, findings,
procedures, and other) against the step-4 NormalizedEntity list (same
case-insensitive name-match pattern step12_diagnosis_coding.py uses), then queries
Neo4j for their 2-hop neighborhood. The result is a flat list of hints fed into step 7
(candidates) and step 8 (reasoning) as extra prompt context — never auto-included as
guaranteed candidates. The LLM decides relevance, the same way it already weighs plain
symptom/finding text.

Graceful degradation: a None client (GRAPH_ENABLED=false) or any query failure yields an
empty hint list — step 7/8 behave exactly as if this stage didn't run. No analysis
request may fail because of Neo4j.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import List, Optional

from app.clients.neo4j_client import Neo4jClient
from app.config import settings
from app.schemas import CategorizedEntities, NormalizedEntity
from app.utils.text import normalize_for_comparison as _name_key

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class GraphHint:
    source_name: str
    related_name: str
    relationship_type: str


async def build_graph_context(
    categorized: CategorizedEntities,
    normalized: List[NormalizedEntity],
    client: Optional[Neo4jClient],
    max_hints: Optional[int] = None,
) -> List[GraphHint]:
    if client is None:
        return []

    if max_hints is None:
        max_hints = settings.kg_traversal_max_hints

    # `other` holds real clinical entities that don't fit the first four
    # buckets (comorbidities, risk factors, etc. -- see step5's docstring),
    # not junk to discard. Any of them with a resolvable CUI can contribute
    # graph hints just as legitimately as a categorized symptom/disease/
    # finding/procedure can.
    candidate_names = (
        categorized.symptoms + categorized.diseases + categorized.findings + categorized.procedures + categorized.other
    )
    if not candidate_names:
        return []

    cui_by_key = {_name_key(n.canonical): (n.canonical, n.cui) for n in normalized if n.cui}
    name_by_cui = {}
    cuis: List[str] = []
    for name in candidate_names:
        entry = cui_by_key.get(_name_key(name))
        if entry:
            canonical, cui = entry
            name_by_cui[cui] = canonical
            cuis.append(cui)

    if not cuis:
        return []

    try:
        neighbors_by_cui = await client.neighbors_2hop(cuis)
    except Exception as exc:
        logger.warning("[GraphContext] Neo4j query failed, continuing without graph hints: %s", exc)
        return []

    hints: List[GraphHint] = []
    for cui, neighbors in neighbors_by_cui.items():
        source_name = name_by_cui[cui]
        for neighbor in neighbors:
            hints.append(
                GraphHint(
                    source_name=source_name, related_name=neighbor.name, relationship_type=neighbor.relationship_type
                )
            )

    if len(hints) > max_hints:
        logger.warning(
            "[GraphContext] %d hints exceeded KG_TRAVERSAL_MAX_HINTS=%d — truncating.", len(hints), max_hints
        )
        hints = hints[:max_hints]

    logger.info("[GraphContext] %d graph hints from %d entity CUIs", len(hints), len(cuis))
    return hints
