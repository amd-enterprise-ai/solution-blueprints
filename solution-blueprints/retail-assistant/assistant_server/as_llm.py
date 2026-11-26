# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import json
import re
from typing import AsyncIterator

import httpx
from as_config import LLM_API_KEY, LLM_BASE_URL, LLM_ENABLE_THINKING, LLM_MODEL

# Strips a Qwen3 reasoning block from a non-streaming reply. With thinking
# disabled there shouldn't be one, but some servers still emit an empty (or
# stray) <think>...</think> even then -- and a think block in the router's
# reply would break route parsing (it wouldn't match a known route and would
# silently default to "chat"). Cheap insurance for the blocking path.
_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)


def _thinking_kwargs() -> dict:
    """Body fields to control Qwen3 thinking.

    Only sent when we're DISABLING thinking (the default): vLLM passes
    chat_template_kwargs to the model's chat template, and Qwen3's template
    honors {"enable_thinking": false} to skip the chain-of-thought. When
    LLM_ENABLE_THINKING=true we send nothing so the server default applies --
    that's also the escape hatch if a server rejects the field outright.
    """
    if LLM_ENABLE_THINKING:
        return {}
    return {"chat_template_kwargs": {"enable_thinking": False}}


async def chat_completion(messages: list[dict], temperature: float = 0.3) -> str:
    async with httpx.AsyncClient(timeout=60.0) as client:
        resp = await client.post(
            f"{LLM_BASE_URL}/chat/completions",
            headers={"Authorization": f"Bearer {LLM_API_KEY}"},
            json={
                "model": LLM_MODEL,
                "messages": messages,
                "temperature": temperature,
                **_thinking_kwargs(),
            },
        )
        resp.raise_for_status()
        data = resp.json()
    content = data["choices"][0]["message"]["content"] or ""
    return _THINK_RE.sub("", content).strip()


async def chat_completion_stream(messages: list[dict], temperature: float = 0.4) -> AsyncIterator[str]:
    """Yields content deltas as they arrive from the OpenAI-compatible
    streaming endpoint (SSE: lines prefixed "data: ", terminated by
    "data: [DONE]").

    Note: reasoning (when thinking is on) arrives either as a separate
    `reasoning_content` delta or wrapped in <think> tags; this reads only
    `content`, so with thinking disabled the stream is the answer alone.
    """
    payload = {
        "model": LLM_MODEL,
        "messages": messages,
        "temperature": temperature,
        "stream": True,
        **_thinking_kwargs(),
    }
    async with httpx.AsyncClient(timeout=60.0) as client:
        async with client.stream(
            "POST",
            f"{LLM_BASE_URL}/chat/completions",
            headers={"Authorization": f"Bearer {LLM_API_KEY}"},
            json=payload,
        ) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data = line[len("data:") :].strip()
                if data == "[DONE]":
                    break
                chunk = json.loads(data)
                delta = chunk["choices"][0]["delta"].get("content")
                if delta:
                    yield delta
