# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Client for everything assistant-server reads/writes in session-store.

session-store is one backend service, so it gets one client. The file is split
into sections rather than three modules -- they share the same base URL and the
same session_id validator, so keeping them together avoids duplicating that
helper three times:

  * Messages / history   -- the conversation transcript.
  * Cart                 -- the persistent shopping cart.
  * Conversational state -- last_shown / focus / pending / last_mutation, ridden
                            on session-store's existing /context JSONB so no new
                            table or endpoint is needed.
"""

import logging
import re
from typing import Optional

import httpx
from as_config import HISTORY_LIMIT, SESSION_STORE_URL

log = logging.getLogger("assistant-server")

_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_TIMEOUT = 10.0


def _validate_session_id(session_id: str) -> str:
    if not _SESSION_ID_RE.fullmatch(session_id):
        raise ValueError("invalid session_id format")
    return session_id


# ============================================================================
# Messages / history
# ============================================================================


async def get_history(session_id: str) -> list[dict]:
    safe_session_id = _validate_session_id(session_id)
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        resp = await client.get(
            f"{SESSION_STORE_URL}/sessions/{safe_session_id}/messages",
            params={"limit": HISTORY_LIMIT},
        )
        resp.raise_for_status()
        return resp.json()


async def append_message(session_id: str, role: str, content: str) -> None:
    safe_session_id = _validate_session_id(session_id)
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        resp = await client.post(
            f"{SESSION_STORE_URL}/sessions/{safe_session_id}/messages",
            json={"role": role, "content": content},
        )
        resp.raise_for_status()


# ============================================================================
# Cart
#
# Contract (session-store/main.py):
#   GET    /sessions/{id}/cart              -> CartOut
#   POST   /sessions/{id}/cart/items        -> CartOut  (INCREMENTS quantity)
#   PUT    /sessions/{id}/cart/items/{sku}  -> CartOut  (SETS absolute qty;
#                                                        404 if sku not present)
#   DELETE /sessions/{id}/cart/items/{sku}  -> CartOut  (idempotent)
#   DELETE /sessions/{id}/cart              -> CartOut  (clear)
# Every mutation returns the full cart, so a cart turn can confirm the new state
# without a second round-trip. set_quantity returns None (not raise) on 404 so
# the caller can fall back to an add.
# ============================================================================


async def get_cart(session_id: str) -> dict:
    safe = _validate_session_id(session_id)
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        resp = await client.get(f"{SESSION_STORE_URL}/sessions/{safe}/cart")
        resp.raise_for_status()
        return resp.json()


async def add_item(
    session_id: str,
    sku: str,
    quantity: int = 1,
    title: Optional[str] = None,
    unit_price: Optional[float] = None,
    currency: Optional[str] = None,
    image_url: Optional[str] = None,
    metadata: Optional[dict] = None,
) -> dict:
    """POST: add `quantity` of `sku`, incrementing if the line already exists.
    The display fields are a snapshot pinned at add-time (price included), which
    is what keeps cart prices verified rather than model-recalled. `metadata`
    carries attribute context (category / style / brand / description) so a
    later remove can resolve a line by type or attribute ("the white shorts")
    without re-fetching the catalog."""
    safe = _validate_session_id(session_id)
    body: dict = {"sku": sku, "quantity": quantity}
    if title is not None:
        body["title"] = title
    if unit_price is not None:
        body["unit_price"] = unit_price
    if currency is not None:
        body["currency"] = currency
    if image_url is not None:
        body["image_url"] = image_url
    if metadata:
        body["metadata"] = metadata
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        resp = await client.post(f"{SESSION_STORE_URL}/sessions/{safe}/cart/items", json=body)
        resp.raise_for_status()
        return resp.json()


async def set_quantity(session_id: str, sku: str, quantity: int) -> Optional[dict]:
    """PUT: set an existing line to an absolute quantity. Returns None if the
    sku isn't in the cart (session-store answers 404) so the caller can fall
    back to add rather than surfacing an error."""
    safe = _validate_session_id(session_id)
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        resp = await client.put(
            f"{SESSION_STORE_URL}/sessions/{safe}/cart/items/{sku}",
            json={"quantity": quantity},
        )
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return resp.json()


async def remove_item(session_id: str, sku: str) -> dict:
    """DELETE a line. Idempotent -- removing an absent sku still returns the
    (unchanged) cart."""
    safe = _validate_session_id(session_id)
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        resp = await client.delete(f"{SESSION_STORE_URL}/sessions/{safe}/cart/items/{sku}")
        resp.raise_for_status()
        return resp.json()


async def clear_cart(session_id: str) -> dict:
    safe = _validate_session_id(session_id)
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        resp = await client.delete(f"{SESSION_STORE_URL}/sessions/{safe}/cart")
        resp.raise_for_status()
        return resp.json()


# ============================================================================
# Conversational state
#
# The cross-turn state the cart / reference-resolution layer needs so the
# customer can say "the first one", "add it", "the cheapest", "the second one":
#   last_shown    -- product cards last rendered, in on-screen order (ordinal 1
#                    == the card badged "1"); the filtered `shown` set.
#   focus         -- the item just opened / acted on (referent for "it"/"them").
#   pending       -- an unresolved disambiguation, or a by-name add awaiting
#                    "yes".
#   last_mutation -- the last cart change, for undo.
#
# Rather than a new table + endpoints, this rides session-store's existing
# per-session context (GET/PUT /sessions/{id}/context, JSONB, shallow-merge)
# under one reserved key. A PUT with merge=true replaces just that key and
# leaves any other context untouched -- no session-store change, no migration.
# ============================================================================

# Reserved sub-key inside the session `context` blob. Leading underscore marks
# it as assistant-internal so it won't collide with any product context a future
# feature might store alongside it.
_CONVO_KEY = "_convo"


async def get_convo(session_id: str) -> dict:
    """Return the conversational-state blob for the session, or {} if none.

    Best-effort read: session-store returns an empty context for an unknown
    session, so a fresh session simply yields {} and the caller starts clean.
    """
    safe = _validate_session_id(session_id)
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        resp = await client.get(f"{SESSION_STORE_URL}/sessions/{safe}/context")
    # Conversational state is non-critical: a non-2xx (e.g. a transient
    # session-store error) degrades to empty state rather than aborting the
    # turn. We don't raise_for_status here for that reason.
    if resp.status_code >= 300:
        log.warning("get_convo: session-store returned %d; starting empty", resp.status_code)
        return {}
    context = resp.json().get("context") or {}
    convo = context.get(_CONVO_KEY)
    return convo if isinstance(convo, dict) else {}


async def set_convo(session_id: str, convo: dict) -> None:
    """Persist the conversational-state blob.

    merge=true shallow-merges at the top level of `context`, so this replaces
    the whole `_convo` sub-object while preserving any sibling context keys.
    """
    safe = _validate_session_id(session_id)
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        resp = await client.put(
            f"{SESSION_STORE_URL}/sessions/{safe}/context",
            json={"context": {_CONVO_KEY: convo}, "merge": True},
        )
        resp.raise_for_status()
