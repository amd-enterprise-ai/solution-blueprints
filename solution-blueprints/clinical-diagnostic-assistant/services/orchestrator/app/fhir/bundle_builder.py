# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Top-level assembly: converts the pipeline's final AnalyzeResponse into the
FHIR document Bundle described in docs/FHIR_API_REFERENCE.md.
This is the only place in the orchestrator that constructs a Bundle -- every
other app.fhir module builds one kind of resource in isolation and is unaware
of the Bundle itself.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Optional
from uuid import uuid4

from app.fhir.composition import build_composition
from app.fhir.diagnoses import build_diagnosis_resources
from app.fhir.entities import build_entity_resources
from app.fhir.patient_device import build_device, resolve_patient
from app.fhir.terminology import CANONICAL_BASE, PROVENANCE_PARTICIPANT_TYPE_SYSTEM
from app.schemas import AnalyzeResponse, SectionMap
from fhir.resources.R4B.bundle import Bundle, BundleEntry
from fhir.resources.R4B.codeableconcept import CodeableConcept
from fhir.resources.R4B.coding import Coding
from fhir.resources.R4B.diagnosticreport import DiagnosticReport
from fhir.resources.R4B.identifier import Identifier
from fhir.resources.R4B.observation import Observation
from fhir.resources.R4B.provenance import Provenance, ProvenanceAgent
from fhir.resources.R4B.reference import Reference


def _entry(resource) -> BundleEntry:
    return BundleEntry(fullUrl=f"urn:uuid:{resource.id}", resource=resource)


def build_analysis_bundle(response: AnalyzeResponse, patient_reference: Optional[str]) -> Bundle:
    assert response.intake_gate is None, "a rejected analysis must not reach build_analysis_bundle"

    patient_ref, new_patient = resolve_patient(patient_reference)
    device_ref, device = build_device()

    entity_resources = build_entity_resources(response.entities_normalized, response.categorized_entities, patient_ref)
    for r in entity_resources:
        r.id = str(uuid4())
    # observation_refs feeds DiagnosticReport.result (which may only reference
    # Observations); finding_refs is the superset the Composition indexes, so that
    # disease Conditions and Procedures are reachable from the document too.
    observation_refs = [Reference(reference=f"urn:uuid:{r.id}") for r in entity_resources if isinstance(r, Observation)]
    finding_refs = [Reference(reference=f"urn:uuid:{r.id}") for r in entity_resources]

    conditions, risk_assessments = build_diagnosis_resources(response.diagnoses, patient_ref)
    for r in risk_assessments:
        r.id = str(uuid4())
    condition_refs = [Reference(reference=f"urn:uuid:{c.id}") for c in conditions]

    date = datetime.now(timezone.utc).isoformat()

    report = DiagnosticReport(
        status="final",
        code=CodeableConcept(text="Differential diagnosis analysis"),
        subject=patient_ref,
        performer=[device_ref],
        result=observation_refs or None,
    )
    report.id = str(uuid4())
    if response.diagnoses:
        top = response.diagnoses[0]
        report.conclusion = f"Most likely: {top.name}"
        report.conclusionCode = [CodeableConcept(text=top.name)]

    diagnosis_refs = (
        condition_refs
        + [Reference(reference=f"urn:uuid:{r.id}") for r in risk_assessments]
        + [Reference(reference=f"urn:uuid:{report.id}")]
    )

    composition = build_composition(
        section_map=response.section_map or SectionMap(),
        patient_ref=patient_ref,
        device_ref=device_ref,
        date=date,
        raw_entities=response.entities_raw,
        finding_refs=finding_refs,
        diagnosis_refs=diagnosis_refs,
    )
    composition.id = str(uuid4())

    provenance = Provenance(
        target=[Reference(reference=f"urn:uuid:{composition.id}"), Reference(reference=f"urn:uuid:{report.id}")],
        recorded=date,
        agent=[
            ProvenanceAgent(
                type=CodeableConcept(coding=[Coding(system=PROVENANCE_PARTICIPANT_TYPE_SYSTEM, code="author")]),
                who=device_ref,
            )
        ],
    )
    provenance.id = str(uuid4())

    entries: List[BundleEntry] = [_entry(composition)]
    if new_patient is not None:
        entries.append(_entry(new_patient))
    entries.append(_entry(device))
    entries.extend(_entry(r) for r in entity_resources)
    entries.extend(_entry(c) for c in conditions)
    entries.extend(_entry(r) for r in risk_assessments)
    entries.append(_entry(report))
    entries.append(_entry(provenance))

    # bdl-9: a document Bundle must carry an identifier with a system and a value.
    return Bundle(
        type="document",
        identifier=Identifier(system=f"{CANONICAL_BASE}/bundle-id", value=str(uuid4())),
        timestamp=date,
        entry=entries,
    )
