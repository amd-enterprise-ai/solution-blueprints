# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import json
from unittest.mock import MagicMock, patch

import httpx
import pytest
from app.judge_client import JudgeError, RubricJudge
from app.orchestrator_client import PredictedDiagnosis
from app.scoring.base import GoldenDdxEntry

FAKE_RUBRIC = {
    "ddx_axes": {
        "completeness": {
            "question": "Are all important diagnoses included?",
            "anchors": {"5": "all present", "1": "major failure"},
        },
        "cleanliness": {"question": "Any irrelevant diagnoses?", "anchors": {"5": "none", "1": "unfocused"}},
        "prioritization": {"question": "Ranked well?", "anchors": {"5": "top", "1": "dangerous"}},
    }
}


async def test_judge_ddx_parses_scores_from_llm_response():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/chat/completions"
        body = json.loads(request.content)
        assert body["model"] == "google/medgemma-27b-it"
        assert "completeness" in body["messages"][0]["content"]
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": '```json\n{"completeness": 4, "cleanliness": 5, "prioritization": 3}\n```'}}
                ]
            },
        )

    transport = httpx.MockTransport(handler)
    judge = RubricJudge(
        llm_base_url="http://fake",
        model="google/medgemma-27b-it",
        rubric=FAKE_RUBRIC,
        transport=transport,
    )

    predicted = [PredictedDiagnosis(name="Lyme disease", confidence=0.8, cui="23502006")]
    golden = [GoldenDdxEntry(rank=1, icd10=["A69.2"], label="Lyme disease", snomed=["23502006"])]

    scores = await judge.judge_ddx(predicted, golden)

    assert scores.completeness == 4
    assert scores.cleanliness == 5
    assert scores.prioritization == 3


async def test_judge_ddx_handles_bare_json_without_fences():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"completeness": 2, "cleanliness": 2, "prioritization": 2}'}}]},
        )

    transport = httpx.MockTransport(handler)
    judge = RubricJudge(llm_base_url="http://fake", model="m", rubric=FAKE_RUBRIC, transport=transport)

    scores = await judge.judge_ddx([], [])

    assert scores.completeness == 2


async def test_judge_ddx_raises_judge_error_on_non_json_response():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"not json")

    transport = httpx.MockTransport(handler)
    judge = RubricJudge(llm_base_url="http://fake", model="m", rubric=FAKE_RUBRIC, transport=transport)

    with pytest.raises(JudgeError, match="non-JSON response body"):
        await judge.judge_ddx([], [])


async def test_judge_ddx_records_generation_with_usage():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"completeness": 4, "cleanliness": 5, "prioritization": 3}'}}],
                "usage": {"prompt_tokens": 20, "completion_tokens": 8, "total_tokens": 28},
            },
        )

    transport = httpx.MockTransport(handler)
    judge = RubricJudge(llm_base_url="http://fake", model="m", rubric=FAKE_RUBRIC, transport=transport)

    mock_generation = MagicMock()
    mock_cm = MagicMock()
    mock_cm.__enter__.return_value = mock_generation
    mock_langfuse_client = MagicMock()
    mock_langfuse_client.start_as_current_observation.return_value = mock_cm

    with patch("app.judge_client.get_client", return_value=mock_langfuse_client):
        scores = await judge.judge_ddx([], [])

    assert scores.completeness == 4
    mock_langfuse_client.start_as_current_observation.assert_called_once()
    call_kwargs = mock_langfuse_client.start_as_current_observation.call_args.kwargs
    assert call_kwargs["as_type"] == "generation"
    assert call_kwargs["name"] == "rubric_judge"
    mock_generation.update.assert_called_once()
    update_kwargs = mock_generation.update.call_args.kwargs
    assert update_kwargs["usage_details"] == {"input_tokens": 20, "output_tokens": 8}


async def test_judge_ddx_still_works_when_langfuse_unavailable():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"completeness": 2, "cleanliness": 2, "prioritization": 2}'}}]},
        )

    transport = httpx.MockTransport(handler)
    judge = RubricJudge(llm_base_url="http://fake", model="m", rubric=FAKE_RUBRIC, transport=transport)

    with patch("app.judge_client.get_client", side_effect=RuntimeError("langfuse unreachable")):
        scores = await judge.judge_ddx([], [])

    assert scores.completeness == 2


async def test_judge_error_propagates_normally_even_with_generation_open():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, content=b"server error")

    transport = httpx.MockTransport(handler)
    judge = RubricJudge(llm_base_url="http://fake", model="m", rubric=FAKE_RUBRIC, transport=transport)

    mock_cm = MagicMock()
    mock_langfuse_client = MagicMock()
    mock_langfuse_client.start_as_current_observation.return_value = mock_cm

    with patch("app.judge_client.get_client", return_value=mock_langfuse_client):
        with pytest.raises(JudgeError):
            await judge.judge_ddx([], [])

    mock_cm.__exit__.assert_called_once()
