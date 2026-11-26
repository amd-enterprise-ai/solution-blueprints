# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import httpx
import pytest
from app.orchestrator_client import OrchestratorClient, OrchestratorError


async def test_analyze_parses_diagnoses_from_a_fhir_bundle():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "resourceType": "Bundle",
                "type": "document",
                "entry": [
                    {
                        "fullUrl": "urn:uuid:cond1",
                        "resource": {
                            "resourceType": "Condition",
                            "id": "cond1",
                            "code": {
                                "text": "Lyme Disease",
                                "coding": [{"system": "http://snomed.info/sct", "code": "23502006"}],
                            },
                            "evidence": [{"code": [{"text": "bull's-eye rash"}]}],
                        },
                    },
                    {
                        "fullUrl": "urn:uuid:risk1",
                        "resource": {
                            "resourceType": "RiskAssessment",
                            "id": "risk1",
                            "condition": {"reference": "urn:uuid:cond1"},
                            "prediction": [{"probabilityDecimal": 0.8, "rationale": "classic triad"}],
                        },
                    },
                ],
            },
        )

    transport = httpx.MockTransport(handler)
    client = OrchestratorClient(base_url="http://fake", transport=transport)

    result = await client.analyze("some note text")

    assert len(result.diagnoses) == 1
    assert result.diagnoses[0].name == "Lyme Disease"
    assert result.diagnoses[0].cui == "23502006"
    assert result.diagnoses[0].confidence == 0.8
    assert result.diagnoses[0].evidence == ["bull's-eye rash"]
    assert result.diagnoses[0].reasoning == "classic triad"
    assert result.intake_gate is None


async def test_analyze_raises_on_error_response():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "boom", "stage": "llm", "detail": "timeout"})

    transport = httpx.MockTransport(handler)
    client = OrchestratorClient(base_url="http://fake", transport=transport)

    with pytest.raises(OrchestratorError):
        await client.analyze("some note text")


async def test_analyze_parses_intake_gate_when_present():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "resourceType": "OperationOutcome",
                "issue": [
                    {
                        "severity": "information",
                        "code": "informational",
                        "details": {"text": "This is a recipe, not a clinical case."},
                        "extension": [
                            {
                                "url": "http://aimsb-clinical-diagnostic-assistant.example/fhir/StructureDefinition/intake-gate-verdict",
                                "valueCode": "off_topic",
                            }
                        ],
                    }
                ],
            },
        )

    transport = httpx.MockTransport(handler)
    client = OrchestratorClient(base_url="http://fake", transport=transport)

    result = await client.analyze("some note text")

    assert result.intake_gate is not None
    assert result.intake_gate.verdict == "off_topic"
    assert result.intake_gate.reason == "This is a recipe, not a clinical case."


async def test_analyze_leaves_intake_gate_none_when_absent():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"resourceType": "Bundle", "type": "document", "entry": []},
        )

    transport = httpx.MockTransport(handler)
    client = OrchestratorClient(base_url="http://fake", transport=transport)

    result = await client.analyze("some note text")

    assert result.intake_gate is None


async def test_analyze_sends_evaluation_trace_environment_header():
    captured_headers = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured_headers.update(request.headers)
        return httpx.Response(
            200,
            json={"resourceType": "Bundle", "type": "document", "entry": []},
        )

    transport = httpx.MockTransport(handler)
    client = OrchestratorClient(base_url="http://fake", transport=transport)

    await client.analyze("some note text")

    assert captured_headers.get("x-trace-environment") == "evaluation"
