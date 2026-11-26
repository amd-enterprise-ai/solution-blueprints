# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Small shared building blocks used across the cart turn engine
(cart/turn.py, cart/intent.py, cart/resolver.py, cart/ops.py):
the CartTurn result shape, projecting a product-search hit down to what's
worth persisting, and price/text formatting helpers.
"""

from dataclasses import dataclass, field
from typing import Optional

# Product fields worth keeping in conversational state / a cart snapshot.
# score / matched_via (internal ranking) and the raw `image` field (may be a
# large data blob) are dropped; image_url is enough for the cart card.
_KEEP_FIELDS = (
    "id",
    "title",
    "description",
    "category",
    "brand",
    "style",
    "price",
    "currency",
    "image_url",
)

# Above this an add/set is almost certainly a fat-finger or a stress test;
# clamp so we never send session-store a quantity it would 422 on (schema
# caps at 999).
_MAX_QTY = 999


def slim_product(p: dict) -> dict:
    """Project a product-search hit down to the fields we persist / snapshot."""
    return {k: p.get(k) for k in _KEEP_FIELDS if p.get(k) is not None}


def _money(amount: Optional[float], currency: Optional[str]) -> str:
    if amount is None:
        return "price unavailable"
    return f"{amount:g} {currency or ''}".strip()


def _first_sentence(text: Optional[str], limit: int = 160) -> str:
    text = (text or "").strip().replace("\n", " ")
    if not text:
        return ""
    head = text.split(". ", 1)[0]
    if len(head) > limit:
        head = head[: limit - 1].rstrip() + "…"
    return head


@dataclass
class CartTurn:
    """What a cart turn hands back to the graph / SSE path."""

    response: str
    cart: dict
    convo: dict
    # Cart turns render no new search cards; the cart itself rides ChatResponse
    # .cart (/chat) or an `event: cart` frame (SSE). Kept for a uniform shape.
    products: list[dict] = field(default_factory=list)
    # True only for a successful "replace" (see cart.ops._do_replace /
    # bundle.edit.run_bundle_replace_turn): the graph routes those to
    # responder_node for an LLM-phrased reply, exactly like a normal bundle
    # hit, instead of the usual templated cart_node -> END path.
    is_bundle: bool = False
    # True only for cart.turn.run_cart_turn's op=="none" dead end when the
    # message reads as a genuine informational question ("what is it made
    # of?") rather than negation/irrealis/sarcasm/bare ack -- see that
    # module's docstring on the op=="none" branch. Same shape as is_bundle:
    # response is deliberately left empty and the graph/SSE paths hand off
    # to responder_node for a real, convo-grounded answer instead of the
    # usual templated cart_node -> END dead end.
    is_chat_fallback: bool = False
    # True when the customer just confirmed checkout -- the caller triggers
    # the frontend's own Check out flow.
    checkout: bool = False


def turn(response: str, cart: dict, convo: dict) -> CartTurn:
    return CartTurn(response=response, cart=cart, convo=convo)
