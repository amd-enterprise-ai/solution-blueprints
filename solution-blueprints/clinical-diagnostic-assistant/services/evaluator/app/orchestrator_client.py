# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

from typing import Any, Dict, List, Optional

import httpx
from pydantic import BaseModel


class OrchestratorError(Exception):
    """Raised when the orchestrator's /Composition/$analyze-note call fails (non-2xx or
    connection error). The eval runner catches this per-item, never lets it
    abort a whole run."""


class PredictedDiagnosis(BaseModel):
    name: str
    cui: Optional[str] = None
    confidence: float
    evidence: List[str] = []
    reasoning: Optional[str] = None


class IntakeGateInfo(BaseModel):
    verdict: str
    reason: str


class AnalyzeResult(BaseModel):
    diagnoses: List[PredictedDiagnosis]
    intake_gate: Optional[IntakeGateInfo] = None
    raw: Dict[str, Any]


class OrchestratorClient:
    """Thin async client for the orchestrator's POST /Composition/$analyze-note. `transport` is
    exposed for tests (httpx.MockTransport); production code omits it and
    httpx uses a real connection."""

    def __init__(self, base_url: str, timeout: float = 300.0, transport: Optional[httpx.BaseTransport] = None) -> None:
        self._client = httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=timeout, transport=transport)

    async def analyze(self, text: str) -> AnalyzeResult:
        try:
            resp = await self._client.post(
                "/Composition/$analyze-note",
                json={"resourceType": "Parameters", "parameter": [{"name": "note", "valueString": text}]},
                headers={"X-Trace-Environment": "evaluation"},
            )
        except httpx.HTTPError as exc:
            raise OrchestratorError(f"Connection error calling $analyze-note: {exc}") from exc

        if resp.status_code >= 400:
            raise OrchestratorError(f"$analyze-note returned HTTP {resp.status_code}: {resp.text[:300]}")

        data = resp.json()

        if data.get("resourceType") == "OperationOutcome":
            issue = data["issue"][0]
            verdict_ext = next(
                (e for e in issue.get("extension", []) if e["url"].endswith("/intake-gate-verdict")), None
            )
            intake_gate = IntakeGateInfo(
                verdict=verdict_ext["valueCode"] if verdict_ext else "unknown",
                reason=issue.get("details", {}).get("text", ""),
            )
            return AnalyzeResult(diagnoses=[], intake_gate=intake_gate, raw=data)

        conditions = {
            e["resource"]["id"]: e["resource"]
            for e in data.get("entry", [])
            if e["resource"]["resourceType"] == "Condition"
        }
        diagnoses = []
        for entry in data.get("entry", []):
            resource = entry["resource"]
            if resource["resourceType"] != "RiskAssessment":
                continue
            condition_ref = resource.get("condition", {}).get("reference", "")
            condition = conditions.get(condition_ref.replace("urn:uuid:", ""))
            if condition is None:
                continue
            code = condition.get("code", {})
            prediction = (resource.get("prediction") or [{}])[0]
            diagnoses.append(
                PredictedDiagnosis(
                    name=code.get("text", ""),
                    cui=(code.get("coding") or [{}])[0].get("code"),
                    confidence=prediction.get("probabilityDecimal", 0.0),
                    evidence=[
                        c["text"] for e in condition.get("evidence", []) for c in e.get("code", []) if "text" in c
                    ],
                    reasoning=prediction.get("rationale"),
                )
            )

        return AnalyzeResult(diagnoses=diagnoses, intake_gate=None, raw=data)

    async def close(self) -> None:
        await self._client.aclose()
