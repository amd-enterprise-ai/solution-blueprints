# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Cart turn engine for assistant-server.

Once router_node decides route == "cart_action", run_cart_turn below runs:

  1. parse    -- cart.intent.parse_intent turns the message into a
                 structured intent {op, targets, quantity, confirm, cancel}.
  2. resolve  -- cart.resolver.resolve_target turns each target into a
                 concrete product. add resolves against last_shown; remove/
                 set resolve against the CART (you can't remove what isn't in
                 it, so remove never calls product-search). A name an add
                 can't find on screen falls to a product-search + "is this
                 it? (yes)" confirm (cart.ops._resolve_by_name).
  3. execute  -- deterministic calls to session-store's cart API
                 (cart.ops's cart helpers).
  4. reply    -- a TEMPLATED confirmation from the returned cart
                 (cart.ops.render_cart / _added_reply -- prices come from
                 the cart snapshot, so a cart turn can't misquote them).

cart/ops.py holds the actual per-operation handlers (_do_add, _do_remove,
_do_set_qty, _do_open, _do_replace) and the pending disambiguation/
confirmation resolver; this module is just the top-level dispatch shared by
the graph's cart_node and the SSE path.
"""

import json
import logging
import re
from typing import Optional

import as_session_client as session_client
from bundle.edit import run_bundle_augment_turn, run_bundle_restore_turn
from bundle.intent import _message_states_a_number, fast_parse_augment, parse_bundle_intent
from bundle.matching import _match_augment_target, _match_restore_target

from .common import CartTurn, turn
from .intent import _has_add_verb, parse_intent
from .ops import (
    _apply_undo,
    _do_add,
    _do_checkout,
    _do_open,
    _do_remove,
    _do_replace,
    _do_set_qty,
    _handle_pending,
    render_cart,
)

log = logging.getLogger("assistant-server")

# cart.intent.parse_intent's op=="none" is a catch-all bucket: negation
# ("don't add anything" -- surfaced separately via intent["cancel"], handled
# first below), irrealis, sarcasm, bare acknowledgement ("ok", "sure",
# "nah") -- AND a genuine informational question about the item ("what is
# it made of?", "does it run small?", "is this machine washable?"). Only the
# last one deserves a real answer instead of the canned reply below -- see
# the op=="none" branch's comment for why this is decided HERE rather than
# by a broader ROUTER_PROMPT rewrite.
#
# Deliberately broad on recall, not precision: matched on a literal trailing
# "?" OR a leading question word/auxiliary. A false positive here (a non-
# question that happens to start with "how"/"would"/etc.) just means an
# ordinary chat-shaped answer instead of the canned fallback -- by this
# point `op` is already "none", so no cart mutation is at stake either way.
# A simple anchored alternation, no nested/overlapping quantifiers -- linear
# time, CodeQL-safe.
#
# Deliberately EXCLUDES the negative-contraction auxiliaries (don't/doesn't/
# didn't/can't/won't/...): without a trailing "?" (already covered above),
# these overwhelmingly open a negation/refusal statement, not a question --
# e.g. cart.intent's own golden example ("don't add anything yet" ->
# op=="none" with no intent["cancel"], so it reaches this function) would
# otherwise match "don't" and get misrouted to a chat-shaped non-answer
# instead of the canned "I won't change anything" framing. A real question
# phrased with one of these ("don't you have this in black?") still ends in
# "?" and is still caught by the first check.
_QUESTION_RE = re.compile(
    r"^(?:ok(?:ay)?|so|well|hmm)?[,! ]*"
    r"(what|what's|which|who|who's|whose|where|where's|when|why|how|how's|"
    r"is|are|was|were|do|does|did|"
    r"can|could|will|would|should)\b",
    re.IGNORECASE,
)


def _looks_like_question(message: str) -> bool:
    text = (message or "").strip()
    if not text:
        return False
    if text.endswith("?"):
        return True
    return bool(_QUESTION_RE.match(text))


async def run_cart_turn(
    session_id: str, message: str, convo: dict, history: Optional[list[dict]] = None, trace=None, timings=None
) -> CartTurn:
    """Handle one cart-route turn end to end. Shared by the graph's cart_node
    and the SSE path (which bypasses the graph), so cart logic lives in one
    place -- mirroring how graph.graph.run_image_search is shared for the image
    search path.

    `history` is forwarded only to the bundle-augment/restore backstops below
    (a named-accessory or restore match needs the same recent-turns context
    bundle.turn.run_bundle_turn gives them); every other cart operation here
    resolves against `convo`/the cart snapshot and has no use for it."""
    from as_trace import NO_TIMINGS  # local import avoids an import cycle

    timings = timings or NO_TIMINGS
    convo = dict(convo or {})  # copy: we return the mutated version for persistence
    shown = convo.get("last_shown") or []
    focus = convo.get("focus")
    pending = convo.get("pending")

    with timings.step("cart"):
        cart = await session_client.get_cart(session_id)
    cart_items = cart.get("items") or []

    with timings.step("parse"):
        intent = await parse_intent(message, convo, cart)
    if trace:
        trace.action(f"cart intent: {json.dumps({k: v for k, v in intent.items() if k != 'unparsed'})}")

    if pending:
        result = await _handle_pending(session_id, intent, pending, convo, cart, cart_items, focus, trace)
        if result is not None:
            return result
        convo["pending"] = None  # topic change -> drop pending, handle fresh below

    if intent.get("unparsed"):
        return turn(
            "Sorry, I didn't catch that. You can refer to an item by its number "
            '(e.g. "add 1"), or say "show my cart".',
            cart,
            convo,
        )

    op = intent["op"]

    if op == "view":
        return turn(render_cart(cart), cart, convo)

    if op == "clear":
        if not cart_items:
            return turn("Your cart is already empty.", cart, convo)
        snapshot = [dict(it) for it in cart_items]
        cart = await session_client.clear_cart(session_id)
        convo["last_mutation"] = {"op": "clear", "items": snapshot}
        convo["focus"] = None
        return turn("Cleared your cart.", cart, convo)

    if op == "checkout":
        return await _do_checkout(cart, convo)

    if op == "undo":
        m = convo.get("last_mutation")
        if not m:
            return turn("There's nothing to undo yet.", cart, convo)
        cart = await _apply_undo(session_id, m)
        convo["last_mutation"] = None
        return turn("Done — I've reverted that. " + render_cart(cart), cart, convo)

    # "Add another thing" (or a specifically-named accessory, "add
    # sunglasses") can land on cart_action instead of bundle, since the
    # router classifies free text and isn't always consistent. Same backstop
    # idea as _do_replace: if there's a look to grow, hand it to the
    # bundle-augment path instead of resolving it as an ordinary catalog
    # lookup against whatever's on screen. bundle.intent.fast_parse_augment
    # only fires for a generic noun ("add another thing"); a specific name
    # needs bundle.matching._match_augment_target's LLM match instead (same
    # one bundle.turn.run_bundle_turn uses for this), which also resolves
    # WHICH accessory slot to fill -- so a real "add the boyfriend jeans"
    # (no accessory-slot match) still falls through to the ordinary
    # by-name resolution below.
    if op == "add" and convo.get("last_bundle"):
        # "add the bikini back" landing on cart_action too -- same backstop
        # idea as the augment case just below, mirroring bundle.turn.
        # run_bundle_turn's own ordering: a name matching something THIS
        # look already dropped (bundle.matching._match_restore_target
        # against convo["last_bundle"]["dropped_items"]) is checked before
        # the generic augment path, since it's a much higher-confidence
        # signal than a generic accessory-category guess -- and a dropped
        # CORE item (e.g. a bikini) has no accessory slot to resolve to at
        # all, so it would otherwise fall through to ordinary by-name
        # resolution below and most likely miss.
        dropped_items = convo["last_bundle"].get("dropped_items") or []
        if dropped_items:
            with timings.step("bundle_restore_match"):
                restore_sku = await _match_restore_target(message, dropped_items, history)
            if restore_sku:
                new_budget = None
                if _message_states_a_number(message):
                    with timings.step("bundle_parse"):
                        budget_intent = await parse_bundle_intent(message, history or [])
                    new_budget = budget_intent.get("budget")
                bundle_turn = await run_bundle_restore_turn(
                    session_id, restore_sku, convo, new_budget=new_budget, trace=trace, timings=timings
                )
                if bundle_turn.response:
                    return CartTurn(response=bundle_turn.response, cart=cart, convo=bundle_turn.convo, products=[])
                return CartTurn(
                    response="", cart=cart, convo=bundle_turn.convo, products=bundle_turn.products, is_bundle=True
                )

        augment_slot = None
        is_augment = fast_parse_augment(message)
        if not is_augment:
            with timings.step("bundle_augment_match"):
                augment_slot = await _match_augment_target(message, history)
            is_augment = augment_slot is not None
        if is_augment:
            # cart_action's own intent has no budget field, so "increase the
            # budget to 300, add sunglasses" needs its own explicit check
            # here, mirroring bundle.turn.run_bundle_turn's augment call:
            # bundle.intent.parse_bundle_intent (LLM-resolved, understands a
            # bare "increase to 700" with no currency marker) is trusted for
            # the figure, but only when THIS message actually states one --
            # that field is otherwise history-aware and would silently
            # backfill a stale number from several turns back.
            new_budget = None
            if _message_states_a_number(message):
                with timings.step("bundle_parse"):
                    budget_intent = await parse_bundle_intent(message, history or [])
                new_budget = budget_intent.get("budget")
            bundle_turn = await run_bundle_augment_turn(
                session_id, convo, new_budget=new_budget, required_slot=augment_slot, trace=trace, timings=timings
            )
            if bundle_turn.response:
                return CartTurn(response=bundle_turn.response, cart=cart, convo=bundle_turn.convo, products=[])
            return CartTurn(
                response="", cart=cart, convo=bundle_turn.convo, products=bundle_turn.products, is_bundle=True
            )

    # "add/remove zero" (or negative): an explicit no-op. Handled here so it
    # behaves the same whether the model labelled it add or remove. set_qty=0
    # is a real intent ("set it to 0" == remove the line) and is left to
    # _do_set_qty.
    q = intent.get("quantity")
    if op in {"add", "remove"} and isinstance(q, int) and q <= 0:
        return turn("Okay, I'll leave the cart as it is.", cart, convo)

    # A bare reference with no explicit add verb ("i mean the second dress",
    # "the first one") is the customer selecting / asking about an item, not
    # buying it. If the parser still labelled it "add" but the message has
    # no add/buy/take verb (and this isn't resolving a pending add -- that
    # path returned earlier), treat it as "open" (describe + focus), never a
    # silent cart mutation.
    if op == "add" and not _has_add_verb(message):
        op = "open"

    if op == "add":
        return await _do_add(session_id, intent, shown, focus, cart, convo, trace, timings)
    if op == "remove":
        return await _do_remove(session_id, intent, shown, focus, cart, convo, trace, timings)
    if op == "set_qty":
        return await _do_set_qty(session_id, intent, shown, focus, cart, convo)
    if op == "open":
        return await _do_open(session_id, intent, shown, focus, cart, convo)
    if op == "replace":
        return await _do_replace(session_id, intent, shown, cart, convo, trace, timings)

    # op == "none": negation / irrealis / sarcasm / bare ack / a genuine
    # question (see _QUESTION_RE above). Negation is unambiguous (the parser
    # already flags it via intent["cancel"]) and keeps the canned reply. A
    # question does NOT: the router's LLM classifier is subject to a
    # recency/anchoring bias that pulls a question right after a cart hit
    # toward cart_action even when ROUTER_PROMPT's chat bullet already lists
    # that exact phrasing as a chat example (confirmed via TRACE_TRANSCRIPT
    # on "what is it made of?" right after an add) -- graph.router's module
    # docstring and git history (see "fix: bugfix routing prompt - 2") show a
    # broad anti-anchoring ROUTER_PROMPT paragraph was already tried for this
    # exact bug class and reverted for regressing real cart_action commands
    # elsewhere, with an explicit note to use a narrower deterministic
    # backstop instead next time. This IS that backstop: by the time we're
    # here, cart.intent.parse_intent (a second, more targeted LLM call) has
    # already confirmed there's no actual mutation to make, so routing a
    # question on to responder_node for a real, convo-grounded answer
    # (is_chat_fallback -- see graph.graph._cart_gate / chat.sse.sse_chat)
    # can't misfire into a wrong cart mutation the way a router-level
    # override risked.
    if intent.get("cancel"):
        return turn("Okay, I won't change anything.", cart, convo)
    if _looks_like_question(message):
        return CartTurn(response="", cart=cart, convo=convo, products=[], is_chat_fallback=True)
    return turn("Okay — let me know what you'd like to add or view.", cart, convo)
