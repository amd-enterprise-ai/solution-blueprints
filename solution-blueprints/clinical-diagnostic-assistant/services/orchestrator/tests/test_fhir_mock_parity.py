# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Guards services/ui/mock/mock_orchestrator.py's docstring claim that its
_build_document_bundle produces the same document Bundle shape as the real
app.fhir.bundle_builder.build_analysis_bundle. The mock is the only fixture the
UI has for developing against the KG extension, so a silent divergence between
the two builders costs real debugging time.

This deliberately compares the SET OF RESOURCE TYPES and the shape of the
KG extension for an equivalent input -- not every field. Field-by-field parity
would just re-encode both builders in a third place.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
from app.fhir.bundle_builder import build_analysis_bundle
from app.fhir.terminology import KG_RELATIONSHIP_TYPE_SYSTEM, KG_SUBGRAPH_EXTENSION_URL
from app.schemas import (
    AnalyzeResponse,
    CategorizedEntities,
    Diagnosis,
    DiagnosisSubgraph,
    DiagnosisSubgraphEdge,
    DiagnosisSubgraphNode,
    NormalizedEntity,
)
from fhir.resources.R4B.reference import Reference

# tests/ -> orchestrator/ -> services/
_MOCK_PATH = Path(__file__).resolve().parents[2] / "ui" / "mock" / "mock_orchestrator.py"


def _load_mock():
    if not _MOCK_PATH.exists():  # pragma: no cover -- only if the tree is rearranged
        pytest.skip(f"mock orchestrator not found at {_MOCK_PATH}")
    spec = importlib.util.spec_from_file_location("mock_orchestrator_under_test", _MOCK_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# One clinical picture expressed twice: once as the mock's case dict, once as the
# real pipeline's AnalyzeResponse. Same entities, same buckets, same diagnosis.
_SUBGRAPH = {
    "in_graph": True,
    "layer1_nodes": [{"cui": "C1", "name": "Lyme Disease"}, {"cui": "C2", "name": "Erythema migrans"}],
    "layer1_edges": [{"source_cui": "C1", "target_cui": "C2", "relationship_type": "ASSOCIATED_WITH"}],
    "layer2_nodes": [{"cui": "C3", "name": "Skin lesion"}],
    "layer2_edges": [{"source_cui": "C2", "target_cui": "C3", "relationship_type": "IS_A"}],
}

_MOCK_CASE = {
    "entities_normalized": [
        {"canonical": "Fatigue", "label": "SYMPTOM", "variants": [], "mention_count": 1, "negated": False},
        {
            "canonical": "Type 2 diabetes",
            "label": "DISEASE",
            "variants": [],
            "mention_count": 1,
            "negated": False,
            "cui": "44054006",
        },
        {"canonical": "Chest X-ray", "label": "FINDING", "variants": [], "mention_count": 1, "negated": False},
    ],
    "categorized_entities": {
        "symptoms": ["Fatigue"],
        "diseases": ["Type 2 diabetes"],
        "findings": [],
        "procedures": ["Chest X-ray"],
        "other": [],
    },
    "diagnoses": [
        {
            "name": "Lyme Disease",
            "confidence": 0.8,
            "evidence": ["rash"],
            "reasoning": "classic triad",
            "consistency_note": None,
            "cui": "C1",
            "supporting_subgraph": _SUBGRAPH,
        }
    ],
}


def _real_response() -> AnalyzeResponse:
    return AnalyzeResponse(
        entities_raw=[],
        entities_normalized=[
            NormalizedEntity(canonical="Fatigue", label="SYMPTOM", variants=[], mention_count=1),
            NormalizedEntity(
                canonical="Type 2 diabetes", label="DISEASE", variants=[], mention_count=1, cui="44054006"
            ),
            NormalizedEntity(canonical="Chest X-ray", label="FINDING", variants=[], mention_count=1),
        ],
        categorized_entities=CategorizedEntities(
            symptoms=["Fatigue"], diseases=["Type 2 diabetes"], procedures=["Chest X-ray"]
        ),
        diagnoses=[
            Diagnosis(
                name="Lyme Disease",
                confidence=0.8,
                evidence=["rash"],
                reasoning="classic triad",
                cui="C1",
                supporting_subgraph=DiagnosisSubgraph(
                    in_graph=True,
                    layer1_nodes=[
                        DiagnosisSubgraphNode(cui="C1", name="Lyme Disease"),
                        DiagnosisSubgraphNode(cui="C2", name="Erythema migrans"),
                    ],
                    layer1_edges=[
                        DiagnosisSubgraphEdge(source_cui="C1", target_cui="C2", relationship_type="ASSOCIATED_WITH")
                    ],
                    layer2_nodes=[DiagnosisSubgraphNode(cui="C3", name="Skin lesion")],
                    layer2_edges=[DiagnosisSubgraphEdge(source_cui="C2", target_cui="C3", relationship_type="IS_A")],
                ),
            )
        ],
    )


def _mock_bundle() -> dict:
    return _load_mock()._build_document_bundle(_MOCK_CASE, None)


def _types(entries) -> set:
    return {e["resource"]["resourceType"] for e in entries}


def test_both_builders_emit_the_same_set_of_resource_types():
    real = build_analysis_bundle(_real_response(), patient_reference=None)
    real_types = {type(e.resource).__name__ for e in real.entry}

    assert _types(_mock_bundle()["entry"]) == real_types
    assert real_types >= {
        "Composition",
        "Patient",
        "Device",
        "Observation",
        "Condition",
        "Procedure",
        "RiskAssessment",
        "DiagnosticReport",
        "Provenance",
    }


def test_both_builders_put_the_composition_first_and_identify_the_bundle():
    mock = _mock_bundle()
    real = build_analysis_bundle(_real_response(), patient_reference=None)

    assert mock["entry"][0]["resource"]["resourceType"] == "Composition"
    assert type(real.entry[0].resource).__name__ == "Composition"
    assert mock["identifier"]["system"] and mock["identifier"]["value"]
    assert real.identifier.system and real.identifier.value


def test_the_mock_emits_the_same_kg_extension_shape_as_the_real_builder():
    differential = next(
        e["resource"]
        for e in _mock_bundle()["entry"]
        if e["resource"]["resourceType"] == "Condition"
        and e["resource"]["category"][0]["coding"][0]["code"] == "encounter-diagnosis"
    )

    extensions = differential["extension"]
    assert [e["url"] for e in extensions] == [KG_SUBGRAPH_EXTENSION_URL]

    children = extensions[0]["extension"]
    in_graph = next(c for c in children if c["url"] == "inGraph")
    assert in_graph["valueBoolean"] is True

    nodes = [c for c in children if c["url"] == "node"]
    edges = [c for c in children if c["url"] == "edge"]
    assert len(nodes) == 2  # C2 (layer 1) + C3 (layer 2) -- C1 is the diagnosis's own node, excluded
    assert len(edges) == 2

    def node_fields(node):
        return {s["url"]: s for s in node["extension"]}

    def edge_fields(edge):
        return {s["url"]: s for s in edge["extension"]}

    node_by_cui = {
        node_fields(n)["concept"]["valueCodeableConcept"]["coding"][0]["code"]: node_fields(n) for n in nodes
    }
    assert node_by_cui["C2"]["layer"]["valueInteger"] == 1
    assert node_by_cui["C3"]["layer"]["valueInteger"] == 2

    edge_by_target = {edge_fields(e)["targetCui"]["valueString"]: edge_fields(e) for e in edges}
    hop1 = edge_by_target["C2"]
    assert hop1["sourceCui"]["valueString"] == "C1"
    assert hop1["relationshipType"]["valueCoding"] == {"system": KG_RELATIONSHIP_TYPE_SYSTEM, "code": "ASSOCIATED_WITH"}
    assert hop1["hop"]["valueInteger"] == 1

    hop2 = edge_by_target["C3"]
    assert hop2["sourceCui"]["valueString"] == "C2"
    assert hop2["relationshipType"]["valueCoding"]["code"] == "IS_A"
    assert hop2["hop"]["valueInteger"] == 2


def test_the_mock_never_emits_json_null_for_an_absent_optional_field():
    # The real fhir.resources builder omits absent optionals entirely; explicit nulls
    # from the mock would be something the UI's parser then has to defend against.
    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                assert value is not None, f"mock emitted a null for {key!r}"
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(_mock_bundle())


def test_the_mock_indexes_every_entity_resource_from_the_composition():
    mock = _mock_bundle()
    composition = mock["entry"][0]["resource"]
    indexed = {r["reference"] for s in composition["section"] for r in s.get("entry", [])}

    for entry in mock["entry"]:
        resource_type = entry["resource"]["resourceType"]
        if resource_type in ("Observation", "Condition", "Procedure", "RiskAssessment", "DiagnosticReport"):
            assert entry["fullUrl"] in indexed, f"{resource_type} is unreachable from the Composition"


def test_the_mock_dispatches_entities_the_same_way_the_real_builder_does():
    real = build_analysis_bundle(_real_response(), patient_reference=None)
    real_by_type = {}
    for entry in real.entry:
        real_by_type.setdefault(type(entry.resource).__name__, []).append(entry.resource)

    mock_by_type = {}
    for entry in _mock_bundle()["entry"]:
        mock_by_type.setdefault(entry["resource"]["resourceType"], []).append(entry["resource"])

    # Fatigue -> Observation, Type 2 diabetes -> problem-list-item Condition,
    # Chest X-ray -> Procedure, in BOTH builders.
    assert [r["code"]["text"] for r in mock_by_type["Observation"]] == [
        r.code.text for r in real_by_type["Observation"]
    ]
    assert [r["code"]["text"] for r in mock_by_type["Procedure"]] == [r.code.text for r in real_by_type["Procedure"]]
    assert mock_by_type["Procedure"][0]["status"] == real_by_type["Procedure"][0].status == "unknown"

    mock_disease = next(
        r for r in mock_by_type["Condition"] if r["category"][0]["coding"][0]["code"] == "problem-list-item"
    )
    real_disease = next(r for r in real_by_type["Condition"] if r.category[0].coding[0].code == "problem-list-item")
    assert mock_disease["code"]["text"] == real_disease.code.text == "Type 2 diabetes"
    assert (
        mock_disease["verificationStatus"]["coding"][0]["code"]
        == real_disease.verificationStatus.coding[0].code
        == "unconfirmed"
    )
    assert mock_disease["code"]["coding"][0]["system"] == real_disease.code.coding[0].system == "http://snomed.info/sct"


def test_the_mock_marks_a_negated_entity_the_same_way_the_real_builder_does():
    case = {
        "entities_normalized": [
            {"canonical": "Tick bite", "label": "FINDING", "variants": [], "mention_count": 1, "negated": True},
        ],
        "categorized_entities": {
            "symptoms": [],
            "diseases": [],
            "findings": [],
            "procedures": [],
            "other": ["Tick bite"],
        },
        "diagnoses": [],
    }
    mock = _load_mock()._build_document_bundle(case, "Patient/123")

    observation = next(e["resource"] for e in mock["entry"] if e["resource"]["resourceType"] == "Observation")
    assert observation["interpretation"][0]["coding"][0]["code"] == "NEG"
    # An explicit patient reference means no synthesized Patient, same as the real builder.
    assert "Patient" not in _types(mock["entry"])
    assert observation["subject"]["reference"] == "Patient/123"

    real = build_analysis_bundle(
        AnalyzeResponse(
            entities_raw=[],
            entities_normalized=[
                NormalizedEntity(canonical="Tick bite", label="FINDING", variants=[], mention_count=1, negated=True)
            ],
            categorized_entities=CategorizedEntities(other=["Tick bite"]),
            diagnoses=[],
        ),
        patient_reference="Patient/123",
    )
    real_obs = next(e.resource for e in real.entry if type(e.resource).__name__ == "Observation")
    assert real_obs.interpretation[0].coding[0].code == "NEG"
    assert real_obs.subject == Reference(reference="Patient/123")
