# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from unittest.mock import AsyncMock

import pytest
from app.clients.llm_client import LLMClient


@pytest.mark.asyncio
async def test_returns_none_when_verdict_is_sufficient():
    from app.pipeline.step0_intake_gate import check_intake_sufficiency

    client = AsyncMock(spec=LLMClient)
    client.chat_json.return_value = {"verdict": "sufficient", "reason": ""}

    result = await check_intake_sufficiency("a full clinical note", client)

    assert result is None
    client.chat_json.assert_awaited_once()


@pytest.mark.asyncio
async def test_returns_insufficient_result_with_reason():
    from app.pipeline.step0_intake_gate import check_intake_sufficiency
    from app.schemas import IntakeGateVerdict

    client = AsyncMock(spec=LLMClient)
    client.chat_json.return_value = {
        "verdict": "insufficient",
        "reason": "Only a vague symptom is mentioned, with no exam findings or history.",
    }

    result = await check_intake_sufficiency("patient has pain", client)

    assert result is not None
    assert result.verdict == IntakeGateVerdict.INSUFFICIENT
    assert result.reason == "Only a vague symptom is mentioned, with no exam findings or history."


@pytest.mark.asyncio
async def test_returns_off_topic_result_with_reason():
    from app.pipeline.step0_intake_gate import check_intake_sufficiency
    from app.schemas import IntakeGateVerdict

    client = AsyncMock(spec=LLMClient)
    client.chat_json.return_value = {
        "verdict": "off_topic",
        "reason": "This is a recipe, not a clinical case.",
    }

    result = await check_intake_sufficiency("Mix flour, sugar, and bananas...", client)

    assert result.verdict == IntakeGateVerdict.OFF_TOPIC
    assert result.reason == "This is a recipe, not a clinical case."


@pytest.mark.asyncio
async def test_fails_open_on_llm_error():
    from app.clients.llm_client import LLMError
    from app.pipeline.step0_intake_gate import check_intake_sufficiency

    client = AsyncMock(spec=LLMClient)
    client.chat_json.side_effect = LLMError(503, "downstream unavailable")

    result = await check_intake_sufficiency("some note", client)

    assert result is None


@pytest.mark.asyncio
async def test_fails_open_on_value_error():
    from app.pipeline.step0_intake_gate import check_intake_sufficiency

    client = AsyncMock(spec=LLMClient)
    client.chat_json.side_effect = ValueError("unparseable JSON")

    result = await check_intake_sufficiency("some note", client)

    assert result is None


@pytest.mark.asyncio
async def test_fails_open_on_unexpected_verdict_string():
    from app.pipeline.step0_intake_gate import check_intake_sufficiency

    client = AsyncMock(spec=LLMClient)
    client.chat_json.return_value = {"verdict": "maybe", "reason": "unsure"}

    result = await check_intake_sufficiency("some note", client)

    assert result is None


@pytest.mark.asyncio
async def test_fails_open_on_missing_verdict_key():
    from app.pipeline.step0_intake_gate import check_intake_sufficiency

    client = AsyncMock(spec=LLMClient)
    client.chat_json.return_value = {"reason": "no verdict field at all"}

    result = await check_intake_sufficiency("some note", client)

    assert result is None


@pytest.mark.asyncio
async def test_uses_default_reason_when_reason_is_missing():
    from app.pipeline.step0_intake_gate import check_intake_sufficiency

    client = AsyncMock(spec=LLMClient)
    client.chat_json.return_value = {"verdict": "off_topic"}

    result = await check_intake_sufficiency("some note", client)

    assert result.reason == "The submitted text could not be analyzed."


@pytest.mark.asyncio
async def test_skips_llm_call_when_gate_disabled(monkeypatch):
    from app.config import settings
    from app.pipeline.step0_intake_gate import check_intake_sufficiency

    monkeypatch.setattr(settings, "sufficiency_gate_enabled", False)

    client = AsyncMock(spec=LLMClient)
    result = await check_intake_sufficiency("some note", client)

    assert result is None
    client.chat_json.assert_not_awaited()


@pytest.mark.asyncio
async def test_fails_open_on_unhashable_verdict_list():
    """Regression: verdict as list (unhashable type) should not raise TypeError."""
    from app.pipeline.step0_intake_gate import check_intake_sufficiency

    client = AsyncMock(spec=LLMClient)
    client.chat_json.return_value = {"verdict": ["insufficient"], "reason": "list verdict"}

    result = await check_intake_sufficiency("some note", client)

    assert result is None


@pytest.mark.asyncio
async def test_fails_open_on_unhashable_verdict_dict():
    """Regression: verdict as dict (unhashable type) should not raise TypeError."""
    from app.pipeline.step0_intake_gate import check_intake_sufficiency

    client = AsyncMock(spec=LLMClient)
    client.chat_json.return_value = {"verdict": {"value": "insufficient"}, "reason": "dict verdict"}

    result = await check_intake_sufficiency("some note", client)

    assert result is None


@pytest.mark.asyncio
async def test_fails_open_on_arbitrary_exception_not_just_llmerror_or_valueerror():
    """Regression: a real httpx transport failure (e.g. RemoteProtocolError) is neither
    LLMError nor ValueError -- it must still fail open, not propagate as a 500."""
    from app.pipeline.step0_intake_gate import check_intake_sufficiency

    client = AsyncMock(spec=LLMClient)
    client.chat_json.side_effect = RuntimeError("unexpected transport failure")

    result = await check_intake_sufficiency("some note", client)

    assert result is None


@pytest.mark.asyncio
async def test_gate_call_disables_retries_so_its_timeout_is_a_hard_bound():
    from app.config import settings
    from app.pipeline.step0_intake_gate import check_intake_sufficiency

    client = AsyncMock(spec=LLMClient)
    client.chat_json.return_value = {"verdict": "sufficient", "reason": ""}

    await check_intake_sufficiency("a full clinical note", client)

    kwargs = client.chat_json.await_args.kwargs
    assert kwargs["max_retries"] == 0
    assert kwargs["timeout"] == settings.sufficiency_gate_timeout
