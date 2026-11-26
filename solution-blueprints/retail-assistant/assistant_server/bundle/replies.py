# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""The BundleTurn result shape, plus every FIXED (non-LLM) reply string a
bundle turn can produce: clarifying questions and the various dead-end
explanations (over budget, nothing found, an edit that isn't possible). These
are template strings, not model output -- a bundle turn either hands
`products` on to the graph's responder_node for an LLM-phrased reply, or
returns one of these fixed strings and skips the responder entirely.
"""

from dataclasses import dataclass, field
from typing import Optional

_ORDINAL_WORDS = (
    "zeroth",
    "first",
    "second",
    "third",
    "fourth",
    "fifth",
    "sixth",
    "seventh",
    "eighth",
    "ninth",
    "tenth",
)


def ordinal(n: int) -> str:
    if 0 <= n < len(_ORDINAL_WORDS):
        return _ORDINAL_WORDS[n]
    return f"{n}th"


@dataclass
class BundleTurn:
    """What a bundle turn hands back to the graph / SSE path.

    `response` non-empty means a fixed, deterministic reply was already
    produced (clarify / over-budget / no-match) -- the caller should NOT run
    the responder LLM and should treat the turn as done. `response` empty
    means the solver found something: `products` carries the new item(s) to
    hand to the existing responder_node, exactly like a product_search hit.

    `total` is the solver's own authoritative price for the WHOLE look
    (bundles[0]["total"] -- everything, including cart-locked items already
    excluded from `products` for display). None on every dead-end (nothing
    to total). Passed through to build_responder_messages so the responder
    STATES this number rather than re-deriving one from whichever items it
    happens to narrate.

    `owned_in_look` -- the subset of the look's items that are already in the
    customer's cart (id/title only, same slim shape as `items` in
    convo["last_bundle"]). These are NOT repeated in `products` (nothing to
    re-add), but the responder needs to know they exist so it can say "you
    already have X" instead of silently omitting them with no explanation.
    Empty on every dead-end and on a plain build/replace/augment that didn't
    lock anything already-owned.
    """

    response: str
    products: list[dict] = field(default_factory=list)
    convo: dict = field(default_factory=dict)
    total: Optional[float] = None
    owned_in_look: list[dict] = field(default_factory=list)


def clarify_text(missing_budget: bool, missing_profile: bool, needs_cart_basis: bool = False) -> str:
    cart_q = (
        "would you like me to build around something already in your cart, or "
        "start with a fresh look that leaves it out"
    )
    if not needs_cart_basis:
        if missing_budget and missing_profile:
            return "What's your budget, and what's the occasion -- beach, office, a casual weekend, or a garden party?"
        if missing_budget:
            return "What's your budget for this?"
        return "What's the occasion -- beach, office, a casual weekend, or a garden party?"
    if missing_budget and missing_profile:
        return (
            "A few things first: what's your budget, what's the occasion -- beach, office, "
            f"a casual weekend, or a garden party -- and {cart_q}?"
        )
    if missing_budget:
        return f"What's your budget for this, and {cart_q}?"
    if missing_profile:
        return f"What's the occasion -- beach, office, a casual weekend, or a garden party -- and {cart_q}?"
    return cart_q[0].upper() + cart_q[1:] + "?"


def budget_scope_clarify_text(budget: float, locked_cost: float) -> str:
    """Asked once, only when the look is being built around something
    already owned (the cart, or a specific anchored item) that has a
    nonzero cost -- disambiguates whether the stated budget is on top of
    that cost or covers it too, so the total quoted back to the customer
    later means what they intended it to mean."""
    return (
        f"Just to confirm: is your ${budget:g} for the new pieces only, on top of what's "
        f"already in your cart (about ${locked_cost:g} there), or ${budget:g} total for the "
        "whole look including what's already in your cart?"
    )


def over_or_no_match_text() -> str:
    # Same phrasing for both dead ends: the cart is already at/over budget,
    # or the solver found nothing good within what's left -- including a
    # technically affordable bundle it rejected as a poor style match (see
    # ps_bundle_solver's min_coherence_score floor).
    return (
        "I can't put together a good outfit within that budget on top of what's "
        "already in your cart. You could raise your budget a bit, or I can help "
        "you pick individual pieces instead of a full look -- just let me know."
    )


def not_shown_edit_text(verb: str, shown_items: list[dict]) -> str:
    """The customer asked to swap/drop a piece that isn't among what's
    CURRENTLY shown (see as_bundle_matching._shown_bundle_items's docstring
    for why "shown", not "anywhere in the look", is the right scope). Names
    what IS in view so the customer has something to react to immediately.
    `verb` is "swap" or "remove", so the follow-up question reads naturally
    for whichever action was asked for."""
    titles = ", ".join(str(it.get("title") or it.get("id")) for it in shown_items if it.get("title") or it.get("id"))
    return (
        f"I haven't shown you that piece yet, so I can't {verb} it. Right now "
        f"you're looking at: {titles}. Which one would you like to {verb}?"
    )


def cant_drop_text(title: Optional[str]) -> str:
    """The customer asked to drop a piece, but the solver found no valid
    result at all -- a rare, defensive dead end (see bundle.edit.
    run_bundle_drop_turn), since dropping a core item with nothing to fill
    the slot is itself a valid, if incomplete, result. Offers the two real
    alternatives rather than a dead end: swap it (a substitute IS possible,
    that's a different mechanism) or drop a different piece instead."""
    name = title or "that piece"
    return (
        f"I can't drop {name} and leave that spot empty -- this look needs something "
        "there to hold together. Want me to swap it for something else instead, or "
        "pick a different piece to leave out?"
    )


def augment_budget_ceiling_text(next_ordinal: str) -> str:
    return (
        f"I can't fit a {next_ordinal} piece into this look within your current budget. "
        "Raise the budget a bit and I'll see what else I can add."
    )


def augment_slot_unavailable_text(new_budget: Optional[float] = None) -> str:
    """The customer asked to add a specific accessory (bundle.matching.
    _match_augment_target resolved a slot), but that slot isn't part of this
    look's occasion profile at all -- e.g. jewellery for a beach look --
    regardless of budget. Distinct from augment_budget_ceiling_text, which
    is for a slot the profile DOES offer but nothing in it fits the price.

    `new_budget`, when given, is a budget the SAME message stated and that
    bundle.edit.run_bundle_augment_turn has just stored on the look -- the
    reply says so, since the decline would otherwise read as if the whole
    message (budget change included) had been ignored."""
    prefix = f"I've updated your budget to ${new_budget:g}. " if new_budget is not None else ""
    return (
        prefix + "That kind of piece doesn't really fit this look, so I haven't added it. "
        "If you'd like one more piece that suits it, just say \"add another piece\" and I'll pick one."
    )


def cant_restore_text(title: Optional[str]) -> str:
    """The customer asked to bring back a piece they'd previously dropped
    from this look (bundle.matching._match_restore_target matched it), but
    forcing it back in no longer fits -- the budget was lowered since, or
    something else already locked (cart additions) leaves no room. Distinct
    from augment_budget_ceiling_text's wording since this names the specific
    piece rather than a generic "next piece"."""
    name = title or "that piece"
    return f"I can't fit {name} back in within your current budget. Raise the budget a bit " "and I'll add it back."
