# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Turns a product_search message (+ recent history) into a stated color
preference, and (only when nothing is already known) whether it's worth
asking the customer about it -- ONE LLM call (thinking off, temperature 0),
mirroring bundle.intent.parse_bundle_intent's "one call, several fields"
shape rather than a separate "should I ask" + "what did they say" round
trip.

Iteration 1 scope: color only (mapped onto product-search's color_family
closed vocabulary, see ps_attribute_families.py / GET
/catalog/preference-options). Fit/style are a later iteration.
"""

import json
import logging
from typing import Optional

from as_llm import chat_completion

log = logging.getLogger("assistant-server")


def _extract_json(raw: str) -> Optional[dict]:
    start, end = raw.find("{"), raw.rfind("}")
    if start == -1 or end == -1 or end < start:
        return None
    try:
        parsed = json.loads(raw[start : end + 1])
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


_MAX_COLOR_WORD_LEN = 40


def _build_messages(message: str, history: list[dict], color_families: list[str]) -> list[dict]:
    families = ", ".join(color_families)
    system = (
        "The customer is shopping our catalog. Reply with ONLY a JSON object, "
        "nothing else, no markdown fences:\n"
        '{"color_word": <short literal color phrase or null>, '
        '"color_family": <one of [' + families + '] or null>, "ask": <true or false>}\n'
        "color_word: the customer's OWN word(s) for the color they want, "
        "verbatim or near-verbatim (e.g. 'black', 'red', 'olive green'), or "
        "null if no color preference has been stated anywhere (by either "
        "side of the conversation). color_family: map color_word to the "
        "closest option above (e.g. 'red'/'maroon'/'burgundy' -> warm, "
        "'navy'/'sky blue' -> blue, 'black'/'white'/'grey' -> neutral) -- "
        "use your own judgement, don't require an exact word match; null if "
        "color_word is null. ask: true ONLY if color_word is null above AND "
        "it's natural for a helpful shop assistant to ask the customer's "
        "color preference before searching -- e.g. a request for a general "
        "item category ('shorts', 'a dress for a wedding'). false if a "
        "color was already stated, OR the request already fully specifies a "
        "particular item (an exact product/SKU, 'the one you just showed "
        "me') where asking about color would feel odd or repetitive."
    )
    messages = [{"role": "system", "content": system}]
    messages += [{"role": m["role"], "content": m["content"]} for m in history[-4:]]
    messages.append({"role": "user", "content": message})
    return messages


async def parse_search_preference(message: str, history: list[dict], color_families: list[str]) -> dict:
    """Returns {"color_word": str|None, "color_family": str|None, "ask":
    bool}. `color_word` is the customer's own literal term (e.g. "black"),
    kept alongside the mapped `color_family` (e.g. "neutral") so the
    responder can tell the customer plainly when nothing in the results is
    literally that color, instead of silently presenting a same-family item
    as if it matched (see search/turn.py's fallback/applied notes). Degrades
    to {"color_word": None, "color_family": None, "ask": False} on any LLM/
    parse failure -- a clarifying question is a nice-to-have, never worth
    blocking or failing a search turn over."""
    try:
        raw = await chat_completion(_build_messages(message, history, color_families), temperature=0.0)
    except Exception:
        log.exception("search: preference LLM call failed; skipping clarification for this turn")
        return {"color_word": None, "color_family": None, "ask": False}

    parsed = _extract_json(raw)
    if parsed is None:
        log.warning("search: preference LLM returned non-JSON (%r); skipping clarification for this turn", raw[:120])
        return {"color_word": None, "color_family": None, "ask": False}

    color_family = parsed.get("color_family")
    if color_family not in color_families:
        color_family = None

    color_word = parsed.get("color_word")
    if not isinstance(color_word, str) or not color_word.strip() or len(color_word) > _MAX_COLOR_WORD_LEN:
        color_word = None
    # color_word only means anything paired with a family we can actually
    # filter on -- an unmapped color_family means the model couldn't place
    # it, so there's nothing to compare catalog items against either.
    if color_family is None:
        color_word = None

    # Never ask once a color was already extracted -- that's the answer, not
    # a reason to ask again.
    ask = bool(parsed.get("ask")) and color_family is None
    return {"color_word": color_word, "color_family": color_family, "ask": ask}
