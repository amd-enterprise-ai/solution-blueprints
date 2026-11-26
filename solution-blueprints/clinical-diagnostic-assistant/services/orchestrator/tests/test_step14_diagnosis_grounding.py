# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import pytest


def _diagnosis(name, confidence, subgraph=None):
    from app.schemas import Diagnosis

    return Diagnosis(name=name, confidence=confidence, evidence=[], supporting_subgraph=subgraph)


def test_grounded_diagnosis_gets_boosted():
    from app.pipeline.step14_diagnosis_grounding import apply_graph_grounding
    from app.schemas import DiagnosisSubgraph, DiagnosisSubgraphNode

    subgraph = DiagnosisSubgraph(
        in_graph=True,
        layer1_nodes=[DiagnosisSubgraphNode(cui="C1", name="Pneumonia")],
        note_grounded=True,
    )
    d = _diagnosis("Pneumonia", 0.6, subgraph)

    result = apply_graph_grounding([d], boost=0.05)

    assert result[0].confidence == pytest.approx(0.65)


def test_boost_clamps_at_one():
    from app.pipeline.step14_diagnosis_grounding import apply_graph_grounding
    from app.schemas import DiagnosisSubgraph, DiagnosisSubgraphNode

    subgraph = DiagnosisSubgraph(
        in_graph=True,
        layer1_nodes=[DiagnosisSubgraphNode(cui="C1", name="Pneumonia")],
        note_grounded=True,
    )
    d = _diagnosis("Pneumonia", 0.98, subgraph)

    result = apply_graph_grounding([d], boost=0.05)

    assert result[0].confidence == 1.0


def test_in_graph_without_note_grounding_is_unchanged():
    # in_graph=True but note_grounded=False -- real graph connectivity exists (and may
    # be fully populated with layer1/layer2 nodes for visualization), but nothing
    # corroborates it against this note's own extracted entities, so no boost.
    from app.pipeline.step14_diagnosis_grounding import apply_graph_grounding
    from app.schemas import DiagnosisSubgraph, DiagnosisSubgraphNode

    subgraph = DiagnosisSubgraph(
        in_graph=True,
        layer1_nodes=[DiagnosisSubgraphNode(cui="C1", name="Rare Disease")],
        note_grounded=False,
    )
    d = _diagnosis("Rare Disease", 0.4, subgraph)

    result = apply_graph_grounding([d], boost=0.05)

    assert result[0].confidence == 0.4


def test_not_in_graph_is_unchanged():
    from app.pipeline.step14_diagnosis_grounding import apply_graph_grounding
    from app.schemas import DiagnosisSubgraph

    subgraph = DiagnosisSubgraph(in_graph=False)
    d = _diagnosis("Unmapped Disease", 0.4, subgraph)

    result = apply_graph_grounding([d], boost=0.05)

    assert result[0].confidence == 0.4


def test_no_subgraph_is_unchanged():
    from app.pipeline.step14_diagnosis_grounding import apply_graph_grounding

    d = _diagnosis("Uncoded", 0.4, None)

    result = apply_graph_grounding([d], boost=0.05)

    assert result[0].confidence == 0.4


def test_grounding_can_flip_ranking_order():
    from app.pipeline.step14_diagnosis_grounding import apply_graph_grounding
    from app.schemas import DiagnosisSubgraph, DiagnosisSubgraphNode

    grounded_subgraph = DiagnosisSubgraph(
        in_graph=True,
        layer1_nodes=[DiagnosisSubgraphNode(cui="C1", name="A")],
        note_grounded=True,
    )
    a = _diagnosis("A", 0.52, grounded_subgraph)  # grounded -> becomes 0.57
    b = _diagnosis("B", 0.55, None)  # ungrounded -> stays 0.55

    result = apply_graph_grounding([a, b], boost=0.05)

    assert [d.name for d in result] == ["A", "B"]
    assert result[0].confidence == pytest.approx(0.57)
    assert result[1].confidence == 0.55


def test_default_boost_reads_from_settings(monkeypatch):
    from app.config import settings
    from app.pipeline.step14_diagnosis_grounding import apply_graph_grounding
    from app.schemas import DiagnosisSubgraph, DiagnosisSubgraphNode

    monkeypatch.setattr(settings, "diagnosis_grounding_boost", 0.2)

    subgraph = DiagnosisSubgraph(
        in_graph=True,
        layer1_nodes=[DiagnosisSubgraphNode(cui="C1", name="Pneumonia")],
        note_grounded=True,
    )
    d = _diagnosis("Pneumonia", 0.5, subgraph)

    result = apply_graph_grounding([d])  # no explicit boost -- reads settings

    assert result[0].confidence == pytest.approx(0.7)


def test_empty_list():
    from app.pipeline.step14_diagnosis_grounding import apply_graph_grounding

    assert apply_graph_grounding([], boost=0.05) == []
