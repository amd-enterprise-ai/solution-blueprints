# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Maps each candidate Diagnosis onto a differential-diagnosis Condition plus a
RiskAssessment carrying its confidence/reasoning, and the diagnosis's
supporting knowledge-graph subgraph (if any) onto a custom extension on that
Condition. See docs/FHIR_API_REFERENCE.md ("Diagnosis resources" and "Custom
extensions") for the reasoning behind every non-obvious choice below.
"""

from __future__ import annotations

from typing import List, Optional, Tuple
from uuid import uuid4

from app.fhir.terminology import (
    CONDITION_CATEGORY_SYSTEM,
    CONDITION_CLINICAL_SYSTEM,
    CONDITION_VER_STATUS_SYSTEM,
    KG_RELATIONSHIP_TYPE_SYSTEM,
    KG_SUBGRAPH_EXTENSION_URL,
    SNOMED_SYSTEM,
)
from app.schemas import Diagnosis, DiagnosisSubgraph, DiagnosisSubgraphEdge, DiagnosisSubgraphNode
from fhir.resources.R4B.annotation import Annotation
from fhir.resources.R4B.codeableconcept import CodeableConcept
from fhir.resources.R4B.coding import Coding
from fhir.resources.R4B.condition import Condition, ConditionEvidence
from fhir.resources.R4B.extension import Extension
from fhir.resources.R4B.reference import Reference
from fhir.resources.R4B.riskassessment import RiskAssessment, RiskAssessmentPrediction


def _code(diagnosis: Diagnosis) -> CodeableConcept:
    if diagnosis.cui:
        return CodeableConcept(
            text=diagnosis.name,
            coding=[Coding(system=SNOMED_SYSTEM, code=diagnosis.cui, display=diagnosis.name)],
        )
    return CodeableConcept(text=diagnosis.name)


def _concept_for_cui(cui: str, name: str) -> CodeableConcept:
    return CodeableConcept(coding=[Coding(system=SNOMED_SYSTEM, code=cui, display=name)])


def _build_kg_extension(subgraph: Optional[DiagnosisSubgraph]) -> Optional[List[Extension]]:
    """None only when `subgraph` itself is None (not attempted -- no cui, feature
    disabled, or Neo4j unreachable). Otherwise always returns exactly one
    KG_SUBGRAPH_EXTENSION_URL extension whose `inGraph` child is the single
    source of truth for the in_graph signal. It is never inferred from whether
    any node/edge children happen to be present, since in_graph=True with zero
    edges would otherwise be indistinguishable from "not in graph"."""
    if subgraph is None:
        return None

    name_by_cui = {n.cui: n.name for n in [*subgraph.layer1_nodes, *subgraph.layer2_nodes]}

    def node_extension(node: DiagnosisSubgraphNode, layer: int) -> Extension:
        return Extension(
            url="node",
            extension=[
                Extension(
                    url="concept", valueCodeableConcept=_concept_for_cui(node.cui, name_by_cui.get(node.cui, node.name))
                ),
                Extension(url="layer", valueInteger=layer),
            ],
        )

    def edge_extension(edge: DiagnosisSubgraphEdge, hop: int) -> Extension:
        return Extension(
            url="edge",
            extension=[
                Extension(url="sourceCui", valueString=edge.source_cui),
                Extension(url="targetCui", valueString=edge.target_cui),
                Extension(
                    url="relationshipType",
                    valueCoding=Coding(system=KG_RELATIONSHIP_TYPE_SYSTEM, code=edge.relationship_type),
                ),
                Extension(url="hop", valueInteger=hop),
            ],
        )

    # step13_diagnosis_subgraph.py always places the diagnosis's own {cui, name}
    # node at layer1_nodes[0] when in_graph=True -- never re-encoded here, since
    # the frontend already has that cui/name from the Condition's own `code`.
    non_self_layer1_nodes = subgraph.layer1_nodes[1:] if subgraph.layer1_nodes else []

    children: List[Extension] = [Extension(url="inGraph", valueBoolean=subgraph.in_graph)]
    children += [node_extension(n, layer=1) for n in non_self_layer1_nodes]
    children += [node_extension(n, layer=2) for n in subgraph.layer2_nodes]
    children += [edge_extension(e, hop=1) for e in subgraph.layer1_edges]
    children += [edge_extension(e, hop=2) for e in subgraph.layer2_edges]

    return [Extension(url=KG_SUBGRAPH_EXTENSION_URL, extension=children)]


def build_diagnosis_resources(
    diagnoses: List[Diagnosis],
    patient_ref: Reference,
) -> Tuple[List[Condition], List[RiskAssessment]]:
    conditions: List[Condition] = []
    risk_assessments: List[RiskAssessment] = []

    for diagnosis in diagnoses:
        condition_id = str(uuid4())
        condition = Condition(
            id=condition_id,
            code=_code(diagnosis),
            subject=patient_ref,
            category=[CodeableConcept(coding=[Coding(system=CONDITION_CATEGORY_SYSTEM, code="encounter-diagnosis")])],
            verificationStatus=CodeableConcept(
                coding=[Coding(system=CONDITION_VER_STATUS_SYSTEM, code="differential")]
            ),
            clinicalStatus=CodeableConcept(coding=[Coding(system=CONDITION_CLINICAL_SYSTEM, code="active")]),
            evidence=[ConditionEvidence(code=[CodeableConcept(text=e)]) for e in diagnosis.evidence] or None,
            extension=_build_kg_extension(diagnosis.supporting_subgraph),
        )
        conditions.append(condition)

        risk_assessments.append(
            RiskAssessment(
                status="final",
                subject=patient_ref,
                condition=Reference(reference=f"urn:uuid:{condition_id}"),
                prediction=[
                    RiskAssessmentPrediction(
                        probabilityDecimal=diagnosis.confidence,
                        rationale=diagnosis.reasoning,
                    )
                ],
                note=[Annotation(text=diagnosis.consistency_note)] if diagnosis.consistency_note else None,
            )
        )

    return conditions, risk_assessments
