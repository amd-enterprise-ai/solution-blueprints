# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Builds one deliberately rich AnalyzeResponse exercising every entity bucket,
every negation path, and all three DiagnosisSubgraph in_graph states at once --
used by test_fhir_e2e_fixture.py and to regenerate the frontend's e2e fixture
at services/ui/frontend/src/utils/__fixtures__/realistic_bundle.json. To
regenerate after any change to this file or to the FHIR extension shapes it
exercises, run from services/orchestrator:

    python -c "
    import json
    from app.fhir.bundle_builder import build_analysis_bundle
    from tests.fhir_e2e_fixture import build_realistic_response
    bundle = build_analysis_bundle(build_realistic_response(), patient_reference=None)
    with open('../ui/frontend/src/utils/__fixtures__/realistic_bundle.json', 'w') as f:
        f.write(bundle.model_dump_json(indent=2))
    "
"""

from __future__ import annotations

from app.schemas import (
    AnalyzeResponse,
    CategorizedEntities,
    Diagnosis,
    DiagnosisSubgraph,
    DiagnosisSubgraphEdge,
    DiagnosisSubgraphNode,
    NormalizedEntity,
    RawEntity,
    SectionMap,
)


def build_realistic_response() -> AnalyzeResponse:
    raw = [
        RawEntity(text="fever", label="SYMPTOM", start=0, end=5, source="gliner-biomed", negated=False),
        RawEntity(
            text="erythema migrans",
            label="DISEASE",
            start=10,
            end=27,
            source="gliner-biomed",
            negated=False,
            cui="200936003",
        ),
        RawEntity(text="chest pain", label="SYMPTOM", start=30, end=40, source="gliner-biomed", negated=True),
    ]
    normalized = [
        NormalizedEntity(canonical="Fever", label="SYMPTOM", variants=["fever"], mention_count=1, negated=False),
        NormalizedEntity(
            canonical="Erythema migrans",
            label="DISEASE",
            variants=["erythema migrans"],
            mention_count=1,
            negated=False,
            cui="200936003",
        ),
        NormalizedEntity(
            canonical="Chest pain", label="SYMPTOM", variants=["chest pain"], mention_count=1, negated=True
        ),
        NormalizedEntity(
            canonical="Knee X-ray", label="PROCEDURE", variants=["knee x-ray"], mention_count=1, negated=False
        ),
        NormalizedEntity(
            canonical="Elevated ESR", label="FINDING", variants=["elevated esr"], mention_count=1, negated=False
        ),
        NormalizedEntity(
            canonical="Connecticut hiking exposure",
            label="EXPOSURE",
            variants=["hiking in connecticut"],
            mention_count=1,
            negated=False,
        ),
        NormalizedEntity(
            canonical="Ruled-out appendicitis",
            label="DISEASE",
            variants=["ruled-out appendicitis"],
            mention_count=1,
            negated=True,
        ),
        NormalizedEntity(
            canonical="Lumbar puncture", label="PROCEDURE", variants=["lumbar puncture"], mention_count=1, negated=True
        ),
    ]
    categorized = CategorizedEntities(
        symptoms=["Fever", "Chest pain"],
        diseases=["Erythema migrans", "Ruled-out appendicitis"],
        findings=["Elevated ESR"],
        procedures=["Knee X-ray", "Lumbar puncture"],
        other=["Connecticut hiking exposure"],
    )
    diagnoses = [
        Diagnosis(
            name="Lyme disease",
            confidence=0.8,
            evidence=["erythema migrans", "elevated ESR"],
            reasoning="Classic presentation.",
            cui="23502006",
            supporting_subgraph=DiagnosisSubgraph(
                in_graph=True,
                layer1_nodes=[
                    DiagnosisSubgraphNode(cui="23502006", name="Lyme disease"),
                    DiagnosisSubgraphNode(cui="200936003", name="erythema migrans"),
                ],
                layer1_edges=[
                    DiagnosisSubgraphEdge(
                        source_cui="23502006", target_cui="200936003", relationship_type="ASSOCIATED_WITH"
                    )
                ],
                layer2_nodes=[DiagnosisSubgraphNode(cui="56717001", name="Borrelia burgdorferi")],
                layer2_edges=[
                    DiagnosisSubgraphEdge(
                        source_cui="200936003", target_cui="56717001", relationship_type="CAUSATIVE_AGENT"
                    )
                ],
            ),
        ),
        Diagnosis(
            name="Rheumatoid arthritis",
            confidence=0.3,
            evidence=["chest pain"],
            cui="69896004",
            supporting_subgraph=DiagnosisSubgraph(
                in_graph=True, layer1_nodes=[DiagnosisSubgraphNode(cui="69896004", name="Rheumatoid arthritis")]
            ),
        ),
        Diagnosis(
            name="Uncoded diagnosis",
            confidence=0.1,
            evidence=[],
            cui="9999999",
            supporting_subgraph=DiagnosisSubgraph(in_graph=False),
        ),
    ]
    return AnalyzeResponse(
        entities_raw=raw,
        entities_normalized=normalized,
        categorized_entities=categorized,
        diagnoses=diagnoses,
        section_map=SectionMap(
            subjective="Patient reports fever and rash.", objective="", assessment="", plan="", unclassified=""
        ),
    )
