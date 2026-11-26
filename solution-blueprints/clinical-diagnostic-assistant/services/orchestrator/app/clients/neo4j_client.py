# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Thin async wrapper around the Neo4j driver — mirrors the shape of MedCATClient/
NERClient/etc. in this same package. One capability: given a set of CUIs, find every
other concept reachable within 2 hops (any of the 6 relationship types populated by
services/kg-populate, either direction).

Query note: this returns one relationship_type per (start_cui, related_cui) pair — the
type observed along the shortest path found, not a fully faithful multi-edge path for
2-hop matches. That's a deliberate simplification: both consumers (step6_graph_context's
LLM hints, step13_diagnosis_subgraph's supporting subgraph) only need "these concepts are
connected, roughly how", not an exhaustive path enumeration. The unit tests for this module
run against a mocked driver, so they do not exercise the Cypher against a live graph.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Dict, List, Optional, Set

from neo4j import AsyncGraphDatabase

logger = logging.getLogger(__name__)

_CONCEPT_QUERY = """
MATCH (c:Concept {cui: $cui})
RETURN c.cui AS cui, c.preferred_name AS preferred_name, c.synonyms AS synonyms
"""

_QUERY = """
UNWIND $cuis AS start_cui
MATCH (start:Concept {cui: start_cui})
CALL {
    WITH start
    MATCH (start)-[r]-(neighbor:Concept)
    WHERE neighbor.cui <> start.cui
    RETURN neighbor, type(r) AS rel_type, 1 AS hop
    UNION
    WITH start
    MATCH (start)-[]-(:Concept)-[r]-(neighbor:Concept)
    WHERE neighbor.cui <> start.cui
    RETURN neighbor, type(r) AS rel_type, 2 AS hop
}
WITH start, neighbor, rel_type, min(hop) AS hop
RETURN start.cui AS start_cui, neighbor.cui AS related_cui, neighbor.preferred_name AS related_name,
       rel_type AS relationship_type, hop
"""

# Direct neighbors only, capped per start concept. Used for step 13's layer 2, which only
# keeps 1-hop neighbors of the layer-1 concepts, so a 2-hop expansion (unbounded on hub
# concepts) is never needed there. The LIMIT sits inside the correlated subquery, so it
# applies per start concept.
_QUERY_1HOP = """
UNWIND $cuis AS start_cui
MATCH (start:Concept {cui: start_cui})
CALL {
    WITH start
    MATCH (start)-[r]-(neighbor:Concept)
    WHERE neighbor.cui <> start.cui
    RETURN DISTINCT neighbor, type(r) AS rel_type
    LIMIT $limit
}
RETURN start.cui AS start_cui, neighbor.cui AS related_cui, neighbor.preferred_name AS related_name,
       rel_type AS relationship_type, 1 AS hop
"""

_EXISTS_QUERY = """
UNWIND $cuis AS cui
MATCH (c:Concept {cui: cui})
RETURN c.cui AS cui
"""


@dataclass(frozen=True)
class Neighbor:
    cui: str
    name: str
    relationship_type: str
    hops: int


@dataclass(frozen=True)
class ConceptInfo:
    cui: str
    preferred_name: str
    synonyms: List[str]


class Neo4jClient:
    def __init__(self, uri: str, username: str, password: str) -> None:
        self._uri = uri
        self._username = username
        self._password = password
        self._driver = None

    def _ensure_driver(self):
        if self._driver is None:
            self._driver = AsyncGraphDatabase.driver(self._uri, auth=(self._username, self._password))
        return self._driver

    async def neighbors_2hop(self, cuis: List[str]) -> Dict[str, List[Neighbor]]:
        return await self._neighbors(_QUERY, cuis)

    async def neighbors_1hop(self, cuis: List[str], limit_per_cui: int) -> Dict[str, List[Neighbor]]:
        """Direct (1-hop) neighbors of each CUI, at most `limit_per_cui` per CUI."""
        return await self._neighbors(_QUERY_1HOP, cuis, limit=max(0, int(limit_per_cui)))

    async def _neighbors(self, query: str, cuis: List[str], **params) -> Dict[str, List[Neighbor]]:
        if not cuis:
            return {}

        driver = self._ensure_driver()
        results: Dict[str, List[Neighbor]] = {cui: [] for cui in cuis}

        async with driver.session() as session:
            records = await session.run(query, cuis=cuis, **params)
            async for record in records:
                results[record["start_cui"]].append(
                    Neighbor(
                        cui=record["related_cui"],
                        name=record["related_name"],
                        relationship_type=record["relationship_type"],
                        hops=record["hop"],
                    )
                )

        return results

    async def concepts_exist(self, cuis: List[str]) -> Set[str]:
        """
        Which of the given CUIs are actually nodes in the curated graph. Needed because
        neighbors_2hop() always returns an entry for every requested CUI (defaulting to
        an empty list), so a missing dict key never distinguishes "not in the graph" from
        "in the graph with no neighbors" -- callers that need that distinction (see
        step13_diagnosis_subgraph.py's in_graph field) must check existence separately.
        """
        if not cuis:
            return set()

        driver = self._ensure_driver()
        found: Set[str] = set()

        async with driver.session() as session:
            records = await session.run(_EXISTS_QUERY, cuis=cuis)
            async for record in records:
                found.add(record["cui"])

        return found

    async def get_concept(self, cui: str) -> Optional[ConceptInfo]:
        driver = self._ensure_driver()

        async with driver.session() as session:
            records = await session.run(_CONCEPT_QUERY, cui=cui)
            record = None
            async for r in records:
                record = r
                break

        if record is None:
            return None

        return ConceptInfo(
            cui=record["cui"],
            preferred_name=record["preferred_name"],
            synonyms=record["synonyms"] or [],
        )

    async def verify_connectivity(self) -> None:
        """Raises if the driver can't establish a connection -- used for the /sys/health
        liveness probe. Doesn't run a query, just checks reachability/auth."""
        driver = self._ensure_driver()
        await driver.verify_connectivity()

    async def close(self) -> None:
        if self._driver is not None:
            await self._driver.close()
            self._driver = None
