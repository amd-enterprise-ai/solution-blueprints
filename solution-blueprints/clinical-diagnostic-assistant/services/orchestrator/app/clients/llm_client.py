# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import asyncio
import json
import logging
import re
import sys
from typing import Any, Dict, List, Optional

import httpx
from app.config import settings
from langfuse import get_client

logger = logging.getLogger(__name__)


class LLMError(Exception):
    """Raised when the LLM service fails after all retries."""

    def __init__(self, status: Optional[int], detail: str) -> None:
        self.status = status
        self.detail = detail
        super().__init__(f"LLM HTTP {status}: {detail}")


class _SafeGeneration:
    """Wraps a Langfuse generation observation defensively. .update() and close()
    never raise -- a Langfuse-side failure can never affect the real LLM call's
    result. Only the SETUP (starting the observation) is guarded here; the actual
    LLM call happens entirely outside this class, so a real LLMError from the API
    is never mistaken for a tracing failure."""

    def __init__(self, name: str, model: str, messages: List[Dict[str, str]]) -> None:
        self._cm = None
        self._obs = None
        if not settings.langfuse_tracing_enabled:
            return
        try:
            self._cm = get_client().start_as_current_observation(
                as_type="generation", name=name, model=model, input=messages
            )
            self._obs = self._cm.__enter__()
        except Exception as exc:
            logger.warning("[LLM] Failed to start Langfuse generation '%s': %s", name, exc)
            self._cm = None
            self._obs = None

    def update(self, **kwargs: Any) -> None:
        if self._obs is None:
            return
        try:
            self._obs.update(**kwargs)
        except Exception as exc:
            logger.warning("[LLM] Failed to update Langfuse generation: %s", exc)

    def close(self, exc_info=None) -> None:
        if self._cm is None:
            return
        try:
            self._cm.__exit__(*(exc_info or (None, None, None)))
        except Exception as exc:
            logger.warning("[LLM] Failed to close Langfuse generation: %s", exc)


class LLMClient:
    """
    Async client for the MedGemma OpenAI-compatible chat endpoint.

    Responsibilities
    ----------------
    - Build and POST /v1/chat/completions payloads.
    - Retry on transient network errors and 5xx responses.
    - Strip markdown fences and JSON-parse structured responses.
    - Never expose raw httpx internals to callers.
    """

    _MAX_RETRIES = 2  # total retry attempts after the first try
    _RETRY_BACKOFF = 1.0  # seconds; doubles each retry

    def __init__(self) -> None:
        self._base_url = settings.llm_base_url.rstrip("/")
        self._timeout = settings.llm_timeout
        self._api_key = settings.llm_api_key

    # ── public API ────────────────────────────────────────────────────────────

    async def chat(
        self,
        messages: List[Dict[str, str]],
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        timeout: Optional[float] = None,
        trace_name: Optional[str] = None,
        max_retries: Optional[int] = None,
    ) -> str:
        """
        Send a chat-completion request and return the assistant's reply as a
        plain string.

        `timeout`, if given, overrides the client's default per-request timeout
        for this call only (e.g. a short timeout for a small, latency-sensitive
        call like the intake gate's classification).

        `max_retries`, if given, overrides the number of retries after the first
        attempt (default `_MAX_RETRIES`). Pass 0 for a call whose `timeout` must be a
        hard upper bound on its total latency: with retries, a timeout of T can take
        up to ~3T plus backoff before the call gives up.

        `trace_name`, if given, reports this call to Langfuse as a generation
        observation with that name, including token usage when the response
        includes a `usage` field. Omitting it (the default) makes no Langfuse
        call at all.

        Raises LLMError after all retries are exhausted.
        """
        payload: Dict[str, Any] = {
            "model": settings.llm_model,
            "messages": messages,
            "temperature": temperature if temperature is not None else settings.llm_temperature,
            "max_tokens": max_tokens if max_tokens is not None else settings.llm_max_tokens,
        }

        generation = _SafeGeneration(trace_name, settings.llm_model, messages) if trace_name else None
        try:
            raw_content, usage = await self._post_with_retry(payload, timeout=timeout, max_retries=max_retries)
        except Exception:
            if generation is not None:
                generation.close(sys.exc_info())
            raise

        if generation is not None:
            usage_details = (
                {"input_tokens": usage.get("prompt_tokens"), "output_tokens": usage.get("completion_tokens")}
                if usage
                else None
            )
            generation.update(output=raw_content, usage_details=usage_details)
            generation.close()

        logger.debug("[LLM] Response (%d chars): %.200s…", len(raw_content), raw_content)
        return raw_content

    async def chat_json(
        self,
        messages: List[Dict[str, str]],
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        timeout: Optional[float] = None,
        trace_name: Optional[str] = None,
        max_retries: Optional[int] = None,
    ) -> Any:
        """
        Same as `chat()` but expects a JSON response.

        Strips surrounding markdown fences (```json … ```) then parses.
        Raises ValueError with the raw content if parsing fails so the
        caller can apply a domain-specific fallback.
        """
        raw = await self.chat(
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
            timeout=timeout,
            trace_name=trace_name,
            max_retries=max_retries,
        )
        return self._parse_json(raw)

    # ── internals ─────────────────────────────────────────────────────────────

    async def _post_with_retry(
        self, payload: Dict[str, Any], timeout: Optional[float] = None, max_retries: Optional[int] = None
    ) -> tuple[str, Optional[Dict[str, int]]]:
        """POST the payload, retrying on transient failures. Returns (content, usage)."""
        url = f"{self._base_url}/v1/chat/completions"
        last_exc: Optional[Exception] = None
        retries = self._MAX_RETRIES if max_retries is None else max(0, max_retries)

        for attempt in range(1, retries + 2):  # default attempts: 1, 2, 3
            try:
                content, usage = await self._single_post(url, payload, timeout=timeout)
                return content, usage

            except LLMError as exc:
                # 4xx errors are not retryable (bad prompt, auth, etc.)
                if exc.status is not None and 400 <= exc.status < 500:
                    raise
                last_exc = exc

            except (httpx.TimeoutException, httpx.ConnectError) as exc:
                last_exc = exc

            if attempt <= retries:
                wait = self._RETRY_BACKOFF * (2 ** (attempt - 1))
                logger.warning(
                    "[LLM] Attempt %d failed (%s), retrying in %.1fs…",
                    attempt,
                    last_exc,
                    wait,
                )
                await asyncio.sleep(wait)

        raise LLMError(None, f"All {retries + 1} attempts failed: {last_exc}")

    async def _single_post(
        self, url: str, payload: Dict[str, Any], timeout: Optional[float] = None
    ) -> tuple[str, Optional[Dict[str, int]]]:
        """
        Execute a single POST and return (content, usage).

        Keeps `resp` in scope until after `.json()` is called: calling
        `resp.json()` outside the `async with` block is unsafe for streaming
        responses.
        """
        effective_timeout = timeout if timeout is not None else self._timeout
        headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else None
        async with httpx.AsyncClient(timeout=effective_timeout) as client:
            resp = await client.post(url, json=payload, headers=headers)

            if resp.status_code >= 400:
                raise LLMError(resp.status_code, resp.text[:300])

            try:
                data = resp.json()
            except Exception as exc:
                raise LLMError(resp.status_code, f"Non-JSON response: {exc}") from exc

        # Parse outside the client context (content already buffered)
        try:
            content: str = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError(None, f"Unexpected response schema: {exc} — {str(data)[:300]}") from exc

        usage = data.get("usage")
        return content, usage

    @staticmethod
    def _parse_json(raw: str) -> Any:
        """
        Strip optional markdown fences and parse JSON.

        Handles:
          - ```json\\n{...}\\n```
          - ```\\n{...}\\n```
          - bare {...} or [...]
        """
        cleaned = raw.strip()
        # Remove leading fence (with optional language tag)
        cleaned = re.sub(r"^```(?:json)?\s*\n?", "", cleaned, flags=re.IGNORECASE)
        # Remove trailing fence
        cleaned = re.sub(r"\n?```\s*$", "", cleaned)
        cleaned = cleaned.strip()

        try:
            return json.loads(cleaned)
        except json.JSONDecodeError as exc:
            logger.error(
                "[LLM] JSON parse failed: %s\nFirst 500 chars of raw response:\n%s",
                exc,
                raw[:500],
            )
            raise ValueError(f"LLM returned content that could not be parsed as JSON: {exc}") from exc
