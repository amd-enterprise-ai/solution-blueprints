# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Builds the document Bundle's index resource: one narrative section per
populated SectionMap field (the subjective/objective/assessment/plan/
unclassified split), plus two structured sections that give the
document real indexing value beyond narrative text -- "Findings" (the
Observation/Condition/Procedure entities) and "Diagnoses" (the differential
Conditions, their RiskAssessments, and the DiagnosticReport) -- using
Composition.section.entry, the field FHIR provides for exactly this.
"""

from __future__ import annotations

from html import escape
from typing import List, Optional

from app.fhir.terminology import RAW_MENTION_EXTENSION_URL, SNOMED_SYSTEM
from app.schemas import RawEntity, SectionMap
from fhir.resources.R4B.codeableconcept import CodeableConcept
from fhir.resources.R4B.coding import Coding
from fhir.resources.R4B.composition import Composition, CompositionSection
from fhir.resources.R4B.extension import Extension
from fhir.resources.R4B.narrative import Narrative
from fhir.resources.R4B.reference import Reference

_NARRATIVE_TITLES = [
    ("subjective", "Subjective"),
    ("objective", "Objective"),
    ("assessment", "Assessment"),
    ("plan", "Plan"),
    ("unclassified", "Unclassified"),
]


def _narrative_section(title: str, text: str) -> CompositionSection:
    # Narrative.div is rendered as HTML by FHIR viewers, and `text` is ultimately
    # user-supplied note content -- every character must be escaped, both to keep
    # the div XHTML-valid (txt-1/txt-2) and to close the injection path into every
    # downstream consumer.
    paragraphs = (
        "".join(f"<p>{escape(line)}</p>" for line in text.splitlines() if line.strip()) or f"<p>{escape(text)}</p>"
    )
    div = f"<div xmlns='http://www.w3.org/1999/xhtml'>{paragraphs}</div>"
    return CompositionSection(title=title, text=Narrative(status="generated", div=div))


def _raw_entity_extensions(raw_entities: List[RawEntity]) -> Optional[List[Extension]]:
    if not raw_entities:
        return None
    extensions = []
    for e in raw_entities:
        sub = [
            Extension(url="text", valueString=e.text),
            Extension(url="label", valueString=e.label),
            Extension(url="start", valueInteger=e.start),
            Extension(url="end", valueInteger=e.end),
            Extension(url="source", valueString=e.source),
            Extension(url="negated", valueBoolean=e.negated),
        ]
        if e.cui:
            sub.append(
                Extension(
                    url="concept",
                    valueCodeableConcept=CodeableConcept(
                        coding=[Coding(system=SNOMED_SYSTEM, code=e.cui, display=e.text)]
                    ),
                )
            )
        extensions.append(Extension(url=RAW_MENTION_EXTENSION_URL, extension=sub))
    return extensions


def build_composition(
    section_map: SectionMap,
    patient_ref: Reference,
    device_ref: Reference,
    date: str,
    raw_entities: List[RawEntity],
    finding_refs: List[Reference],
    diagnosis_refs: List[Reference],
) -> Composition:
    """`finding_refs` is EVERY entity resource (Observation/Condition/Procedure) and
    `diagnosis_refs` is the differential Conditions plus their RiskAssessments plus the
    DiagnosticReport -- not just the Observation/Condition subsets. Every resource in the
    Bundle has to be reachable from the Composition for the document to be navigable,
    and Composition.section.entry is the only index the document has."""
    sections: List[CompositionSection] = []
    for field_name, title in _NARRATIVE_TITLES:
        text = getattr(section_map, field_name)
        if text:
            sections.append(_narrative_section(title, text))

    if finding_refs:
        sections.append(CompositionSection(title="Findings", entry=finding_refs))
    if diagnosis_refs:
        sections.append(CompositionSection(title="Diagnoses", entry=diagnosis_refs))

    return Composition(
        status="final",
        type=CodeableConcept(
            text="Clinical Note",
            coding=[Coding(system="http://loinc.org", code="11506-3", display="Progress note")],
        ),
        subject=patient_ref,
        date=date,
        author=[device_ref],
        title="Clinical Note Analysis",
        section=sections,
        extension=_raw_entity_extensions(raw_entities),
    )
