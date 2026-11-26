# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Calls the same self-hosted medgemma OpenAI-compatible chat endpoint the
orchestrator's own LLMClient uses (services/orchestrator/app/clients/llm_client.py),
with a judge-specific prompt built from the dataset's own rubric.json -- so the
rubric text that's actually scored against always matches the rubric text a
human reviewer sees, with no risk of drift from a duplicated copy.
"""
from __future__ import annotations

import json
import logging
import re
import sys
from typing import Any, Dict, List, Optional

import httpx
from langfuse import get_client

from .orchestrator_client import PredictedDiagnosis
from .scoring.base import DdxRubricScores, GoldenDdxEntry

logger = logging.getLogger(__name__)


class JudgeError(Exception):
    """Raised when the judge LLM call fails or returns unparsable content."""


class _SafeGeneration:
    """Wraps a Langfuse generation observation defensively. .update() and close() never raise --
    a Langfuse-side failure can never affect a real judge call's result. Only the SETUP (starting
    the observation) is guarded here; the actual LLM call happens entirely outside this class, so
    a real JudgeError is never mistaken for a tracing failure."""

    def __init__(self, name: str, model: str, prompt: str) -> None:
        self._cm = None
        self._obs = None
        try:
            self._cm = get_client().start_as_current_observation(
                as_type="generation", name=name, model=model, input=prompt
            )
            self._obs = self._cm.__enter__()
        except Exception as exc:
            logger.warning("[Judge] Failed to start Langfuse generation '%s': %s", name, exc)
            self._cm = None
            self._obs = None

    def update(self, **kwargs) -> None:
        if self._obs is None:
            return
        try:
            self._obs.update(**kwargs)
        except Exception as exc:
            logger.warning("[Judge] Failed to update Langfuse generation: %s", exc)

    def close(self, exc_info=None) -> None:
        if self._cm is None:
            return
        try:
            self._cm.__exit__(*(exc_info or (None, None, None)))
        except Exception as exc:
            logger.warning("[Judge] Failed to close Langfuse generation: %s", exc)


class RubricJudge:
    def __init__(
        self,
        llm_base_url: str,
        model: str,
        rubric: Dict[str, Any],
        timeout: float = 120.0,
        transport: Optional[httpx.BaseTransport] = None,
    ) -> None:
        self._base_url = llm_base_url.rstrip("/")
        self._model = model
        self._rubric = rubric
        self._client = httpx.AsyncClient(timeout=timeout, transport=transport)

    async def judge_ddx(
        self,
        predicted: List[PredictedDiagnosis],
        golden: List[GoldenDdxEntry],
    ) -> DdxRubricScores:
        prompt = self._build_prompt(predicted, golden)
        generation = _SafeGeneration("rubric_judge", self._model, prompt)
        try:
            resp = await self._client.post(
                f"{self._base_url}/v1/chat/completions",
                json={
                    "model": self._model,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.0,
                    "max_tokens": 256,
                },
            )
        except httpx.HTTPError as exc:
            generation.close(sys.exc_info())
            raise JudgeError(f"Connection error calling judge LLM: {exc}") from exc

        if resp.status_code >= 400:
            generation.update(level="ERROR", status_message=f"HTTP {resp.status_code}")
            generation.close()
            raise JudgeError(f"Judge LLM returned HTTP {resp.status_code}: {resp.text[:300]}")

        try:
            data = resp.json()
        except Exception as exc:
            generation.close(sys.exc_info())
            raise JudgeError(f"Judge LLM returned non-JSON response body: {exc}") from exc

        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            generation.close(sys.exc_info())
            raise JudgeError(f"Unexpected judge LLM response schema: {exc}") from exc

        usage = data.get("usage")
        usage_details = (
            {"input_tokens": usage.get("prompt_tokens"), "output_tokens": usage.get("completion_tokens")}
            if usage
            else None
        )
        generation.update(output=content, usage_details=usage_details)
        generation.close()

        parsed = self._parse_json(content)
        try:
            return DdxRubricScores(
                completeness=int(parsed["completeness"]),
                cleanliness=int(parsed["cleanliness"]),
                prioritization=int(parsed["prioritization"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise JudgeError(f"Judge LLM response missing/invalid rubric scores: {parsed}") from exc

    def _build_prompt(self, predicted: List[PredictedDiagnosis], golden: List[GoldenDdxEntry]) -> str:
        predicted_lines = "\n".join(f"- {d.name} (confidence {d.confidence:.2f})" for d in predicted) or "(none)"
        golden_sorted = sorted(golden, key=lambda g: g.rank)
        golden_lines = "\n".join(f"- {g.label} (rank {g.rank})" for g in golden_sorted) or "(none)"

        axis_blocks = []
        for axis_name, axis in self._rubric["ddx_axes"].items():
            anchors = "\n".join(
                f"{score}: {text}" for score, text in sorted(axis["anchors"].items(), key=lambda kv: -int(kv[0]))
            )
            axis_blocks.append(f"### {axis_name} (score 1-5, higher is better)\n{axis['question']}\n{anchors}")
        axis_text = "\n\n".join(axis_blocks)

        return (
            "You are scoring a predicted clinical differential diagnosis list against a "
            "reference differential, using three fixed rubric axes.\n\n"
            f"Predicted differential diagnoses:\n{predicted_lines}\n\n"
            f"Reference (golden) differential diagnoses:\n{golden_lines}\n\n"
            f"{axis_text}\n\n"
            "Return ONLY a JSON object with integer scores 1-5 for each axis, nothing else, "
            'e.g.: {"completeness": 4, "cleanliness": 5, "prioritization": 3}'
        )

    @staticmethod
    def _parse_json(raw: str) -> Any:
        cleaned = raw.strip()
        cleaned = re.sub(r"^```(?:json)?\s*\n?", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\n?```\s*$", "", cleaned).strip()
        try:
            return json.loads(cleaned)
        except json.JSONDecodeError as exc:
            raise JudgeError(f"Judge LLM returned content that could not be parsed as JSON: {raw[:300]}") from exc

    async def close(self) -> None:
        await self._client.aclose()
