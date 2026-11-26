# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from app.fhir.patient_device import build_device, resolve_patient


def test_resolve_patient_passes_through_a_caller_supplied_reference():
    ref, new_resource = resolve_patient("Patient/123")

    assert ref.reference == "Patient/123"
    assert new_resource is None


def test_resolve_patient_synthesizes_an_anonymous_patient_when_absent():
    ref, new_resource = resolve_patient(None)

    assert new_resource is not None
    assert new_resource.resource_type == "Patient"
    # No identifying data of any kind on the synthesized resource.
    assert new_resource.name is None
    assert new_resource.birthDate is None
    assert new_resource.identifier is None
    # The reference must point at THIS resource via its own id, using the
    # urn:uuid scheme (a peer Bundle entry, not a `contained` resource --
    # `contained` only resolves within its OWN containing resource, and
    # multiple sibling resources need to reference the same Patient).
    assert ref.reference == f"urn:uuid:{new_resource.id}"


def test_resolve_patient_generates_a_fresh_id_each_call():
    _, p1 = resolve_patient(None)
    _, p2 = resolve_patient(None)

    assert p1.id != p2.id


def test_build_device_identifies_the_pipeline():
    ref, device = build_device()

    assert device.resource_type == "Device"
    assert device.deviceName[0].name == "Clinical Diagnostic Assistant Orchestrator"
    assert ref.reference == f"urn:uuid:{device.id}"
