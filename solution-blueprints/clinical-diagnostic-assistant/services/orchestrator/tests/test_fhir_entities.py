# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from app.fhir.entities import build_entity_resources
from app.fhir.terminology import ENTITY_METADATA_EXTENSION_URL
from app.schemas import CategorizedEntities, NormalizedEntity
from fhir.resources.R4B.condition import Condition
from fhir.resources.R4B.observation import Observation
from fhir.resources.R4B.procedure import Procedure
from fhir.resources.R4B.reference import Reference

PATIENT_REF = Reference(reference="urn:uuid:test-patient")


def test_a_symptom_becomes_an_observation_with_snomed_coding():
    entities = [NormalizedEntity(canonical="Fatigue", label="SYMPTOM", variants=[], mention_count=1, cui="84229001")]
    categorized = CategorizedEntities(symptoms=["Fatigue"])

    resources = build_entity_resources(entities, categorized, PATIENT_REF)

    assert len(resources) == 1
    obs = resources[0]
    assert isinstance(obs, Observation)
    assert obs.code.text == "Fatigue"
    assert obs.code.coding[0].system == "http://snomed.info/sct"
    assert obs.code.coding[0].code == "84229001"
    assert obs.subject.reference == "urn:uuid:test-patient"
    assert obs.interpretation is None


def test_a_disease_becomes_a_condition_categorized_as_problem_list_item():
    entities = [NormalizedEntity(canonical="Type 2 diabetes", label="DISEASE", variants=[], mention_count=1)]
    categorized = CategorizedEntities(diseases=["Type 2 diabetes"])

    resources = build_entity_resources(entities, categorized, PATIENT_REF)

    assert len(resources) == 1
    cond = resources[0]
    assert isinstance(cond, Condition)
    assert cond.code.text == "Type 2 diabetes"
    assert cond.category[0].coding[0].code == "problem-list-item"
    assert cond.category[0].coding[0].system == "http://terminology.hl7.org/CodeSystem/condition-category"
    # "unconfirmed", never "confirmed": an NER hit only establishes that the term
    # appeared in the note, not that the diagnosis was clinically confirmed.
    assert cond.verificationStatus.coding[0].code == "unconfirmed"
    assert cond.clinicalStatus.coding[0].code == "active"


def test_a_procedure_becomes_a_procedure_resource():
    entities = [NormalizedEntity(canonical="Chest X-ray", label="FINDING", variants=[], mention_count=1)]
    categorized = CategorizedEntities(procedures=["Chest X-ray"])

    resources = build_entity_resources(entities, categorized, PATIENT_REF)

    assert len(resources) == 1
    assert isinstance(resources[0], Procedure)
    assert resources[0].code.text == "Chest X-ray"
    # "unknown", never "completed": the pipeline never establishes that a mentioned
    # procedure was actually carried out.
    assert resources[0].status == "unknown"


def test_a_negated_observation_gets_the_neg_interpretation():
    entities = [NormalizedEntity(canonical="Hemoptysis", label="SYMPTOM", variants=[], mention_count=1, negated=True)]
    categorized = CategorizedEntities(other=["Hemoptysis"])

    resources = build_entity_resources(entities, categorized, PATIENT_REF)

    obs = resources[0]
    assert isinstance(obs, Observation)
    assert obs.interpretation[0].coding[0].code == "NEG"
    assert (
        obs.interpretation[0].coding[0].system == "http://terminology.hl7.org/CodeSystem/v3-ObservationInterpretation"
    )


def test_a_negated_disease_mentioned_in_the_note_becomes_an_observation_with_neg_interpretation():
    # step5_categorize.py's real behavior: negated entities are excluded from the categorization
    # LLM call entirely and always land in the "other" bucket, regardless of their true clinical
    # nature -- so by the time a negated entity reaches this function, there is no reliable way
    # to recover "this was conceptually a disease" from the categorization alone. It maps like
    # any other "other"-bucket entity: Observation + interpretation=NEG, not a refuted Condition.
    entities = [NormalizedEntity(canonical="Diabetes", label="DISEASE", variants=[], mention_count=1, negated=True)]
    categorized = CategorizedEntities(other=["Diabetes"])

    resources = build_entity_resources(entities, categorized, PATIENT_REF)

    obs = resources[0]
    assert isinstance(obs, Observation)
    assert obs.interpretation[0].coding[0].code == "NEG"


def test_a_negated_procedure_mentioned_in_the_note_becomes_an_observation_with_neg_interpretation():
    entities = [NormalizedEntity(canonical="Biopsy", label="FINDING", variants=[], mention_count=1, negated=True)]
    categorized = CategorizedEntities(other=["Biopsy"])

    resources = build_entity_resources(entities, categorized, PATIENT_REF)

    obs = resources[0]
    assert isinstance(obs, Observation)
    assert obs.interpretation[0].coding[0].code == "NEG"


def test_build_disease_condition_helper_marks_a_negated_entity_refuted_if_ever_reached():
    # Defensive coverage for _build_disease_condition's own negation branch, should
    # step5_categorize.py ever preserve category info for negated entities (it does not --
    # see the two tests above for the real pipeline's behavior). This exercises the branch directly via a hypothetical bucket placement the real pipeline
    # would never actually produce for a negated entity.
    entities = [NormalizedEntity(canonical="Diabetes", label="DISEASE", variants=[], mention_count=1, negated=True)]
    categorized = CategorizedEntities(
        diseases=["Diabetes"]
    )  # hypothetical -- real step5 never buckets a negated entity here

    resources = build_entity_resources(entities, categorized, PATIENT_REF)

    cond = resources[0]
    assert isinstance(cond, Condition)
    assert cond.verificationStatus.coding[0].code == "refuted"
    assert cond.clinicalStatus.coding[0].code == "active"


def test_build_procedure_helper_marks_a_negated_entity_not_done_if_ever_reached():
    entities = [NormalizedEntity(canonical="Biopsy", label="FINDING", variants=[], mention_count=1, negated=True)]
    categorized = CategorizedEntities(procedures=["Biopsy"])  # hypothetical, same caveat as above

    resources = build_entity_resources(entities, categorized, PATIENT_REF)

    proc = resources[0]
    assert isinstance(proc, Procedure)
    assert proc.status == "not-done"


def test_an_entity_with_no_cui_gets_a_text_only_codeable_concept():
    entities = [NormalizedEntity(canonical="Fatigue", label="SYMPTOM", variants=[], mention_count=1, cui=None)]
    categorized = CategorizedEntities(symptoms=["Fatigue"])

    resources = build_entity_resources(entities, categorized, PATIENT_REF)

    assert resources[0].code.text == "Fatigue"
    assert resources[0].code.coding is None


def test_an_entity_missing_from_every_category_bucket_defaults_to_observation():
    # Defensive: step5_categorize.py's own safety net always places every entity
    # somewhere, but this function must not crash if that ever isn't true.
    entities = [NormalizedEntity(canonical="Mystery finding", label="FINDING", variants=[], mention_count=1)]
    categorized = CategorizedEntities()  # empty -- "Mystery finding" appears nowhere

    resources = build_entity_resources(entities, categorized, PATIENT_REF)

    assert len(resources) == 1
    assert isinstance(resources[0], Observation)

    ext = resources[0].extension[0]
    bucket_field = next(s for s in ext.extension if s.url == "bucket")
    assert bucket_field.valueString == "uncategorized"


def test_returns_empty_list_for_no_entities():
    assert build_entity_resources([], CategorizedEntities(), PATIENT_REF) == []


def test_build_entity_resources_attaches_nlp_metadata_extension_to_every_resource():
    entity = NormalizedEntity(
        canonical="Fatigue", label="SYMPTOM", variants=["fatigue", "tired"], mention_count=2, negated=False
    )
    categorized = CategorizedEntities(symptoms=["Fatigue"])
    resources = build_entity_resources([entity], categorized, PATIENT_REF)
    ext = resources[0].extension[0]
    assert ext.url == ENTITY_METADATA_EXTENSION_URL
    sub = {s.url: s for s in ext.extension}
    assert sub["label"].valueString == "SYMPTOM"
    assert sub["mentionCount"].valueInteger == 2
    assert sub["bucket"].valueString == "symptoms"
    variants = [s.valueString for s in ext.extension if s.url == "variant"]
    assert variants == ["fatigue", "tired"]


def test_build_entity_resources_metadata_bucket_matches_dispatch_for_diseases_and_procedures():
    disease = NormalizedEntity(
        canonical="Lyme disease", label="DISEASE", variants=["lyme disease"], mention_count=1, negated=False
    )
    procedure = NormalizedEntity(
        canonical="Knee X-ray", label="PROCEDURE", variants=["knee x-ray"], mention_count=1, negated=False
    )
    categorized = CategorizedEntities(diseases=["Lyme disease"], procedures=["Knee X-ray"])
    resources = build_entity_resources([disease, procedure], categorized, PATIENT_REF)
    disease_ext = {s.url: s for s in resources[0].extension[0].extension}
    procedure_ext = {s.url: s for s in resources[1].extension[0].extension}
    assert isinstance(resources[0], Condition)
    assert isinstance(resources[1], Procedure)
    assert disease_ext["bucket"].valueString == "diseases"
    assert procedure_ext["bucket"].valueString == "procedures"
