# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Turns a product_search message (+ recent history) into a structured
item-type lock and price-comparison intent -- ONE LLM call (temperature 0),
mirroring search.preferences.parse_search_preference's shape.

Runs on every search turn, since a category lock and a "cheaper/pricier
than what's already been shown" intent can matter on any turn, not just the
first one for a given topic.

Iteration 1 scope: category + a binary cheaper/pricier direction. Neither
resolves a REFERENCE price on its own -- that's search.turn.run_search_turn's
job, using convo["last_shown"] -- this module only reads the message text.
"""

import json
import logging
from typing import Optional

from as_llm import chat_completion

log = logging.getLogger("assistant-server")

_EMPTY: dict = {"category": None, "price_direction": None}


def _extract_json(raw: str) -> Optional[dict]:
    start, end = raw.find("{"), raw.rfind("}")
    if start == -1 or end == -1 or end < start:
        return None
    try:
        parsed = json.loads(raw[start : end + 1])
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _build_messages(message: str, history: list[dict], categories: list[str]) -> list[dict]:
    options = ", ".join(categories)
    system = (
        "The customer is shopping our catalog. Reply with ONLY a JSON object, "
        "nothing else, no markdown fences:\n"
        '{"category": <one of [' + options + "] or null>, "
        '"price_direction": <"cheaper" or null>}\n'
        "category: the closed-vocabulary catalog category the item TYPE the "
        "customer is currently asking about maps to (e.g. 'shirt'/'blouse' -> "
        "'Shirts & Blouses', 'shorts' -> 'Shorts', 'jeans' -> 'Jeans') -- "
        "judge this from the customer's CURRENT message plus recent history, "
        "not just an exact word match. null if the message doesn't name or "
        "clearly imply a specific item type (e.g. small talk, a yes/no "
        "answer, a question about an already-shown item, or a request that "
        "spans multiple unrelated categories like 'build me an outfit'). "
        'price_direction: "cheaper" ONLY if the customer is explicitly '
        "asking to see a LESS EXPENSIVE / more affordable / lower-priced "
        "alternative of that same item type (e.g. 'find a cheaper shirt', "
        "'anything less expensive?', 'do you have this for less'); null "
        "otherwise, including a plain 'find shirts' with no price framing at "
        "all, or a request that simply states a budget/spending cap."
    )
    messages = [{"role": "system", "content": system}]
    messages += [{"role": m["role"], "content": m["content"]} for m in history[-4:]]
    messages.append({"role": "user", "content": message})
    return messages


async def parse_search_refinement(message: str, history: list[dict], categories: list[str]) -> dict:
    """Returns {"category": str|None, "price_direction": "cheaper"|None}.
    Degrades to {"category": None, "price_direction": None} on any LLM/parse
    failure or an empty `categories` vocabulary -- an unresolved category or
    price intent just means this turn falls back to a plain, unscoped
    search, never a blocked turn."""
    if not categories:
        return dict(_EMPTY)
    try:
        raw = await chat_completion(_build_messages(message, history, categories), temperature=0.0)
    except Exception:
        log.exception("search: refinement LLM call failed; searching without category/price lock this turn")
        return dict(_EMPTY)

    parsed = _extract_json(raw)
    if parsed is None:
        log.warning("search: refinement LLM returned non-JSON (%r); searching unscoped this turn", raw[:120])
        return dict(_EMPTY)

    category = parsed.get("category")
    if category not in categories:
        category = None

    price_direction = parsed.get("price_direction")
    if price_direction != "cheaper":
        price_direction = None

    return {"category": category, "price_direction": price_direction}
