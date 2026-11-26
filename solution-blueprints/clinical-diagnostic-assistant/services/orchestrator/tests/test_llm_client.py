# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from app.clients.llm_client import LLMClient, LLMError


@pytest.mark.asyncio
async def test_chat_json_uses_explicit_timeout_override():
    from app.clients.llm_client import LLMClient

    client = LLMClient()

    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {"choices": [{"message": {"content": "{}"}}]}

    with patch("app.clients.llm_client.httpx.AsyncClient") as mock_client_cls:
        mock_client_cls.return_value.__aenter__.return_value.post = AsyncMock(return_value=mock_response)

        await client.chat_json([{"role": "user", "content": "x"}], timeout=15.0)

        mock_client_cls.assert_called_with(timeout=15.0)


@pytest.mark.asyncio
async def test_chat_json_falls_back_to_default_timeout_when_not_specified():
    from app.clients.llm_client import LLMClient

    client = LLMClient()

    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {"choices": [{"message": {"content": "{}"}}]}

    with patch("app.clients.llm_client.httpx.AsyncClient") as mock_client_cls:
        mock_client_cls.return_value.__aenter__.return_value.post = AsyncMock(return_value=mock_response)

        await client.chat_json([{"role": "user", "content": "x"}])

        mock_client_cls.assert_called_with(timeout=client._timeout)


@pytest.mark.asyncio
async def test_chat_without_trace_name_never_touches_langfuse():
    client = LLMClient()

    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {"choices": [{"message": {"content": "hello"}}]}

    with (
        patch("app.clients.llm_client.httpx.AsyncClient") as mock_client_cls,
        patch("app.clients.llm_client.get_client") as mock_get_client,
    ):
        mock_client_cls.return_value.__aenter__.return_value.post = AsyncMock(return_value=mock_response)

        result = await client.chat([{"role": "user", "content": "x"}])

        assert result == "hello"
        mock_get_client.assert_not_called()


@pytest.mark.asyncio
async def test_chat_with_trace_name_starts_generation_and_records_usage():
    from app.config import settings

    client = LLMClient()

    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {
        "choices": [{"message": {"content": "hello"}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }

    mock_generation = MagicMock()
    mock_cm = MagicMock()
    mock_cm.__enter__.return_value = mock_generation
    mock_langfuse_client = MagicMock()
    mock_langfuse_client.start_as_current_observation.return_value = mock_cm

    with (
        patch("app.clients.llm_client.httpx.AsyncClient") as mock_client_cls,
        patch("app.clients.llm_client.get_client", return_value=mock_langfuse_client),
    ):
        mock_client_cls.return_value.__aenter__.return_value.post = AsyncMock(return_value=mock_response)

        result = await client.chat([{"role": "user", "content": "x"}], trace_name="step5_categorize")

        assert result == "hello"
        mock_langfuse_client.start_as_current_observation.assert_called_once()
        call_kwargs = mock_langfuse_client.start_as_current_observation.call_args.kwargs
        assert call_kwargs["as_type"] == "generation"
        assert call_kwargs["name"] == "step5_categorize"
        assert call_kwargs["model"] == settings.llm_model
        mock_generation.update.assert_called_once_with(
            output="hello", usage_details={"input_tokens": 10, "output_tokens": 5}
        )


@pytest.mark.asyncio
async def test_chat_with_trace_name_handles_missing_usage_field():
    client = LLMClient()

    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {"choices": [{"message": {"content": "hello"}}]}  # no "usage" key

    mock_generation = MagicMock()
    mock_cm = MagicMock()
    mock_cm.__enter__.return_value = mock_generation
    mock_langfuse_client = MagicMock()
    mock_langfuse_client.start_as_current_observation.return_value = mock_cm

    with (
        patch("app.clients.llm_client.httpx.AsyncClient") as mock_client_cls,
        patch("app.clients.llm_client.get_client", return_value=mock_langfuse_client),
    ):
        mock_client_cls.return_value.__aenter__.return_value.post = AsyncMock(return_value=mock_response)

        result = await client.chat([{"role": "user", "content": "x"}], trace_name="step7_candidates")

        assert result == "hello"
        mock_generation.update.assert_called_once_with(output="hello", usage_details=None)


@pytest.mark.asyncio
async def test_llm_error_propagates_normally_even_with_generation_open():
    client = LLMClient()

    mock_response = MagicMock()
    mock_response.status_code = 500
    mock_response.text = "boom"

    mock_generation = MagicMock()
    mock_cm = MagicMock()
    mock_cm.__enter__.return_value = mock_generation
    mock_langfuse_client = MagicMock()
    mock_langfuse_client.start_as_current_observation.return_value = mock_cm

    with (
        patch("app.clients.llm_client.httpx.AsyncClient") as mock_client_cls,
        patch("app.clients.llm_client.get_client", return_value=mock_langfuse_client),
        patch("app.clients.llm_client.asyncio.sleep", new=AsyncMock()),  # skip real retry backoff
    ):
        mock_client_cls.return_value.__aenter__.return_value.post = AsyncMock(return_value=mock_response)

        with pytest.raises(LLMError):
            await client.chat([{"role": "user", "content": "x"}], trace_name="step8_reasoning")

        # The generation was closed (cleanup happened), but the real LLMError still propagated --
        # tracing must never mask a real error.
        mock_cm.__exit__.assert_called_once()


@pytest.mark.asyncio
async def test_langfuse_start_failure_does_not_prevent_real_llm_call():
    client = LLMClient()

    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {"choices": [{"message": {"content": "hello"}}]}

    with (
        patch("app.clients.llm_client.httpx.AsyncClient") as mock_client_cls,
        patch("app.clients.llm_client.get_client", side_effect=RuntimeError("langfuse unreachable")),
    ):
        mock_client_cls.return_value.__aenter__.return_value.post = AsyncMock(return_value=mock_response)

        result = await client.chat([{"role": "user", "content": "x"}], trace_name="step10_consistency")

        assert result == "hello"


@pytest.mark.asyncio
async def test_single_post_sends_bearer_header_when_api_key_set(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "llm_api_key", "test-secret-key")

    client = LLMClient()

    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {"choices": [{"message": {"content": "hello"}}]}

    with patch("app.clients.llm_client.httpx.AsyncClient") as mock_client_cls:
        mock_post = AsyncMock(return_value=mock_response)
        mock_client_cls.return_value.__aenter__.return_value.post = mock_post

        result = await client.chat([{"role": "user", "content": "x"}])

        assert result == "hello"
        _, call_kwargs = mock_post.call_args
        assert call_kwargs["headers"] == {"Authorization": "Bearer test-secret-key"}


@pytest.mark.asyncio
async def test_single_post_omits_headers_when_api_key_empty(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "llm_api_key", "")

    client = LLMClient()

    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {"choices": [{"message": {"content": "hello"}}]}

    with patch("app.clients.llm_client.httpx.AsyncClient") as mock_client_cls:
        mock_post = AsyncMock(return_value=mock_response)
        mock_client_cls.return_value.__aenter__.return_value.post = mock_post

        result = await client.chat([{"role": "user", "content": "x"}])

        assert result == "hello"
        _, call_kwargs = mock_post.call_args
        assert call_kwargs["headers"] is None


@pytest.mark.asyncio
async def test_chat_skips_langfuse_entirely_when_tracing_disabled(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "langfuse_tracing_enabled", False)

    client = LLMClient()

    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {"choices": [{"message": {"content": "hello"}}]}

    with (
        patch("app.clients.llm_client.httpx.AsyncClient") as mock_client_cls,
        patch("app.clients.llm_client.get_client") as mock_get_client,
    ):
        mock_client_cls.return_value.__aenter__.return_value.post = AsyncMock(return_value=mock_response)

        result = await client.chat([{"role": "user", "content": "x"}], trace_name="step5_categorize")

        assert result == "hello"
        mock_get_client.assert_not_called()


@pytest.mark.asyncio
async def test_max_retries_zero_makes_a_single_attempt_on_timeout():
    import httpx

    client = LLMClient()
    with (
        patch("app.clients.llm_client.httpx.AsyncClient") as mock_client_cls,
        patch("app.clients.llm_client.asyncio.sleep", new=AsyncMock()) as mock_sleep,
    ):
        post = AsyncMock(side_effect=httpx.ReadTimeout("timed out"))
        mock_client_cls.return_value.__aenter__.return_value.post = post

        with pytest.raises(LLMError, match="All 1 attempts failed"):
            await client.chat_json([{"role": "user", "content": "x"}], timeout=15.0, max_retries=0)

    assert post.await_count == 1
    mock_sleep.assert_not_awaited()


@pytest.mark.asyncio
async def test_default_retries_still_apply_when_max_retries_not_given():
    import httpx

    client = LLMClient()
    with (
        patch("app.clients.llm_client.httpx.AsyncClient") as mock_client_cls,
        patch("app.clients.llm_client.asyncio.sleep", new=AsyncMock()),
    ):
        post = AsyncMock(side_effect=httpx.ReadTimeout("timed out"))
        mock_client_cls.return_value.__aenter__.return_value.post = post

        with pytest.raises(LLMError):
            await client.chat_json([{"role": "user", "content": "x"}])

    assert post.await_count == LLMClient._MAX_RETRIES + 1
