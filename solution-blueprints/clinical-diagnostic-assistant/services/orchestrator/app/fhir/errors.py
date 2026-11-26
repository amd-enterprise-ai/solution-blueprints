# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
OperationOutcome builders for the FHIR operation's error and rejection responses.
See docs/FHIR_API_REFERENCE.md ("Response: rejected input") for the
HTTP-status-to-issue mapping this pairs with in main.py, and for why
intake-gate rejection is `severity: information` rather than an error.
"""

from __future__ import annotations

from app.fhir.terminology import INTAKE_VERDICT_EXTENSION_URL
from app.schemas import IntakeGateResult
from fhir.resources.R4B.extension import Extension
from fhir.resources.R4B.operationoutcome import OperationOutcome, OperationOutcomeIssue


def build_error_outcome(severity: str, code: str, text: str) -> OperationOutcome:
    return OperationOutcome(issue=[OperationOutcomeIssue(severity=severity, code=code, details={"text": text})])


def build_intake_gate_outcome(gate_result: IntakeGateResult) -> OperationOutcome:
    return OperationOutcome(
        issue=[
            OperationOutcomeIssue(
                severity="information",
                code="informational",
                details={"text": gate_result.reason},
                extension=[Extension(url=INTAKE_VERDICT_EXTENSION_URL, valueCode=gate_result.verdict.value)],
            )
        ]
    )
