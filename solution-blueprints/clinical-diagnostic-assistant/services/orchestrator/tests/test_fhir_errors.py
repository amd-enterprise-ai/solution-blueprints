# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from app.fhir.errors import build_error_outcome, build_intake_gate_outcome
from app.schemas import IntakeGateResult, IntakeGateVerdict
from fhir.resources.R4B.operationoutcome import OperationOutcome


def test_build_error_outcome_sets_severity_code_and_text():
    outcome = build_error_outcome(severity="error", code="invalid", text="note must not be empty")

    assert isinstance(outcome, OperationOutcome)
    assert outcome.issue[0].severity == "error"
    assert outcome.issue[0].code == "invalid"
    assert outcome.issue[0].details.text == "note must not be empty"


def test_build_intake_gate_outcome_is_informational():
    result = IntakeGateResult(verdict=IntakeGateVerdict.INSUFFICIENT, reason="Too sparse to reason over.")

    outcome = build_intake_gate_outcome(result)

    assert outcome.issue[0].severity == "information"
    assert outcome.issue[0].details.text == "Too sparse to reason over."


def test_build_intake_gate_outcome_carries_the_verdict_as_a_coded_extension():
    result = IntakeGateResult(verdict=IntakeGateVerdict.OFF_TOPIC, reason="Not a clinical note.")

    outcome = build_intake_gate_outcome(result)

    ext = outcome.issue[0].extension[0]
    assert ext.url.endswith("/StructureDefinition/intake-gate-verdict")
    assert ext.valueCode == "off_topic"
