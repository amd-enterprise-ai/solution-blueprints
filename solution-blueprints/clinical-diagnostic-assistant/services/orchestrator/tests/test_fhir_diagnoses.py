# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from app.fhir.diagnoses import build_diagnosis_resources
from app.fhir.terminology import KG_RELATIONSHIP_TYPE_SYSTEM, KG_SUBGRAPH_EXTENSION_URL
from app.schemas import Diagnosis, DiagnosisSubgraph, DiagnosisSubgraphEdge, DiagnosisSubgraphNode
from fhir.resources.R4B.reference import Reference

PATIENT_REF = Reference(reference="urn:uuid:test-patient")


def test_a_diagnosis_becomes_a_differential_condition():
    diagnoses = [Diagnosis(name="Lyme Disease", confidence=0.8, evidence=["bull's-eye rash"], cui="23502006")]

    conditions, risks = build_diagnosis_resources(diagnoses, PATIENT_REF)

    assert len(conditions) == len(risks) == 1
    cond = conditions[0]
    assert cond.code.text == "Lyme Disease"
    assert cond.code.coding[0].code == "23502006"
    assert cond.verificationStatus.coding[0].code == "differential"
    assert cond.clinicalStatus.coding[0].code == "active"
    assert cond.category[0].coding[0].code == "encounter-diagnosis"
    assert cond.subject.reference == "urn:uuid:test-patient"


def test_evidence_strings_become_free_text_not_references():
    # evidence is LLM-paraphrased text, not reliably joinable to a specific
    # Observation -- see docs/FHIR_API_REFERENCE.md ("Diagnosis resources").
    diagnoses = [Diagnosis(name="Lyme Disease", confidence=0.8, evidence=["a", "b"])]

    conditions, _ = build_diagnosis_resources(diagnoses, PATIENT_REF)

    ev = conditions[0].evidence
    assert [e.code[0].text for e in ev] == ["a", "b"]
    assert all(e.detail is None for e in ev)


def test_risk_assessment_carries_confidence_and_reasoning():
    diagnoses = [Diagnosis(name="Lyme Disease", confidence=0.73, evidence=[], reasoning="classic triad")]

    conditions, risks = build_diagnosis_resources(diagnoses, PATIENT_REF)

    risk = risks[0]
    assert float(risk.prediction[0].probabilityDecimal) == 0.73
    assert risk.prediction[0].rationale == "classic triad"
    assert risk.condition.reference == f"urn:uuid:{conditions[0].id}"
    assert risk.subject.reference == "urn:uuid:test-patient"


def test_consistency_note_becomes_a_risk_assessment_note():
    diagnoses = [Diagnosis(name="RA", confidence=0.1, evidence=[], consistency_note="points away from RA")]

    _, risks = build_diagnosis_resources(diagnoses, PATIENT_REF)

    assert risks[0].note[0].text == "points away from RA"


def test_no_consistency_note_means_no_note_field():
    diagnoses = [Diagnosis(name="RA", confidence=0.1, evidence=[])]

    _, risks = build_diagnosis_resources(diagnoses, PATIENT_REF)

    assert risks[0].note is None


def test_build_kg_extension_is_none_when_subgraph_is_none():
    diagnosis = Diagnosis(name="Lyme disease", confidence=0.8, evidence=[], cui="23502006", supporting_subgraph=None)
    conditions, _ = build_diagnosis_resources([diagnosis], PATIENT_REF)
    assert conditions[0].extension is None


def test_build_kg_extension_signals_not_in_graph_explicitly():
    subgraph = DiagnosisSubgraph(in_graph=False)
    diagnosis = Diagnosis(
        name="Lyme disease", confidence=0.8, evidence=[], cui="23502006", supporting_subgraph=subgraph
    )
    conditions, _ = build_diagnosis_resources([diagnosis], PATIENT_REF)
    kg = conditions[0].extension[0]
    assert kg.url == KG_SUBGRAPH_EXTENSION_URL
    children = {c.url: c for c in kg.extension}
    assert children["inGraph"].valueBoolean is False
    assert not [c for c in kg.extension if c.url in ("node", "edge")]


def test_build_kg_extension_signals_in_graph_with_zero_edges_distinctly():
    subgraph = DiagnosisSubgraph(
        in_graph=True,
        layer1_nodes=[
            DiagnosisSubgraphNode(cui="23502006", name="Lyme disease")
        ],  # self-node only, per step13's contract
    )
    diagnosis = Diagnosis(
        name="Lyme disease", confidence=0.8, evidence=[], cui="23502006", supporting_subgraph=subgraph
    )
    conditions, _ = build_diagnosis_resources([diagnosis], PATIENT_REF)
    kg = conditions[0].extension[0]
    children = {c.url: c for c in kg.extension}
    assert children["inGraph"].valueBoolean is True
    assert not [c for c in kg.extension if c.url in ("node", "edge")]


def test_build_kg_extension_full_shape_with_real_neighbors():
    subgraph = DiagnosisSubgraph(
        in_graph=True,
        layer1_nodes=[
            DiagnosisSubgraphNode(cui="23502006", name="Lyme disease"),
            DiagnosisSubgraphNode(cui="200936003", name="erythema migrans"),
        ],
        layer1_edges=[
            DiagnosisSubgraphEdge(source_cui="23502006", target_cui="200936003", relationship_type="ASSOCIATED_WITH")
        ],
        layer2_nodes=[DiagnosisSubgraphNode(cui="56717001", name="Borrelia burgdorferi")],
        layer2_edges=[
            DiagnosisSubgraphEdge(source_cui="200936003", target_cui="56717001", relationship_type="CAUSATIVE_AGENT")
        ],
    )
    diagnosis = Diagnosis(
        name="Lyme disease", confidence=0.8, evidence=[], cui="23502006", supporting_subgraph=subgraph
    )
    conditions, _ = build_diagnosis_resources([diagnosis], PATIENT_REF)
    kg = conditions[0].extension[0]
    nodes = [c for c in kg.extension if c.url == "node"]
    edges = [c for c in kg.extension if c.url == "edge"]
    assert len(nodes) == 2  # the diagnosis's own node is excluded, so only erythema migrans + Borrelia
    layer1_node = next(n for n in nodes if {s.url: s for s in n.extension}["layer"].valueInteger == 1)
    assert {s.url: s for s in layer1_node.extension}["concept"].valueCodeableConcept.coding[0].code == "200936003"
    assert len(edges) == 2
    hop1_edge = next(e for e in edges if {s.url: s for s in e.extension}["hop"].valueInteger == 1)
    hop1_fields = {s.url: s for s in hop1_edge.extension}
    assert hop1_fields["sourceCui"].valueString == "23502006"
    assert hop1_fields["targetCui"].valueString == "200936003"
    assert hop1_fields["relationshipType"].valueCoding.system == KG_RELATIONSHIP_TYPE_SYSTEM
    assert hop1_fields["relationshipType"].valueCoding.code == "ASSOCIATED_WITH"
    hop2_edge = next(e for e in edges if {s.url: s for s in e.extension}["hop"].valueInteger == 2)
    hop2_fields = {s.url: s for s in hop2_edge.extension}
    assert hop2_fields["sourceCui"].valueString == "200936003"  # the real layer-1 parent, not the diagnosis
    assert hop2_fields["targetCui"].valueString == "56717001"


def test_returns_empty_lists_for_no_diagnoses():
    conditions, risks = build_diagnosis_resources([], PATIENT_REF)
    assert conditions == []
    assert risks == []
