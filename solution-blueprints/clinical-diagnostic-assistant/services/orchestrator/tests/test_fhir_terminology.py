# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from app.fhir import terminology


def test_kg_relationship_types_match_the_real_snomed_relationship_list():
    # Same 9 values as services/kg-populate/load_graph.py's RELATIONSHIP_TYPES
    # and services/ui/frontend/src/utils/diagnoses.ts's RELATIONSHIP_TYPES --
    # this list must never drift from those two independently.
    assert terminology.KG_RELATIONSHIP_TYPES == [
        "IS_A",
        "ASSOCIATED_WITH",
        "DUE_TO",
        "CAUSATIVE_AGENT",
        "FINDING_SITE",
        "ASSOCIATED_MORPHOLOGY",
        "PATHOLOGICAL_PROCESS",
        "CLINICAL_COURSE",
        "SEVERITY",
    ]


def test_intake_verdicts_match_the_schema_enum():
    from app.schemas import IntakeGateVerdict

    assert set(terminology.INTAKE_VERDICTS) == {v.value for v in IntakeGateVerdict}


def test_canonical_urls_are_namespaced_consistently():
    assert terminology.KG_RELATIONSHIP_TYPE_SYSTEM.startswith(terminology.CANONICAL_BASE)
    assert terminology.KG_SUBGRAPH_EXTENSION_URL.startswith(terminology.CANONICAL_BASE)
    assert terminology.INTAKE_VERDICT_EXTENSION_URL.startswith(terminology.CANONICAL_BASE)
