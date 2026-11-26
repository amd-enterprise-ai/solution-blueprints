# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from app.fhir.bundle_builder import build_analysis_bundle
from app.schemas import AnalyzeResponse, CategorizedEntities, Diagnosis, NormalizedEntity
from fhir.resources.R4B.bundle import Bundle
from fhir.resources.R4B.composition import Composition
from fhir.resources.R4B.condition import Condition
from fhir.resources.R4B.diagnosticreport import DiagnosticReport
from fhir.resources.R4B.observation import Observation
from fhir.resources.R4B.patient import Patient
from fhir.resources.R4B.procedure import Procedure
from fhir.resources.R4B.provenance import Provenance
from fhir.resources.R4B.riskassessment import RiskAssessment
from tests.fhir_validation import assert_conforms


def _minimal_response() -> AnalyzeResponse:
    return AnalyzeResponse(
        entities_raw=[],
        entities_normalized=[NormalizedEntity(canonical="Fatigue", label="SYMPTOM", variants=[], mention_count=1)],
        categorized_entities=CategorizedEntities(symptoms=["Fatigue"]),
        diagnoses=[Diagnosis(name="Lyme Disease", confidence=0.8, evidence=["rash"], cui="23502006")],
    )


def test_bundle_is_a_document_bundle_with_composition_first():
    bundle = build_analysis_bundle(_minimal_response(), patient_reference=None)

    assert isinstance(bundle, Bundle)
    assert bundle.type == "document"
    assert isinstance(bundle.entry[0].resource, Composition)


def test_every_entry_has_a_matching_full_url():
    bundle = build_analysis_bundle(_minimal_response(), patient_reference=None)

    for entry in bundle.entry:
        assert entry.fullUrl is not None
        assert entry.fullUrl == f"urn:uuid:{entry.resource.id}"


def test_synthesizes_an_anonymous_patient_when_none_supplied():
    bundle = build_analysis_bundle(_minimal_response(), patient_reference=None)

    patients = [e.resource for e in bundle.entry if isinstance(e.resource, Patient)]
    assert len(patients) == 1
    assert patients[0].name is None


def test_uses_caller_supplied_patient_reference_without_adding_a_patient_entry():
    bundle = build_analysis_bundle(_minimal_response(), patient_reference="Patient/123")

    patients = [e.resource for e in bundle.entry if isinstance(e.resource, Patient)]
    assert patients == []
    obs = next(e.resource for e in bundle.entry if isinstance(e.resource, Observation))
    assert obs.subject.reference == "Patient/123"


def test_bundle_contains_one_observation_condition_and_risk_assessment_and_diagnosticreport_and_provenance():
    bundle = build_analysis_bundle(_minimal_response(), patient_reference=None)

    kinds = [type(e.resource) for e in bundle.entry]
    assert kinds.count(Observation) == 1
    assert kinds.count(Condition) == 1
    assert kinds.count(RiskAssessment) == 1
    assert kinds.count(DiagnosticReport) == 1
    assert kinds.count(Provenance) == 1


def test_diagnostic_report_result_references_only_observations():
    bundle = build_analysis_bundle(_minimal_response(), patient_reference=None)

    report = next(e.resource for e in bundle.entry if isinstance(e.resource, DiagnosticReport))
    obs = next(e.resource for e in bundle.entry if isinstance(e.resource, Observation))
    assert [r.reference for r in report.result] == [f"urn:uuid:{obs.id}"]


def test_diagnostic_report_conclusion_names_the_top_diagnosis():
    bundle = build_analysis_bundle(_minimal_response(), patient_reference=None)

    report = next(e.resource for e in bundle.entry if isinstance(e.resource, DiagnosticReport))
    assert "Lyme Disease" in report.conclusion
    assert report.conclusionCode[0].text == "Lyme Disease"


def test_diagnostic_report_has_no_conclusion_when_there_are_no_diagnoses():
    response = _minimal_response()
    response.diagnoses = []

    bundle = build_analysis_bundle(response, patient_reference=None)

    report = next(e.resource for e in bundle.entry if isinstance(e.resource, DiagnosticReport))
    assert report.conclusion is None
    assert report.conclusionCode is None


def test_multiple_entities_get_distinct_full_urls():
    response = AnalyzeResponse(
        entities_raw=[],
        entities_normalized=[
            NormalizedEntity(canonical="Fatigue", label="SYMPTOM", variants=[], mention_count=1),
            NormalizedEntity(canonical="Fever", label="SYMPTOM", variants=[], mention_count=1),
        ],
        categorized_entities=CategorizedEntities(symptoms=["Fatigue", "Fever"]),
        diagnoses=[],
    )

    bundle = build_analysis_bundle(response, patient_reference=None)

    observation_entries = [e for e in bundle.entry if isinstance(e.resource, Observation)]
    assert len(observation_entries) == 2
    full_urls = [e.fullUrl for e in observation_entries]
    assert len(set(full_urls)) == 2, "two distinct Observations must not share a fullUrl"
    assert all(url != "urn:uuid:None" for url in full_urls)


def test_provenance_targets_composition_and_diagnostic_report():
    bundle = build_analysis_bundle(_minimal_response(), patient_reference=None)

    prov = next(e.resource for e in bundle.entry if isinstance(e.resource, Provenance))
    comp = next(e.resource for e in bundle.entry if isinstance(e.resource, Composition))
    report = next(e.resource for e in bundle.entry if isinstance(e.resource, DiagnosticReport))
    targets = {r.reference for r in prov.target}
    assert targets == {f"urn:uuid:{comp.id}", f"urn:uuid:{report.id}"}
    assert prov.agent[0].type.coding[0].code == "author"


def test_bundle_carries_an_identifier_with_a_system_and_a_value():
    # R4B invariant bdl-9: a document Bundle must have an identifier.
    bundle = build_analysis_bundle(_minimal_response(), patient_reference=None)

    assert bundle.identifier is not None
    assert bundle.identifier.system
    assert bundle.identifier.value


def test_two_bundles_do_not_share_an_identifier_value():
    a = build_analysis_bundle(_minimal_response(), patient_reference=None)
    b = build_analysis_bundle(_minimal_response(), patient_reference=None)

    assert a.identifier.value != b.identifier.value


def test_every_resource_kind_is_reachable_from_the_composition():
    # Disease Conditions, Procedures, RiskAssessments and the DiagnosticReport
    # must all be discoverable via Composition.section even though
    # DiagnosticReport.result only references Observations.
    response = AnalyzeResponse(
        entities_raw=[],
        entities_normalized=[
            NormalizedEntity(canonical="Fatigue", label="SYMPTOM", variants=[], mention_count=1),
            NormalizedEntity(canonical="Type 2 diabetes", label="DISEASE", variants=[], mention_count=1),
            NormalizedEntity(canonical="Chest X-ray", label="FINDING", variants=[], mention_count=1),
        ],
        categorized_entities=CategorizedEntities(
            symptoms=["Fatigue"], diseases=["Type 2 diabetes"], procedures=["Chest X-ray"]
        ),
        diagnoses=[Diagnosis(name="Lyme Disease", confidence=0.8, evidence=["rash"], cui="23502006")],
    )

    bundle = build_analysis_bundle(response, patient_reference=None)

    comp = next(e.resource for e in bundle.entry if isinstance(e.resource, Composition))
    indexed = {r.reference for s in comp.section for r in (s.entry or [])}

    disease_cond = next(
        e.resource
        for e in bundle.entry
        if isinstance(e.resource, Condition) and e.resource.category[0].coding[0].code == "problem-list-item"
    )
    procedure = next(e.resource for e in bundle.entry if isinstance(e.resource, Procedure))
    report = next(e.resource for e in bundle.entry if isinstance(e.resource, DiagnosticReport))
    risk = next(e.resource for e in bundle.entry if isinstance(e.resource, RiskAssessment))

    assert f"urn:uuid:{disease_cond.id}" in indexed
    assert f"urn:uuid:{procedure.id}" in indexed
    assert f"urn:uuid:{report.id}" in indexed
    assert f"urn:uuid:{risk.id}" in indexed
    # DiagnosticReport.result must still only reference Observations.
    obs = next(e.resource for e in bundle.entry if isinstance(e.resource, Observation))
    assert [r.reference for r in report.result] == [f"urn:uuid:{obs.id}"]


def test_two_diagnoses_get_distinct_risk_assessment_ids_and_the_report_is_identified():
    # Guards the id-assignment ordering: every RiskAssessment must get its own uuid
    # (not share one, and not stay None), and report.id must be set before the
    # Composition/Provenance reference it.
    response = AnalyzeResponse(
        entities_raw=[],
        entities_normalized=[NormalizedEntity(canonical="Fatigue", label="SYMPTOM", variants=[], mention_count=1)],
        categorized_entities=CategorizedEntities(symptoms=["Fatigue"]),
        diagnoses=[
            Diagnosis(name="Lyme Disease", confidence=0.8, evidence=["rash"], cui="23502006"),
            Diagnosis(name="Rheumatoid Arthritis", confidence=0.4, evidence=["joint pain"], cui="69896004"),
        ],
    )

    bundle = build_analysis_bundle(response, patient_reference=None)

    risk_entries = [e for e in bundle.entry if isinstance(e.resource, RiskAssessment)]
    assert len(risk_entries) == 2
    risk_ids = [e.resource.id for e in risk_entries]
    assert all(rid is not None for rid in risk_ids)
    assert len(set(risk_ids)) == 2
    assert len({e.fullUrl for e in risk_entries}) == 2

    # Each RiskAssessment points at its OWN Condition, not a shared or stale one.
    condition_ids = {
        e.resource.id
        for e in bundle.entry
        if isinstance(e.resource, Condition) and e.resource.category[0].coding[0].code == "encounter-diagnosis"
    }
    referenced = {e.resource.condition.reference.removeprefix("urn:uuid:") for e in risk_entries}
    assert referenced == condition_ids
    assert len(referenced) == 2

    report = next(e.resource for e in bundle.entry if isinstance(e.resource, DiagnosticReport))
    assert report.id is not None
    assert_conforms(bundle)


def test_the_full_bundle_round_trips_through_its_own_json():
    bundle = build_analysis_bundle(_minimal_response(), patient_reference=None)
    assert_conforms(bundle)
    for entry in bundle.entry:
        assert_conforms(entry.resource)
