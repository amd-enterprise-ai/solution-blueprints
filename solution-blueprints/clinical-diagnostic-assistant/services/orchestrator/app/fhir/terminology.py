# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Canonical URLs and code lists for this system's FHIR mapping -- both the
standard HL7 terminology systems it uses, and the small set of custom
CodeSystems/extensions this project defines because no standard FHIR
resource covers "a knowledge-graph relationship between two concepts"
(documented in docs/FHIR_API_REFERENCE.md, section "Custom extensions").
"""

from __future__ import annotations

# Identity-only namespace for this project's custom extensions/CodeSystems -- never
# dereferenced. `.example` is reserved by RFC 2606 for exactly this, so these URIs
# cannot collide with a real registry or imply a published Implementation Guide.
# Only needs revisiting if these extensions are ever published as a real IG.
CANONICAL_BASE = "http://aimsb-clinical-diagnostic-assistant.example/fhir"

# ── Standard HL7 terminology systems ────────────────────────────────────────
SNOMED_SYSTEM = "http://snomed.info/sct"
CONDITION_VER_STATUS_SYSTEM = "http://terminology.hl7.org/CodeSystem/condition-ver-status"
CONDITION_CLINICAL_SYSTEM = "http://terminology.hl7.org/CodeSystem/condition-clinical"
CONDITION_CATEGORY_SYSTEM = "http://terminology.hl7.org/CodeSystem/condition-category"
OBSERVATION_INTERPRETATION_SYSTEM = "http://terminology.hl7.org/CodeSystem/v3-ObservationInterpretation"
PROVENANCE_PARTICIPANT_TYPE_SYSTEM = "http://terminology.hl7.org/CodeSystem/provenance-participant-type"

# ── Custom CodeSystem: knowledge-graph relationship types ──────────────────
# Same 9 values already used throughout this system (see
# services/kg-populate/load_graph.py's RELATIONSHIP_TYPES and
# services/ui/frontend/src/utils/diagnoses.ts's RELATIONSHIP_TYPES) --
# real SNOMED CT relationship/attribute semantics, not invented here.
KG_RELATIONSHIP_TYPE_SYSTEM = f"{CANONICAL_BASE}/CodeSystem/kg-relationship-type"
KG_RELATIONSHIP_TYPES = [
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

# ── Custom CodeSystem: intake-gate rejection verdicts ───────────────────────
# Mirrors app.schemas.IntakeGateVerdict's two members exactly.
INTAKE_VERDICT_SYSTEM = f"{CANONICAL_BASE}/CodeSystem/intake-gate-verdict"
INTAKE_VERDICTS = ["insufficient", "off_topic"]

# ── Custom extension URLs ───────────────────────────────────────────────────
KG_SUBGRAPH_EXTENSION_URL = f"{CANONICAL_BASE}/StructureDefinition/supporting-knowledge-graph"
RAW_MENTION_EXTENSION_URL = f"{CANONICAL_BASE}/StructureDefinition/raw-entity-mention"
INTAKE_VERDICT_EXTENSION_URL = f"{CANONICAL_BASE}/StructureDefinition/intake-gate-verdict"
ENTITY_METADATA_EXTENSION_URL = f"{CANONICAL_BASE}/StructureDefinition/entity-nlp-metadata"
