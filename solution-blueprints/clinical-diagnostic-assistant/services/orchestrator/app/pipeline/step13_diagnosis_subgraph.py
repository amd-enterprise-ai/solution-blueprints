# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Step 13 – Diagnosis Subgraph

Runs after step 12 (diagnosis coding) and before step 14 (diagnosis grounding, which
consumes this stage's output). For each diagnosis with a cui, builds a layered view of
its Neo4j neighborhood: layer 1 is every concept directly (1 hop) connected to the
diagnosis, unfiltered; layer 2 is each layer-1 concept's own direct neighbors. This
mirrors a plain `MATCH (n)-[r]-(connected)` traversal repeated one level deeper, not a
note-entity-filtered subset -- the whole point is to show the diagnosis's real graph
neighborhood, not just the parts that happen to overlap with this note's own extracted
entities.

`note_grounded` is a separate, internal-only boolean: true when at least one layer-1
neighbor is also something this note's own entity extraction independently found. It
exists purely to drive step14_diagnosis_grounding.py's confidence boost -- it is never
rendered by the frontend, unlike layer1/layer2 which are.

in_graph=False means the diagnosis's cui isn't a node in our curated graph at all.
Diagnoses with no cui, or when the graph is disabled/unreachable, get
supporting_subgraph=None -- no analysis request may fail because of this stage.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Dict, List, Optional, Tuple

from app.clients.neo4j_client import Neighbor, Neo4jClient
from app.schemas import Diagnosis, DiagnosisSubgraph, DiagnosisSubgraphEdge, DiagnosisSubgraphNode, NormalizedEntity

logger = logging.getLogger(__name__)

# Safety cap on total nodes (diagnosis + layer1 + layer2) -- without one, a
# well-connected concept in the curated graph (up to 75,000 concepts, 9 relationship
# types) could produce an unreadably dense, browser-freezing force-graph. Layer 1 is
# never trimmed; only layer 2 is capped to fit the remaining budget.
MAX_TOTAL_NODES = 150


async def attach_supporting_subgraphs(
    diagnoses: List[Diagnosis],
    normalized: List[NormalizedEntity],
    client: Optional[Neo4jClient],
) -> List[Diagnosis]:
    if not diagnoses or client is None:
        return diagnoses

    coded = [d for d in diagnoses if d.cui]
    if not coded:
        return diagnoses

    entity_cuis = {n.cui for n in normalized if n.cui}
    coded_cuis = [d.cui for d in coded]

    try:
        # Independent round-trips over the same CUI list -- run concurrently rather than
        # paying two sequential Neo4j latencies, matching step12_diagnosis_coding.py's
        # own asyncio.gather use for its concurrent MedCAT lookups.
        existing_cuis, neighbors_by_cui = await asyncio.gather(
            client.concepts_exist(coded_cuis),
            client.neighbors_2hop(coded_cuis),
        )
    except Exception as exc:
        logger.warning("[DiagnosisSubgraph] Neo4j query failed, leaving supporting_subgraph unset: %s", exc)
        return diagnoses

    layer1_by_diagnosis: Dict[str, List[Neighbor]] = {}
    for d in coded:
        if d.cui not in existing_cuis:
            d.supporting_subgraph = DiagnosisSubgraph(in_graph=False)
            continue
        layer1_by_diagnosis[d.cui] = [n for n in neighbors_by_cui.get(d.cui, []) if n.hops == 1]

    # Layer 2: each layer-1 node's own direct neighbors -- one additional round-trip
    # covering every diagnosis's layer-1 cuis at once, not one per diagnosis or per node.
    all_layer1_cuis = list({n.cui for neighbors in layer1_by_diagnosis.values() for n in neighbors})
    layer1_own_neighbors: Dict[str, List[Neighbor]] = {}
    if all_layer1_cuis:
        try:
            # 1-hop only, capped in Cypher: a layer-1 node can never contribute more than
            # MAX_TOTAL_NODES layer-2 nodes to any diagnosis, so fetching more is waste.
            layer1_own_neighbors = await client.neighbors_1hop(all_layer1_cuis, limit_per_cui=MAX_TOTAL_NODES)
        except Exception as exc:
            logger.warning("[DiagnosisSubgraph] Neo4j layer-2 query failed, layer 2 left empty: %s", exc)

    for d in coded:
        if d.cui not in layer1_by_diagnosis:
            continue  # already handled above (not in graph)

        layer1_neighbors = layer1_by_diagnosis[d.cui]
        # Checked against the FULL 2-hop neighbor list (not just layer1_neighbors): a
        # note-corroborating neighbor reachable only via a 2-hop path still counts. The
        # 1-hop (layer1) / 2-hop (layer2) split exists for visualization purposes only.
        note_grounded = any(n.cui in entity_cuis for n in neighbors_by_cui.get(d.cui, []))

        # A neighbor can be connected via more than one relationship type (e.g. both
        # associated_with and due_to) -- each is a distinct, meaningful edge, but must
        # not produce duplicate nodes for the same cui (a graph renderer keys nodes by id).
        seen_cuis = {d.cui}
        layer1_nodes = [DiagnosisSubgraphNode(cui=d.cui, name=d.name)]
        for n in layer1_neighbors:
            if n.cui not in seen_cuis:
                layer1_nodes.append(DiagnosisSubgraphNode(cui=n.cui, name=n.name))
                seen_cuis.add(n.cui)
        layer1_edges = [
            DiagnosisSubgraphEdge(source_cui=d.cui, target_cui=n.cui, relationship_type=n.relationship_type)
            for n in layer1_neighbors
        ]

        # Layer 2 candidates: each layer-1 node's own neighbors, excluding the diagnosis
        # and anything already in layer 1 -- a concept never appears in two layers at once.
        layer2_candidates: List[Tuple[str, Neighbor]] = [
            (l1.cui, n)
            for l1 in layer1_neighbors
            for n in layer1_own_neighbors.get(l1.cui, [])
            if n.hops == 1 and n.cui not in seen_cuis
        ]

        # layer1_nodes already includes the diagnosis itself, so no separate "-1" here.
        remaining_budget = max(MAX_TOTAL_NODES - len(layer1_nodes), 0)
        layer2_nodes: List[DiagnosisSubgraphNode] = []
        layer2_edges = []
        layer2_seen: set = set()
        for parent_cui, n in layer2_candidates:
            if n.cui not in layer2_seen:
                if len(layer2_nodes) >= remaining_budget:
                    continue
                layer2_nodes.append(DiagnosisSubgraphNode(cui=n.cui, name=n.name))
                layer2_seen.add(n.cui)
            layer2_edges.append(
                DiagnosisSubgraphEdge(source_cui=parent_cui, target_cui=n.cui, relationship_type=n.relationship_type)
            )

        d.supporting_subgraph = DiagnosisSubgraph(
            in_graph=True,
            layer1_nodes=layer1_nodes,
            layer1_edges=layer1_edges,
            layer2_nodes=layer2_nodes,
            layer2_edges=layer2_edges,
            note_grounded=note_grounded,
        )

    with_layer1 = sum(1 for d in coded if d.supporting_subgraph and d.supporting_subgraph.layer1_edges)
    logger.info("[DiagnosisSubgraph] %d/%d coded diagnoses have direct graph connectivity", with_layer1, len(coded))
    return diagnoses
