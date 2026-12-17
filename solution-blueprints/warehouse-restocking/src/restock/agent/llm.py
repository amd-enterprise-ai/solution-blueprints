# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Minimal async client for an OpenAI-compatible chat endpoint (an AIM, vLLM or any compatible server)."""

from __future__ import annotations

import base64
import json
import logging
import os
import re
from typing import Any

import aiohttp

log = logging.getLogger("restock.llm")


class LLMError(RuntimeError):
    pass


class LLMClient:
    def __init__(self, base_url: str, model: str = "", api_key: str | None = None, timeout_s: float = 180.0):
        self.base_url = base_url.rstrip("/")
        self._model = model
        self.api_key = api_key if api_key is not None else os.environ.get("LLM_API_KEY", "")
        self.timeout = aiohttp.ClientTimeout(total=timeout_s)
        self._session: aiohttp.ClientSession | None = None

    @property
    def configured(self) -> bool:
        return bool(self.base_url)

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}

    def _http(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=self.timeout, headers=self._headers())
        return self._session

    async def model(self) -> str:
        """The configured model, or the first one the endpoint lists."""
        if self._model:
            return self._model
        if not self.configured:
            raise LLMError("no model endpoint configured (set LLM_BASE_URL)")
        try:
            async with self._http().get(f"{self.base_url}/models", timeout=aiohttp.ClientTimeout(total=10)) as r:
                r.raise_for_status()
                data = (await r.json()).get("data") or []
        except (aiohttp.ClientError, TimeoutError) as e:
            raise LLMError(f"model endpoint not reachable: {e}") from e
        if not data:
            raise LLMError("the model endpoint lists no models")
        self._model = data[0]["id"]
        log.info("using model %s", self._model)
        return self._model

    async def status(self) -> dict[str, Any]:
        if not self.configured:
            return {"configured": False, "ready": False}
        try:
            return {"configured": True, "ready": True, "model": await self.model()}
        except LLMError as e:
            return {"configured": True, "ready": False, "error": str(e)}

    async def chat(self, messages: list[dict], max_tokens: int = 1024, temperature: float = 0.1) -> str:
        body = {"model": await self.model(), "messages": messages, "max_tokens": max_tokens, "temperature": temperature}
        try:
            async with self._http().post(f"{self.base_url}/chat/completions", json=body) as r:
                if r.status >= 400:
                    raise LLMError(f"model endpoint returned HTTP {r.status}: {(await r.text())[:300]}")
                data = await r.json()
        except (aiohttp.ClientError, TimeoutError) as e:
            raise LLMError(f"model request failed: {e}") from e
        return (data["choices"][0]["message"].get("content") or "").strip()

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()


def image_part(jpeg: bytes) -> dict[str, Any]:
    return {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()}}


_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.S)
_DECODER = json.JSONDecoder()


def parse_json(text: str) -> Any:
    """The first JSON object in a model reply (plain, fenced or surrounded by prose); None if there is none."""
    for cand in [m.group(1) for m in _FENCE.finditer(text)] + [text]:
        start = cand.find("{")
        while start != -1:
            try:
                obj, _end = _DECODER.raw_decode(cand, start)
            except json.JSONDecodeError:
                start = cand.find("{", start + 1)
                continue
            if isinstance(obj, dict):
                return obj
            start = cand.find("{", start + 1)
    return None
