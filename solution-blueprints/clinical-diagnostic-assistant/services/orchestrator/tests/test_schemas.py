# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT


def test_diagnosis_defaults_to_no_subgraph():
    from app.schemas import Diagnosis

    d = Diagnosis(name="Pneumonia", confidence=0.8, evidence=["cough"])
    assert d.supporting_subgraph is None


def test_diagnosis_subgraph_round_trip():
    from app.schemas import Diagnosis, DiagnosisSubgraph, DiagnosisSubgraphEdge, DiagnosisSubgraphNode

    subgraph = DiagnosisSubgraph(
        in_graph=True,
        layer1_nodes=[
            DiagnosisSubgraphNode(cui="C1", name="Pneumonia"),
            DiagnosisSubgraphNode(cui="C2", name="Cough"),
        ],
        layer1_edges=[DiagnosisSubgraphEdge(source_cui="C1", target_cui="C2", relationship_type="ASSOCIATED_WITH")],
        note_grounded=True,
    )
    d = Diagnosis(name="Pneumonia", confidence=0.8, evidence=["cough"], supporting_subgraph=subgraph)

    dumped = d.model_dump()
    assert dumped["supporting_subgraph"]["in_graph"] is True
    assert dumped["supporting_subgraph"]["layer1_nodes"][1]["cui"] == "C2"
    assert dumped["supporting_subgraph"]["layer1_edges"][0]["relationship_type"] == "ASSOCIATED_WITH"
    assert dumped["supporting_subgraph"]["note_grounded"] is True

    restored = Diagnosis.model_validate(dumped)
    assert restored.supporting_subgraph.layer1_nodes[0].name == "Pneumonia"


def test_diagnosis_subgraph_not_in_graph():
    from app.schemas import DiagnosisSubgraph

    subgraph = DiagnosisSubgraph(in_graph=False)
    assert subgraph.in_graph is False
    assert subgraph.layer1_nodes == []


def test_intake_gate_result_holds_verdict_and_reason():
    from app.schemas import IntakeGateResult, IntakeGateVerdict

    result = IntakeGateResult(verdict=IntakeGateVerdict.INSUFFICIENT, reason="Too sparse to reason over.")

    assert result.verdict == IntakeGateVerdict.INSUFFICIENT
    assert result.reason == "Too sparse to reason over."


def test_analyze_response_intake_gate_defaults_to_none():
    from app.schemas import AnalyzeResponse, CategorizedEntities

    response = AnalyzeResponse(
        entities_raw=[],
        entities_normalized=[],
        categorized_entities=CategorizedEntities(),
        diagnoses=[],
    )

    assert response.intake_gate is None


def test_analyze_response_with_intake_gate_round_trips():
    from app.schemas import AnalyzeResponse, CategorizedEntities, IntakeGateResult, IntakeGateVerdict

    response = AnalyzeResponse(
        entities_raw=[],
        entities_normalized=[],
        categorized_entities=CategorizedEntities(),
        diagnoses=[],
        intake_gate=IntakeGateResult(verdict=IntakeGateVerdict.OFF_TOPIC, reason="Not a clinical case."),
    )

    dumped = response.model_dump()
    assert dumped["intake_gate"]["verdict"] == "off_topic"
    assert dumped["intake_gate"]["reason"] == "Not a clinical case."

    restored = AnalyzeResponse.model_validate(dumped)
    assert restored.intake_gate.verdict == IntakeGateVerdict.OFF_TOPIC
