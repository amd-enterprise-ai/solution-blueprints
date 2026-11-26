# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Patient and Device resolution for the FHIR response Bundle.

Both functions return a (Reference, resource-or-None) pair. When the second
element is not None, the CALLER (bundle_builder.py) is responsible for adding
it as its own peer entry in the Bundle, with `fullUrl` equal to the returned
Reference's `.reference` string -- this is a `urn:uuid:` peer-entry reference,
not FHIR's `.contained` mechanism. `.contained` only resolves against the
resource that directly contains it, which doesn't work here: multiple
sibling resources (Observation, Condition, DiagnosticReport, Provenance, ...)
all need to reference the SAME Patient and the SAME Device, so both must be
independent, referenceable Bundle entries.
"""

from __future__ import annotations

from typing import Optional, Tuple
from uuid import uuid4

from fhir.resources.R4B.device import Device
from fhir.resources.R4B.patient import Patient
from fhir.resources.R4B.reference import Reference


def resolve_patient(patient_reference: Optional[str]) -> Tuple[Reference, Optional[Patient]]:
    if patient_reference:
        return Reference(reference=patient_reference), None
    patient_id = str(uuid4())
    patient = Patient(id=patient_id)
    return Reference(reference=f"urn:uuid:{patient_id}"), patient


def build_device() -> Tuple[Reference, Device]:
    device_id = str(uuid4())
    device = Device(
        id=device_id,
        deviceName=[{"name": "Clinical Diagnostic Assistant Orchestrator", "type": "manufacturer-name"}],
    )
    return Reference(reference=f"urn:uuid:{device_id}"), device
