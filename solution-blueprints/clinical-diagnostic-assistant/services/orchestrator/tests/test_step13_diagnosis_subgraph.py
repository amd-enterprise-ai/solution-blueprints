# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from unittest.mock import AsyncMock

import pytest


def _entity(canonical, cui):
    from app.schemas import NormalizedEntity

    return NormalizedEntity(canonical=canonical, label="x", variants=[canonical], mention_count=1, cui=cui)


@pytest.mark.asyncio
async def test_attach_supporting_subgraphs_builds_layer1_and_layer2():
    from app.clients.neo4j_client import Neighbor
    from app.pipeline.step13_diagnosis_subgraph import attach_supporting_subgraphs
    from app.schemas import Diagnosis, DiagnosisSubgraphEdge

    diagnosis = Diagnosis(name="Pneumonia", confidence=0.8, evidence=[], cui="C1")

    client = AsyncMock()
    client.concepts_exist.return_value = {"C1"}
    client.neighbors_2hop.return_value = {
        "C1": [Neighbor(cui="L1A", name="layer1-a", relationship_type="ASSOCIATED_WITH", hops=1)]
    }
    client.neighbors_1hop.return_value = {
        "L1A": [Neighbor(cui="L2A", name="layer2-a", relationship_type="IS_A", hops=1)]
    }

    result = await attach_supporting_subgraphs([diagnosis], [], client)

    subgraph = result[0].supporting_subgraph
    assert subgraph.in_graph is True
    # layer1_nodes includes the diagnosis's own node -- every layer1_edge's source_cui
    # is d.cui, so it must resolve to an actual node for the frontend force-graph.
    assert {n.cui for n in subgraph.layer1_nodes} == {"C1", "L1A"}
    assert subgraph.layer1_edges == [
        DiagnosisSubgraphEdge(source_cui="C1", target_cui="L1A", relationship_type="ASSOCIATED_WITH")
    ]
    assert {n.cui for n in subgraph.layer2_nodes} == {"L2A"}
    assert subgraph.layer2_edges == [
        DiagnosisSubgraphEdge(source_cui="L1A", target_cui="L2A", relationship_type="IS_A")
    ]


@pytest.mark.asyncio
async def test_attach_supporting_subgraphs_layer2_excludes_existing_layer1_nodes():
    # A layer-1 node's own neighbors can loop back to other layer-1 nodes or the
    # diagnosis itself -- those must never be re-shown as layer 2.
    from app.clients.neo4j_client import Neighbor
    from app.pipeline.step13_diagnosis_subgraph import attach_supporting_subgraphs
    from app.schemas import Diagnosis

    diagnosis = Diagnosis(name="Pneumonia", confidence=0.8, evidence=[], cui="C1")

    client = AsyncMock()
    client.concepts_exist.return_value = {"C1"}
    client.neighbors_2hop.return_value = {
        "C1": [
            Neighbor(cui="L1A", name="layer1-a", relationship_type="ASSOCIATED_WITH", hops=1),
            Neighbor(cui="L1B", name="layer1-b", relationship_type="DUE_TO", hops=1),
        ]
    }
    client.neighbors_1hop.return_value = {
        "L1A": [
            Neighbor(cui="L1B", name="layer1-b", relationship_type="ASSOCIATED_WITH", hops=1),
            Neighbor(cui="C1", name="Pneumonia", relationship_type="ASSOCIATED_WITH", hops=1),
            Neighbor(cui="L2A", name="layer2-a", relationship_type="IS_A", hops=1),
        ],
        "L1B": [],
    }

    result = await attach_supporting_subgraphs([diagnosis], [], client)

    subgraph = result[0].supporting_subgraph
    assert {n.cui for n in subgraph.layer2_nodes} == {"L2A"}


@pytest.mark.asyncio
async def test_attach_supporting_subgraphs_layer2_node_with_two_parents_gets_one_node_two_edges():
    from app.clients.neo4j_client import Neighbor
    from app.pipeline.step13_diagnosis_subgraph import attach_supporting_subgraphs
    from app.schemas import Diagnosis

    diagnosis = Diagnosis(name="Pneumonia", confidence=0.8, evidence=[], cui="C1")

    client = AsyncMock()
    client.concepts_exist.return_value = {"C1"}
    client.neighbors_2hop.return_value = {
        "C1": [
            Neighbor(cui="L1A", name="layer1-a", relationship_type="ASSOCIATED_WITH", hops=1),
            Neighbor(cui="L1B", name="layer1-b", relationship_type="DUE_TO", hops=1),
        ]
    }
    client.neighbors_1hop.return_value = {
        "L1A": [Neighbor(cui="L2A", name="shared", relationship_type="IS_A", hops=1)],
        "L1B": [Neighbor(cui="L2A", name="shared", relationship_type="ASSOCIATED_WITH", hops=1)],
    }

    result = await attach_supporting_subgraphs([diagnosis], [], client)

    subgraph = result[0].supporting_subgraph
    assert [n.cui for n in subgraph.layer2_nodes] == ["L2A"]
    assert len(subgraph.layer2_edges) == 2
    assert {(e.source_cui, e.relationship_type) for e in subgraph.layer2_edges} == {
        ("L1A", "IS_A"),
        ("L1B", "ASSOCIATED_WITH"),
    }


@pytest.mark.asyncio
async def test_attach_supporting_subgraphs_caps_layer2_at_150_total_nodes():
    from app.clients.neo4j_client import Neighbor
    from app.pipeline.step13_diagnosis_subgraph import attach_supporting_subgraphs
    from app.schemas import Diagnosis

    diagnosis = Diagnosis(name="Pneumonia", confidence=0.8, evidence=[], cui="C1")

    # 10 layer-1 neighbors (never trimmed) + 200 layer-2 candidates via a single layer-1
    # parent -- far more than the remaining budget. layer1_nodes ends up with 11 entries
    # (10 neighbors + the diagnosis's own node), so the budget is 150 - 11 = 139.
    layer1 = [Neighbor(cui=f"L1_{i}", name=f"l1-{i}", relationship_type="IS_A", hops=1) for i in range(10)]
    layer2_raw = [Neighbor(cui=f"L2_{i}", name=f"l2-{i}", relationship_type="IS_A", hops=1) for i in range(200)]

    client = AsyncMock()
    client.concepts_exist.return_value = {"C1"}
    client.neighbors_2hop.return_value = {"C1": layer1}
    client.neighbors_1hop.return_value = {"L1_0": layer2_raw}

    result = await attach_supporting_subgraphs([diagnosis], [], client)

    subgraph = result[0].supporting_subgraph
    assert len(subgraph.layer1_nodes) == 11  # 10 neighbors + the diagnosis itself
    assert len(subgraph.layer2_nodes) == 139
    # Layer 2 uses the bounded 1-hop query, with the per-node cap pushed into Cypher.
    assert client.neighbors_1hop.await_args.kwargs["limit_per_cui"] == 150


@pytest.mark.asyncio
async def test_attach_supporting_subgraphs_note_grounded_true_when_layer1_overlaps_note():
    from app.clients.neo4j_client import Neighbor
    from app.pipeline.step13_diagnosis_subgraph import attach_supporting_subgraphs
    from app.schemas import Diagnosis

    diagnosis = Diagnosis(name="Pneumonia", confidence=0.8, evidence=["cough"], cui="C1")
    normalized = [_entity("cough", "C2")]

    client = AsyncMock()
    client.concepts_exist.return_value = {"C1"}
    client.neighbors_2hop.return_value = {
        "C1": [Neighbor(cui="C2", name="cough", relationship_type="ASSOCIATED_WITH", hops=1)]
    }
    client.neighbors_1hop.return_value = {"C2": []}

    result = await attach_supporting_subgraphs([diagnosis], normalized, client)

    assert result[0].supporting_subgraph.note_grounded is True


@pytest.mark.asyncio
async def test_attach_supporting_subgraphs_note_grounded_true_for_2hop_only_overlap():
    # note_grounded must be checked against the FULL 2-hop neighbor list, not just
    # layer1 -- a note-corroborating neighbor reachable only via a 2-hop path (never a
    # direct 1-hop relationship) must still count; grounding does not distinguish 1-hop
    # from 2-hop neighbors.
    from app.clients.neo4j_client import Neighbor
    from app.pipeline.step13_diagnosis_subgraph import attach_supporting_subgraphs
    from app.schemas import Diagnosis

    diagnosis = Diagnosis(name="Pneumonia", confidence=0.8, evidence=["fatigue"], cui="C1")
    normalized = [_entity("fatigue", "C99")]

    client = AsyncMock()
    client.concepts_exist.return_value = {"C1"}
    client.neighbors_2hop.return_value = {
        "C1": [
            Neighbor(cui="L1A", name="layer1-a", relationship_type="ASSOCIATED_WITH", hops=1),
            Neighbor(cui="C99", name="fatigue", relationship_type="ASSOCIATED_WITH", hops=2),
        ]
    }
    client.neighbors_1hop.return_value = {"L1A": []}

    result = await attach_supporting_subgraphs([diagnosis], normalized, client)

    subgraph = result[0].supporting_subgraph
    assert subgraph.note_grounded is True
    # The 2-hop match itself is not part of layer1 or layer2 -- it only affects the
    # hidden grounding signal, matching the design's "never rendered" requirement.
    assert {n.cui for n in subgraph.layer1_nodes} == {"C1", "L1A"}
    assert subgraph.layer2_nodes == []


@pytest.mark.asyncio
async def test_attach_supporting_subgraphs_note_grounded_false_when_no_overlap():
    from app.clients.neo4j_client import Neighbor
    from app.pipeline.step13_diagnosis_subgraph import attach_supporting_subgraphs
    from app.schemas import Diagnosis

    diagnosis = Diagnosis(name="Lyme Disease", confidence=0.8, evidence=[], cui="C1")

    client = AsyncMock()
    client.concepts_exist.return_value = {"C1"}
    client.neighbors_2hop.return_value = {
        "C1": [Neighbor(cui="C2", name="Borrelia burgdorferi", relationship_type="CAUSATIVE_AGENT", hops=1)]
    }
    client.neighbors_1hop.return_value = {"C2": []}

    result = await attach_supporting_subgraphs([diagnosis], [], client)

    assert result[0].supporting_subgraph.note_grounded is False


@pytest.mark.asyncio
async def test_attach_supporting_subgraphs_not_in_graph():
    from app.pipeline.step13_diagnosis_subgraph import attach_supporting_subgraphs
    from app.schemas import Diagnosis

    diagnosis = Diagnosis(name="Rare Disease", confidence=0.5, evidence=[], cui="C404")

    client = AsyncMock()
    client.concepts_exist.return_value = set()
    client.neighbors_2hop.return_value = {"C404": []}

    result = await attach_supporting_subgraphs([diagnosis], [], client)

    subgraph = result[0].supporting_subgraph
    assert subgraph.in_graph is False
    assert subgraph.layer1_nodes == []
    assert subgraph.layer2_nodes == []


@pytest.mark.asyncio
async def test_attach_supporting_subgraphs_skips_uncoded_diagnoses():
    from app.pipeline.step13_diagnosis_subgraph import attach_supporting_subgraphs
    from app.schemas import Diagnosis

    diagnosis = Diagnosis(name="Unknown", confidence=0.3, evidence=[], cui=None)

    client = AsyncMock()

    result = await attach_supporting_subgraphs([diagnosis], [], client)

    assert result[0].supporting_subgraph is None
    client.neighbors_2hop.assert_not_awaited()
    client.neighbors_1hop.assert_not_awaited()
    client.concepts_exist.assert_not_awaited()


@pytest.mark.asyncio
async def test_attach_supporting_subgraphs_client_none_leaves_none():
    from app.pipeline.step13_diagnosis_subgraph import attach_supporting_subgraphs
    from app.schemas import Diagnosis

    diagnosis = Diagnosis(name="Pneumonia", confidence=0.8, evidence=[], cui="C1")

    result = await attach_supporting_subgraphs([diagnosis], [], None)

    assert result[0].supporting_subgraph is None


@pytest.mark.asyncio
async def test_attach_supporting_subgraphs_swallows_query_errors():
    from app.pipeline.step13_diagnosis_subgraph import attach_supporting_subgraphs
    from app.schemas import Diagnosis

    diagnosis = Diagnosis(name="Pneumonia", confidence=0.8, evidence=[], cui="C1")

    client = AsyncMock()
    client.neighbors_2hop.side_effect = ConnectionError("neo4j unreachable")

    result = await attach_supporting_subgraphs([diagnosis], [], client)

    assert result[0].supporting_subgraph is None


@pytest.mark.asyncio
async def test_attach_supporting_subgraphs_layer2_query_failure_leaves_layer1_intact():
    from app.clients.neo4j_client import Neighbor
    from app.pipeline.step13_diagnosis_subgraph import attach_supporting_subgraphs
    from app.schemas import Diagnosis

    diagnosis = Diagnosis(name="Pneumonia", confidence=0.8, evidence=[], cui="C1")

    client = AsyncMock()
    client.concepts_exist.return_value = {"C1"}
    client.neighbors_2hop.return_value = {
        "C1": [Neighbor(cui="L1A", name="layer1-a", relationship_type="ASSOCIATED_WITH", hops=1)]
    }
    client.neighbors_1hop.side_effect = ConnectionError("neo4j unreachable")

    result = await attach_supporting_subgraphs([diagnosis], [], client)

    subgraph = result[0].supporting_subgraph
    assert subgraph is not None
    assert {n.cui for n in subgraph.layer1_nodes} == {"C1", "L1A"}
    assert subgraph.layer2_nodes == []
