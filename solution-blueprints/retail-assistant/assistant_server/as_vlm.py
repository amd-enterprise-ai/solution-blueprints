# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Thin client for the vision-language model (Mistral-Small-3.2-24B) exposed
as an OpenAI-compatible /chat/completions endpoint (same shape as as_llm.py,
but with multimodal content blocks).

Its only job on the product_search route: turn an uploaded photo into a
concise, search-friendly text description of the garment/accessory. That
description is then combined with the customer's text and handed to
product-search as the text query -- it compensates for vanilla CLIP's weak
garment-type discrimination by giving the e5 / CLIP-text towers something
specific to retrieve on, while product-search still does raw CLIP image-to-
image similarity on the photo itself.
"""

import logging
import time
from typing import Optional

import httpx
from as_config import VLM_API_KEY, VLM_BASE_URL, VLM_MODEL

log = logging.getLogger("assistant-server")

# The VLM does a single vision pass; generous but bounded so a hung dependency
# degrades the turn (fall back to CLIP-only search) rather than hanging the
# SSE stream open.
_TIMEOUT = 60.0

_TEMPERATURE = 0.0

_DESCRIBE_SYSTEM = (
    "You are a visual search assistant for a clothing retailer. Look at the "
    "image and describe the single clothing item or accessory it shows as a "
    "concise product-search query: garment type, colour, pattern, material, "
    "silhouette/fit, and style or occasion. Do not add preamble, explanation, "
    "or markdown -- reply with the description only, ideally under 30 words."
)


async def describe_image(image_data_uri: str, focus_hint: Optional[str] = None) -> str:
    """Describe the item in `image_data_uri` (a data: URI) as a search query.

    `focus_hint` is the customer's own text, if any -- passed so that when the
    photo shows several items the VLM can focus on the one they're asking
    about. Returns a stripped description; raises on transport/HTTP error so
    the caller can decide how to degrade.
    """
    user_content: list[dict] = [{"type": "image_url", "image_url": {"url": image_data_uri}}]
    if focus_hint and focus_hint.strip():
        user_content.append(
            {
                "type": "text",
                "text": (
                    f"The customer said: {focus_hint.strip()!r}. "
                    "If the image shows several items, focus your description "
                    "on the one matching what they asked for."
                ),
            }
        )

    messages = [
        {"role": "system", "content": _DESCRIBE_SYSTEM},
        {"role": "user", "content": user_content},
    ]

    t0 = time.perf_counter()
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        resp = await client.post(
            f"{VLM_BASE_URL}/chat/completions",
            headers={"Authorization": f"Bearer {VLM_API_KEY}"},
            json={"model": VLM_MODEL, "messages": messages, "temperature": _TEMPERATURE},
        )
        resp.raise_for_status()
        data = resp.json()

    description = (data["choices"][0]["message"]["content"] or "").strip()
    # Content (the description) is derived from the user's image -- log only
    # length + latency, never the text, consistent with the CI log scanner.
    # system_fingerprint/id are safe (no user content) and useful for
    # diagnosing run-to-run variance: a changing fingerprint across calls to
    # the same backend can indicate different serving replicas/precision, on
    # top of whatever temperature contributes. The full description text
    # still goes out via trace.action() in graph.run_image_search, which is
    # gated behind TRACE_TRANSCRIPT (off in CI/prod) rather than this logger.
    log.info(
        "vlm: described image in %.0f ms (desc_len=%d, temperature=%.2f, fingerprint=%s, resp_id=%s)",
        (time.perf_counter() - t0) * 1000,
        len(description),
        _TEMPERATURE,
        data.get("system_fingerprint", "n/a"),
        data.get("id", "n/a"),
    )
    return description
