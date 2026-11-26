# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from app.fhir.bundle_builder import build_analysis_bundle
from tests.fhir_e2e_fixture import build_realistic_response
from tests.fhir_validation import assert_conforms


def test_realistic_response_produces_a_conforming_bundle_with_every_shape_exercised():
    bundle = build_analysis_bundle(build_realistic_response(), patient_reference=None)
    assert_conforms(bundle)

    resources = [e.resource for e in bundle.entry]
    types = [r.get_resource_type() for r in resources]
    assert (
        types.count("Observation") == 4
    )  # Fever, Chest pain, Elevated ESR, Connecticut hiking exposure (only diseases/procedures get their own resource type; everything else -- symptoms, findings, other -- falls through to Observation)
    assert types.count("Procedure") == 2  # Knee X-ray, Lumbar puncture (negated)
    disease_conditions = [
        r
        for r in resources
        if r.get_resource_type() == "Condition" and r.category[0].coding[0].code == "problem-list-item"
    ]
    assert len(disease_conditions) == 2  # Erythema migrans, Ruled-out appendicitis (negated)

    negated_disease = next(r for r in disease_conditions if r.code.text == "Ruled-out appendicitis")
    assert negated_disease.verificationStatus.coding[0].code == "refuted"
    negated_procedure = next(
        r for r in resources if r.get_resource_type() == "Procedure" and r.code.text == "Lumbar puncture"
    )
    assert negated_procedure.status == "not-done"
    diagnosis_conditions = [
        r
        for r in resources
        if r.get_resource_type() == "Condition" and r.category[0].coding[0].code == "encounter-diagnosis"
    ]
    assert len(diagnosis_conditions) == 3
    kg_states = sorted(
        tuple(
            sorted((c.url, getattr(c, "valueBoolean", None)) for c in cond.extension[0].extension if c.url == "inGraph")
        )
        for cond in diagnosis_conditions
    )
    assert kg_states == [(("inGraph", False),), (("inGraph", True),), (("inGraph", True),)]
