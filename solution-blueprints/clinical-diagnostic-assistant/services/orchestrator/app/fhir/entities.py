# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Maps NormalizedEntity + the LLM's categorized_entities bucket onto the FHIR
resource FHIR actually intends for that kind of clinical fact -- not a single
generic shape for everything. See docs/FHIR_API_REFERENCE.md ("Entity
resources") for the reasoning.
"""

from __future__ import annotations

from typing import List, Union

from app.fhir.terminology import (
    CONDITION_CATEGORY_SYSTEM,
    CONDITION_CLINICAL_SYSTEM,
    CONDITION_VER_STATUS_SYSTEM,
    ENTITY_METADATA_EXTENSION_URL,
    OBSERVATION_INTERPRETATION_SYSTEM,
    SNOMED_SYSTEM,
)
from app.schemas import CategorizedEntities, NormalizedEntity
from fhir.resources.R4B.codeableconcept import CodeableConcept
from fhir.resources.R4B.coding import Coding
from fhir.resources.R4B.condition import Condition
from fhir.resources.R4B.extension import Extension
from fhir.resources.R4B.observation import Observation
from fhir.resources.R4B.procedure import Procedure
from fhir.resources.R4B.reference import Reference

_DISEASE_BUCKET = "diseases"
_PROCEDURE_BUCKET = "procedures"


def _category_for(canonical: str, categorized: CategorizedEntities) -> str:
    for bucket in ("diseases", "procedures", "symptoms", "findings", "other"):
        if canonical in getattr(categorized, bucket):
            return bucket
    # Distinct from the real "other" bucket -- step5_categorize.py's own "other" is a genuine
    # clinical category shown to the end user; this path means the entity fell through EVERY
    # bucket (a step5 safety-net failure), which must not silently masquerade as "other" and
    # leak into that same user-facing display. See app.fhir.entities' wire consumer in
    # services/ui/frontend/src/utils/fhirBundle.ts, which drops this sentinel from
    # categorized_entities entirely while still keeping the entity in entities_normalized.
    return "uncategorized"  # defensive fallback -- see test_an_entity_missing_from_every_category_bucket_defaults_to_observation


def _code(entity: NormalizedEntity) -> CodeableConcept:
    if entity.cui:
        return CodeableConcept(
            text=entity.canonical,
            coding=[Coding(system=SNOMED_SYSTEM, code=entity.cui, display=entity.canonical)],
        )
    return CodeableConcept(text=entity.canonical)


def _build_observation(entity: NormalizedEntity, patient_ref: Reference) -> Observation:
    obs = Observation(status="final", code=_code(entity), subject=patient_ref)
    if entity.negated:
        obs.interpretation = [CodeableConcept(coding=[Coding(system=OBSERVATION_INTERPRETATION_SYSTEM, code="NEG")])]
    return obs


def _build_disease_condition(entity: NormalizedEntity, patient_ref: Reference) -> Condition:
    # "unconfirmed", not "confirmed": an NER hit means the term appeared in the note,
    # which is not the same as the diagnosis having been clinically confirmed.
    ver_status_code = "refuted" if entity.negated else "unconfirmed"
    return Condition(
        code=_code(entity),
        subject=patient_ref,
        category=[CodeableConcept(coding=[Coding(system=CONDITION_CATEGORY_SYSTEM, code="problem-list-item")])],
        verificationStatus=CodeableConcept(coding=[Coding(system=CONDITION_VER_STATUS_SYSTEM, code=ver_status_code)]),
        # FHIR con-5: clinicalStatus SHALL be present for a problem-list-item Condition whose
        # verificationStatus isn't entered-in-error -- ver_status_code above is always either
        # "unconfirmed" or "refuted", never that, so this is unconditionally required, not
        # optional. "active": this only tracks whether the entity is a live clinical concern,
        # independent of verificationStatus -- matches build_diagnosis_resources' own condition.
        clinicalStatus=CodeableConcept(coding=[Coding(system=CONDITION_CLINICAL_SYSTEM, code="active")]),
    )


def _build_procedure(entity: NormalizedEntity, patient_ref: Reference) -> Procedure:
    return Procedure(
        # "unknown", not "completed": the pipeline established only that the procedure
        # was mentioned, never that it was actually carried out.
        status="not-done" if entity.negated else "unknown",
        code=_code(entity),
        subject=patient_ref,
    )


def _metadata_extension(entity: NormalizedEntity, bucket: str) -> Extension:
    sub = [
        Extension(url="label", valueString=entity.label),
        Extension(url="mentionCount", valueInteger=entity.mention_count),
        Extension(url="bucket", valueString=bucket),
    ]
    sub.extend(Extension(url="variant", valueString=v) for v in entity.variants)
    return Extension(url=ENTITY_METADATA_EXTENSION_URL, extension=sub)


def build_entity_resources(
    entities: List[NormalizedEntity],
    categorized: CategorizedEntities,
    patient_ref: Reference,
) -> List[Union[Observation, Condition, Procedure]]:
    resources: List[Union[Observation, Condition, Procedure]] = []
    for entity in entities:
        bucket = _category_for(entity.canonical, categorized)
        if bucket == _DISEASE_BUCKET:
            resource = _build_disease_condition(entity, patient_ref)
        elif bucket == _PROCEDURE_BUCKET:
            resource = _build_procedure(entity, patient_ref)
        else:
            resource = _build_observation(entity, patient_ref)
        resource.extension = [_metadata_extension(entity, bucket)]
        resources.append(resource)
    return resources
