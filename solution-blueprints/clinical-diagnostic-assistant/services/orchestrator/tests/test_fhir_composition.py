# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import json

from app.fhir.composition import build_composition
from app.fhir.terminology import RAW_MENTION_EXTENSION_URL
from app.schemas import RawEntity, SectionMap
from fhir.resources.R4B.reference import Reference
from tests.fhir_validation import assert_conforms

PATIENT_REF = Reference(reference="urn:uuid:test-patient")
DEVICE_REF = Reference(reference="urn:uuid:test-device")


def test_builds_one_narrative_section_per_populated_section_map_field():
    section_map = SectionMap(subjective="patient reports pain", objective="afebrile", plan=None)

    comp = build_composition(section_map, PATIENT_REF, DEVICE_REF, "2026-08-26T12:00:00Z", [], [], [])

    titles = [
        s.title for s in comp.section if s.title in ("Subjective", "Objective", "Assessment", "Plan", "Unclassified")
    ]
    assert titles == ["Subjective", "Objective"]
    subjective = next(s for s in comp.section if s.title == "Subjective")
    assert "patient reports pain" in subjective.text.div


def test_skips_empty_section_map_fields():
    section_map = SectionMap()  # all None

    comp = build_composition(section_map, PATIENT_REF, DEVICE_REF, "2026-08-26T12:00:00Z", [], [], [])

    narrative_titles = {"Subjective", "Objective", "Assessment", "Plan", "Unclassified"}
    assert not any(s.title in narrative_titles for s in comp.section)


def test_indexes_findings_and_diagnoses_as_structured_sections():
    finding_refs = [Reference(reference="urn:uuid:obs1"), Reference(reference="urn:uuid:disease-cond1")]
    diagnosis_refs = [Reference(reference="urn:uuid:cond1"), Reference(reference="urn:uuid:report1")]

    comp = build_composition(
        SectionMap(), PATIENT_REF, DEVICE_REF, "2026-08-26T12:00:00Z", [], finding_refs, diagnosis_refs
    )

    findings = next(s for s in comp.section if s.title == "Findings")
    assert [r.reference for r in findings.entry] == ["urn:uuid:obs1", "urn:uuid:disease-cond1"]
    diagnoses = next(s for s in comp.section if s.title == "Diagnoses")
    assert [r.reference for r in diagnoses.entry] == ["urn:uuid:cond1", "urn:uuid:report1"]


def test_omits_findings_and_diagnoses_sections_when_empty():
    comp = build_composition(SectionMap(), PATIENT_REF, DEVICE_REF, "2026-08-26T12:00:00Z", [], [], [])

    titles = [s.title for s in comp.section]
    assert "Findings" not in titles
    assert "Diagnoses" not in titles


def test_subject_author_and_date_are_set():
    comp = build_composition(SectionMap(), PATIENT_REF, DEVICE_REF, "2026-08-26T12:00:00Z", [], [], [])

    assert comp.subject.reference == "urn:uuid:test-patient"
    assert comp.author[0].reference == "urn:uuid:test-device"
    assert json.loads(comp.model_dump_json())["date"] == "2026-08-26T12:00:00Z"
    assert comp.status == "final"


def test_composition_type_carries_a_real_loinc_code():
    comp = build_composition(SectionMap(), PATIENT_REF, DEVICE_REF, "2026-08-26T12:00:00Z", [], [], [])

    assert comp.type.text == "Clinical Note"
    assert comp.type.coding[0].system == "http://loinc.org"
    assert comp.type.coding[0].code == "11506-3"


def test_narrative_escapes_markup_characters_from_the_note_text():
    # Narrative.div is rendered as HTML by FHIR viewers, so raw note text containing
    # markup characters is both txt-1/txt-2-invalid XHTML and an injection vector.
    hostile = 'Pt reports <script>alert("x")</script> & pain > 5/10 < 8/10'
    comp = build_composition(
        SectionMap(subjective=hostile), PATIENT_REF, DEVICE_REF, "2026-08-26T12:00:00Z", [], [], []
    )

    div = next(s for s in comp.section if s.title == "Subjective").text.div
    assert "<script>" not in div
    assert "&lt;script&gt;" in div
    assert "&amp; pain &gt; 5/10 &lt; 8/10" in div
    assert "&quot;x&quot;" in div  # a literal double quote is escaped too
    assert '"' not in div
    # Only the wrapper markup this function emits itself may remain unescaped.
    assert div.startswith("<div xmlns='http://www.w3.org/1999/xhtml'><p>")
    assert div.endswith("</p></div>")
    assert_conforms(comp)


def test_narrative_wraps_each_non_blank_line_in_its_own_paragraph():
    comp = build_composition(
        SectionMap(subjective="line one\n\nline two"), PATIENT_REF, DEVICE_REF, "2026-08-26T12:00:00Z", [], [], []
    )

    div = next(s for s in comp.section if s.title == "Subjective").text.div
    assert div.count("<p>") == 2
    assert "<p>line one</p><p>line two</p>" in div


def test_narrative_falls_back_to_one_paragraph_for_whitespace_only_text():
    # No line survives the `if line.strip()` filter, so the `or` fallback must still
    # produce a well-formed (and escaped) single paragraph rather than an empty div.
    comp = build_composition(SectionMap(subjective="   "), PATIENT_REF, DEVICE_REF, "2026-08-26T12:00:00Z", [], [], [])

    div = next(s for s in comp.section if s.title == "Subjective").text.div
    assert div == "<div xmlns='http://www.w3.org/1999/xhtml'><p>   </p></div>"
    assert_conforms(comp)


def test_build_composition_emits_one_raw_entity_mention_extension_per_raw_entity():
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
    ]
    comp = build_composition(
        section_map=SectionMap(),
        patient_ref=Reference(reference="urn:uuid:p1"),
        device_ref=Reference(reference="urn:uuid:d1"),
        date="2026-01-01T00:00:00+00:00",
        raw_entities=raw,
        finding_refs=[],
        diagnosis_refs=[],
    )
    mentions = [e for e in (comp.extension or []) if e.url == RAW_MENTION_EXTENSION_URL]
    assert len(mentions) == 2
    sub0 = {s.url: s for s in mentions[0].extension}
    assert sub0["text"].valueString == "fever"
    assert sub0["label"].valueString == "SYMPTOM"
    assert sub0["start"].valueInteger == 0
    assert sub0["end"].valueInteger == 5
    assert sub0["source"].valueString == "gliner-biomed"
    assert sub0["negated"].valueBoolean is False
    assert "concept" not in sub0  # no cui on this mention
    sub1 = {s.url: s for s in mentions[1].extension}
    assert sub1["concept"].valueCodeableConcept.coding[0].code == "200936003"


def test_build_composition_omits_the_extension_entirely_when_there_are_no_raw_entities():
    comp = build_composition(
        section_map=SectionMap(),
        patient_ref=Reference(reference="urn:uuid:p1"),
        device_ref=Reference(reference="urn:uuid:d1"),
        date="2026-01-01T00:00:00+00:00",
        raw_entities=[],
        finding_refs=[],
        diagnosis_refs=[],
    )
    assert comp.extension is None
