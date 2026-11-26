# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import base64
import binascii
import logging
import time
from typing import Optional

import httpx
from as_config import PRODUCT_SEARCH_URL, SEARCH_TOP_K

log = logging.getLogger("assistant-server")

# product-search does text embedding + a CLIP-text pass + two Chroma queries
# + RRF fusion per request, so give it more headroom than the small
# session-store calls (10s). Still bounded -- a hung dependency degrades the
# turn to a plain chat reply rather than hanging the SSE stream open.
_TIMEOUT = 30.0


async def search(
    query: str,
    top_k: int = SEARCH_TOP_K,
    attribute_filters: Optional[dict[str, str]] = None,
    category: Optional[str] = None,
    price_max: Optional[float] = None,
) -> list[dict]:
    """Text search against product-search's POST /search.

    `attribute_filters` (e.g. {"color_family": "warm"}), `category`, and
    `price_max`, when given, are structured filters product-search applies
    across ALL its search sources (Chroma + Postgres FTS/trigram), not just
    a text hint -- see assistant_server/search/ for where these come from
    (a customer's stated preference/item-type/price comparison, extracted
    by an LLM call and mapped onto product-search's closed vocabulary).
    `category` must be one of GET /catalog/preference-options' `categories`;
    `price_max` is a strict upper bound (e.g. "find something cheaper than
    the Ribbed Tank Top" -> that tank top's price).

    Returns the raw `results` list (ProductResult dicts, most relevant
    first). Raises on transport/HTTP error so the caller can decide how to
    degrade -- an empty list here means "searched, found nothing", which is
    a distinct outcome from a failed search.
    """
    t0 = time.perf_counter()
    payload: dict = {"query": query, "top_k": top_k}
    if attribute_filters:
        payload["attribute_filters"] = attribute_filters
    if category:
        payload["category"] = category
    if price_max is not None:
        payload["price_max"] = price_max
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        resp = await client.post(
            f"{PRODUCT_SEARCH_URL}/search",
            json=payload,
        )
        resp.raise_for_status()
        results = resp.json().get("results", [])

    log.info(
        "product-search: %d hit(s) in %.0f ms (top_k=%d, attribute_filters=%s, category=%s, price_max=%s)",
        len(results),
        (time.perf_counter() - t0) * 1000,
        top_k,
        attribute_filters or None,
        category,
        price_max,
    )
    return results


# ─────────────────────── preference clarification ───────────────────────
# Cached in-process after the first successful call, same convention as
# bundle/intent.py's _profiles_cache -- the closed vocabulary only changes on
# a catalog/rules redeploy (i.e. a pod restart), not per-request.
_preference_options_cache: Optional[dict] = None


async def get_preference_options() -> dict:
    """GET product-search's GET /catalog/preference-options -- the closed
    vocabulary (e.g. color_families) a customer's free-text preference must
    be mapped onto. Raises on transport/HTTP error; callers should treat
    that the same as any other product-search outage (degrade to "don't ask
    a clarifying question this turn" rather than block the turn)."""
    global _preference_options_cache
    if _preference_options_cache is None:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            resp = await client.get(f"{PRODUCT_SEARCH_URL}/catalog/preference-options")
            resp.raise_for_status()
            _preference_options_cache = resp.json()
        log.info(
            "preference-options: cached %d color_family value(s)",
            len(_preference_options_cache.get("color_families", [])),
        )
    return _preference_options_cache


async def search_by_image(
    image_bytes: bytes,
    query: Optional[str] = None,
    top_k: int = SEARCH_TOP_K,
    content_type: str = "application/octet-stream",
) -> list[dict]:
    """Image (optionally + text) search against product-search's multipart
    POST /search/image.

    We send raw bytes rather than POST /search's image_url because the image
    originates as a device upload (base64 in the chat request), not an
    already-hosted link. product-search re-decodes the bytes with Pillow (it
    doesn't trust the multipart content-type), so `content_type` is advisory
    only. Same return contract as search(): raw ProductResult dicts, most
    relevant first; raises on transport/HTTP error.
    """
    t0 = time.perf_counter()
    files = {"file": ("upload", image_bytes, content_type)}
    data: dict[str, str] = {"top_k": str(top_k)}
    if query:
        data["query"] = query

    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        resp = await client.post(
            f"{PRODUCT_SEARCH_URL}/search/image",
            files=files,
            data=data,
        )
        resp.raise_for_status()
        results = resp.json().get("results", [])

    log.info(
        "product-search[image]: %d hit(s) in %.0f ms (top_k=%d, has_query=%s)",
        len(results),
        (time.perf_counter() - t0) * 1000,
        top_k,
        bool(query),
    )
    return results


# ─────────────────────── bundle optimizer ───────────────────────
# Pure algorithmic calls (no LLM on product-search's side) -- a shorter
# timeout than search/image is fine, and a failure here should degrade the
# bundle turn to a clean "couldn't put that together" reply rather than a
# hung request.
_BUNDLE_TIMEOUT = 15.0


async def list_bundle_profiles() -> list[dict]:
    """GET product-search's GET /bundle/profiles -- the current occasion
    profile enum (key + human label), read from bundle_rules.md at runtime.
    Raises on transport/HTTP error; the caller (as_bundle.py) treats this the
    same as any other bundle-turn failure."""
    async with httpx.AsyncClient(timeout=_BUNDLE_TIMEOUT) as client:
        resp = await client.get(f"{PRODUCT_SEARCH_URL}/bundle/profiles")
        resp.raise_for_status()
        profiles = resp.json().get("profiles", [])
    log.info("bundle: product-search reports %d profile(s)", len(profiles))
    return profiles


async def list_bundle_accessory_slots() -> list[dict]:
    """GET product-search's GET /bundle/accessory-slots -- the current
    accessory-slot vocabulary (key + the catalog categories each one
    covers), read from bundle_rules.md at runtime, same convention as
    list_bundle_profiles() above. Raises on transport/HTTP error; the caller
    (bundle.matching) treats this the same as any other bundle-turn
    failure."""
    async with httpx.AsyncClient(timeout=_BUNDLE_TIMEOUT) as client:
        resp = await client.get(f"{PRODUCT_SEARCH_URL}/bundle/accessory-slots")
        resp.raise_for_status()
        slots = resp.json().get("slots", [])
    log.info("bundle: product-search reports %d accessory slot(s)", len(slots))
    return slots


async def solve_bundle(
    profile_key: str,
    budget: float,
    locked: Optional[list[str]] = None,
    excluded: Optional[list[str]] = None,
    objective_key: str = "balanced",
    top_k: int = 1,
    max_additions: Optional[int] = None,
    exact_core: bool = False,
    core_delta: Optional[int] = None,
    bypass_quality_floor: bool = False,
    open_slots_from: Optional[list[str]] = None,
    required_slot: Optional[str] = None,
) -> list[dict]:
    """POST product-search's /bundle/solve -- pure algorithmic bundle
    optimization, no LLM involved on either side of this call. Returns the
    raw `bundles` list (score/total/why + items), best first, empty if
    nothing fits. Raises on transport/HTTP error so the caller can degrade to
    a "couldn't find anything" reply rather than surface a broken turn.

    `max_additions` caps how many NEW accessory items the solver's greedy
    step may add on top of `locked` (None = unbounded, the default solve
    behavior) -- see ps_bundle_solver.solve()'s docstring. Used by
    as_bundle_edit.run_bundle_augment_turn ("add one more thing") and
    run_bundle_replace_turn ("swap this piece"), both of which pass 1, and
    by run_bundle_drop_turn ("remove this piece, nothing put back"), which
    passes 0; every other caller leaves it unset.

    `bypass_quality_floor` skips the solver's style-coherence floor -- only
    meaningful paired with `locked`+`max_additions=0` fully pinning the
    result down already (run_bundle_drop_turn's case), where that floor has
    no candidates left to choose among anyway.

    `open_slots_from` restricts the greedy accessory step (see
    `max_additions` above) to filling only the slot(s) these SKUs occupy.
    run_bundle_replace_turn passes `[old_sku]` so a swap can only ever
    refill the ONE slot being swapped, never a different slot some earlier,
    unrelated drop happened to leave open.

    `exact_core` requires the winning core to match `locked`'s core-slot
    subset by exactly `core_delta` extra items rather than just containing
    it -- needed for replace and augment (both pass True) so a variable-
    size-core profile like beach_day can't silently swap in an extra
    unlocked core item (e.g. an optional top) alongside the one change that
    was actually asked for.

    `core_delta` says how many EXTRA core items the winning core may have
    beyond `locked`'s core-slot subset; only meaningful when exact_core is
    True. None (the default) means 0 -- augment's case, where `locked` is
    already the whole current core and nothing new should be picked.
    as_bundle_edit.run_bundle_replace_turn passes 1, since `locked` there is
    the core MINUS the one slot being swapped -- matching the core by exact
    equality would never match a fixed-shape profile like city_office, which
    as_bundle would then misreport as a budget problem. See
    ps_bundle_solver.solve()'s docstring for the full detail.

    `required_slot` restricts the greedy accessory step to that one slot
    (e.g. "eyewear") instead of whichever open slot scores highest -- used by
    bundle.edit.run_bundle_augment_turn when the customer named a specific
    accessory ("add sunglasses"). See ps_bundle_solver.solve()'s docstring
    for what happens when that slot can't be filled.
    """
    t0 = time.perf_counter()
    locked_list: list[str] = locked or []
    excluded_list: list[str] = excluded or []
    payload = {
        "profile_key": profile_key,
        "budget": budget,
        "objective_key": objective_key,
        "locked": locked_list,
        "excluded": excluded_list,
        "top_k": top_k,
    }
    if max_additions is not None:
        payload["max_additions"] = max_additions
    if exact_core:
        payload["exact_core"] = exact_core
    if core_delta is not None:
        payload["core_delta"] = core_delta
    if bypass_quality_floor:
        payload["bypass_quality_floor"] = bypass_quality_floor
    if open_slots_from is not None:
        payload["open_slots_from"] = open_slots_from
    if required_slot is not None:
        payload["required_slot"] = required_slot
    async with httpx.AsyncClient(timeout=_BUNDLE_TIMEOUT) as client:
        resp = await client.post(f"{PRODUCT_SEARCH_URL}/bundle/solve", json=payload)
        resp.raise_for_status()
        bundles = resp.json().get("bundles", [])

    log.info(
        "bundle: product-search /bundle/solve profile=%s budget=%.2f locked=%d excluded=%d "
        "max_additions=%s exact_core=%s core_delta=%s -> %d bundle(s) in %.0f ms",
        profile_key,
        budget,
        len(locked_list),
        len(excluded_list),
        max_additions,
        exact_core,
        core_delta,
        len(bundles),
        (time.perf_counter() - t0) * 1000,
    )
    return bundles


# ─────────────────────── chat-route citation guard ───────────────────────
# Existence check only -- no embedding, no similarity search. Short timeout
# on purpose: this runs on every chat-route reply (see as_responder.py), so it
# needs to be cheap, and a slow/unreachable product-search shouldn't be
# allowed to add real latency to a turn that already got its answer.
_LOOKUP_TIMEOUT = 5.0


async def lookup_skus(ids: list[str]) -> set[str]:
    """Which of `ids` actually exist in the catalog (product-search's GET
    /products/lookup -- a plain collection.get, no LLM, no search). Raises on
    transport/HTTP error, same convention as search()/solve_bundle() above:
    this function reports what happened, the caller decides how to degrade
    (as_graph's guard treats a failure here as "couldn't verify" and skips
    the check for that turn rather than blocking a reply over it)."""
    if not ids:
        return set()
    async with httpx.AsyncClient(timeout=_LOOKUP_TIMEOUT) as client:
        resp = await client.get(f"{PRODUCT_SEARCH_URL}/products/lookup", params={"ids": ",".join(ids)})
        resp.raise_for_status()
        existing = resp.json().get("existing_ids", [])
    log.info("product-search: SKU lookup %d id(s) -> %d exist", len(ids), len(existing))
    return set(existing)


def split_data_uri(data_uri: str) -> tuple[str, bytes]:
    """Split a base64 data URI into (mime_type, raw_bytes).

    Used to turn the `image` field of a chat request (which we pass to the VLM
    verbatim) into the raw bytes product-search's /search/image expects.
    Raises ValueError on a malformed URI / bad base64 so the endpoint can
    return a clean 400.
    """
    if not data_uri.startswith("data:") or "," not in data_uri:
        raise ValueError("image must be a base64 data URI, e.g. data:image/png;base64,...")
    header, b64 = data_uri.split(",", 1)
    mime = header[len("data:") :].split(";", 1)[0] or "application/octet-stream"
    try:
        raw = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("image data URI has an invalid base64 payload") from exc
    if not raw:
        raise ValueError("image data URI decoded to zero bytes")
    return mime, raw
