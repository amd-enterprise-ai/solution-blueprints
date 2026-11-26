# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Matches a bundle-route message against SPECIFIC items the customer can
already see -- what's shown, focused, or already in the cart -- rather than
against fixed vocabulary. Four distinct matching jobs live here:

  * _match_anchor_items      -- "build/base a NEW outfit around THIS item"
                                 (bundle.turn.run_bundle_turn's anchor step).
  * _match_look_edit_target  -- "swap/drop ONE piece of the ALREADY-BUILT
                                 look" (bundle.turn.run_bundle_turn's edit
                                 step, feeding bundle.edit's replace/drop
                                 turns).
  * _match_augment_target    -- "add a NEW, specifically-named accessory to
                                 the ALREADY-BUILT look" (bundle.turn.
                                 run_bundle_turn's augment step, feeding
                                 bundle.edit.run_bundle_augment_turn).
  * _match_restore_target    -- "bring back a piece PREVIOUSLY DROPPED from
                                 the look" (bundle.turn.run_bundle_turn's
                                 restore step, feeding bundle.edit.
                                 run_bundle_restore_turn).

All four are LLM calls that read the actual candidates/look contents rather
than trying to guess from wording -- the first two prompts cross-reference
each other's negative examples so the model doesn't conflate "start a look
around this" with "swap this piece of a look that already exists";
_match_augment_target's and _match_restore_target's prompts likewise treat
each other's case as a negative example ("add sunglasses" is a genuinely new
accessory unless sunglasses were just dropped from THIS look, in which case
it's a restore, not an augment), so the mechanisms don't overlap.

Also home to the small shaping helpers (`_anchor_candidates`, `_locked_cost`,
`_slim_bundle_items`, `_shown_bundle_items`) these matching jobs and
bundle.turn.run_bundle_turn share.
"""

import logging
import re
from typing import Optional

import as_product_client as product_client
from as_llm import chat_completion

from .intent import _extract_json

log = logging.getLogger("assistant-server")


def _anchor_candidates(convo: dict, cart_items: list[dict]) -> dict[str, dict]:
    """Union of what the customer could plausibly mean by 'this X' when
    asking to build a look around something specific: what's already in the
    cart, what's currently shown (convo["last_shown"]), and the focused item
    (convo["focus"]). Keyed by id, first-seen wins on a duplicate -- cart
    checked first, since a cart-origin entry carries `line_total` (needed
    for the cost lookup below), while a last_shown/focus-origin entry only
    carries `price`.

    Also serves as the price/cost lookup _locked_cost needs below -- a
    cart-origin entry carries `line_total` (what's already actually spent on
    that line), a last_shown/focus-origin entry carries `price` (catalog
    unit price, not yet purchased). Kept as one dict rather than two separate
    lookups since every caller that needs one also needs the other (match
    candidates for the LLM call, then cost for whichever it matched)."""
    candidates: dict[str, dict] = {}
    for it in cart_items:
        sku = it.get("sku")
        if sku and sku not in candidates:
            candidates[sku] = {
                "id": sku,
                "title": it.get("title"),
                "category": it.get("category"),
                "line_total": it.get("line_total"),
            }
    for it in convo.get("last_shown") or []:
        if it.get("id") and it["id"] not in candidates:
            candidates[it["id"]] = {
                "id": it["id"],
                "title": it.get("title"),
                "category": it.get("category"),
                "price": it.get("price"),
            }
    focus = convo.get("focus")
    if isinstance(focus, dict) and focus.get("id") and focus["id"] not in candidates:
        candidates[focus["id"]] = {
            "id": focus["id"],
            "title": focus.get("title"),
            "category": focus.get("category"),
            "price": focus.get("price"),
        }
    return candidates


def _locked_cost(locked: list[str], candidates: dict[str, dict], cart_sku_set: set[str]) -> float:
    """What's already 'spent' on the locked items, to subtract from the
    customer's stated budget before calling the solver -- a cart-origin
    item's real line total (that spend already happened), or a shown/
    focused-only item's catalog unit price (not purchased yet, but its cost
    is still part of THIS look's total). When `locked` is every cart sku
    (the plain cart_basis="cart" build), this sums to exactly
    cart.subtotal; when `locked` is an anchor sku that's also in the cart,
    or a mix of both sources, this generalizes correctly without a separate
    code path for each case. A candidate missing entirely degrades to 0,
    matching every other bundle budget calculation's fail-open shape in
    this module."""
    total = 0.0
    for sku in locked:
        item = candidates.get(sku)
        if item is None:
            continue
        if sku in cart_sku_set:
            total += float(item.get("line_total") or 0.0)
        else:
            total += float(item.get("price") or 0.0)
    return total


# "Build/base a NEW outfit/look around one or more SPECIFIC items" -- e.g.
# "create an outfit with this linen shirt", "build a look around the shoes I
# just added". LLM-matched against the union of what's shown/focused/already
# in the cart, mirroring _match_look_edit_target's design (read the actual
# candidates, don't guess from wording) but for a DIFFERENT intent: this is
# about STARTING a look with a fixed piece, not swapping a piece of one
# that's already built (that stays _match_look_edit_target's job -- the two
# prompts below cross-reference each other's negative examples so the LLM
# doesn't conflate them).
#
# Candidates are annotated "(already in your cart)" (see
# _build_anchor_match_messages) and the prompt explicitly tells the model to
# prefer that annotation when a generic, category-level phrase ("this pair
# of shorts") matches MORE THAN ONE candidate -- e.g. one pair of shorts
# just added to the cart plus two other pairs merely shown earlier in the
# same search. A generic "this X" after adding something to the cart
# overwhelmingly means what was just added, not a different item of the
# same category that was only shown earlier and never actually picked.
# Anchoring the match to cart membership (the only place a *specific*,
# already-chosen item is unambiguous) resolves this.
_ANCHOR_MATCH_SYSTEM_TEMPLATE = (
    "The customer can currently see, or already has in their cart, these items:\n"
    "{items}\n\n"
    "Decide whether the customer's LAST message asks to build or base a NEW outfit/look "
    "around one or more of these SPECIFIC items -- e.g. 'create an outfit with this linen "
    "shirt', 'build a look around the shoes I just added', 'using the blouse I found "
    "earlier, put together something for the office'.\n"
    "This is DIFFERENT from swapping one piece of a look that's ALREADY been built "
    "('change the shirt for something else' -- a separate mechanism, not this one) and "
    "different from a plain budget/occasion statement with no specific item named "
    "('official look under $300', 'anything else?', 'a look for a wedding', 'use what's "
    "already in my cart') -- none of those are anchor requests; set "
    "is_anchor_request=false for them even though they're still ordinary bundle requests.\n"
    "If is_anchor_request is true, set anchor_ids to the id(s) of the matching piece(s) "
    "FROM THE LIST ABOVE -- a LIST, since more than one item can be named ('with this "
    "shirt and these shoes'). If a named item is NOT in the list above (something not "
    "currently visible or owned), still set is_anchor_request=true but simply leave that "
    "item out of anchor_ids -- do not set is_anchor_request=false just because one of "
    "several named items can't be matched.\n"
    "IMPORTANT disambiguation rule: some items in the list are marked '(already in your "
    "cart)'. When the customer's phrasing is a GENERIC, category-level reference with no "
    "distinguishing detail -- no color, print, brand, or exact title, just 'this shirt' / "
    "'this pair of shorts' / 'these shoes' -- and MORE THAN ONE item in the list matches "
    "that category, ALWAYS prefer the one(s) marked '(already in your cart)'. After adding "
    "something to the cart, a generic 'this X' overwhelmingly means what was just added, "
    "NOT a different item of the same category that was only shown earlier and never "
    "actually picked. Only match an item that is NOT marked '(already in your cart)' when "
    "the customer's own wording clearly distinguishes it -- a specific detail ('the "
    "striped ones', 'the floral pair'), or an explicit contrast with the cart ('the ones "
    "you just showed me, not what's in my cart').\n"
    "For example, given a list containing a linen shirt and a pair of sandals:\n"
    "- 'create an outfit with this linen shirt' -> "
    '{{"is_anchor_request": true, "anchor_ids": ["<the shirt\'s id>"]}}\n'
    "- 'official look under $300' (no item named) -> "
    '{{"is_anchor_request": false, "anchor_ids": []}}\n'
    "- 'use what's already in my cart' (the whole cart, not one named piece) -> "
    '{{"is_anchor_request": false, "anchor_ids": []}}\n'
    "- 'change the shirt for something else' (swap wording, not building a new look) -> "
    '{{"is_anchor_request": false, "anchor_ids": []}}\n'
    'Reply with ONLY a JSON object: {{"is_anchor_request": true|false, "anchor_ids": '
    "[<id(s) from the list above>]}}. No prose, no markdown fences."
)


def _build_anchor_match_messages(
    message: str, items: list[dict], cart_sku_set: set[str], history: list[dict]
) -> list[dict]:
    lines = [
        f'{it["id"]}: {it.get("title") or "(untitled)"}'
        + (f' [{it["category"]}]' if it.get("category") else "")
        + (" (already in your cart)" if it["id"] in cart_sku_set else "")
        for it in items
        if it.get("id")
    ]
    system = _ANCHOR_MATCH_SYSTEM_TEMPLATE.format(items="\n".join(lines))
    messages = [{"role": "system", "content": system}]
    messages += [{"role": m["role"], "content": m["content"]} for m in history[-6:]]
    messages.append({"role": "user", "content": message})
    return messages


async def _match_anchor_items(
    message: str, items: list[dict], cart_sku_set: set[str], history: list[dict]
) -> list[str]:
    """Which of `items`' ids the customer named as the basis for a NEW look.
    [] both when the message isn't an anchor request at all, and when it is
    one but names something not in `items` (there's no dedicated "I can't
    do that" reply for this case; an anchor request for an unmatched item
    just falls through to the ordinary clarify/build flow with no anchor
    applied).

    `cart_sku_set` is passed through purely so the prompt can mark which
    candidates are already in the cart -- see the module note above
    _ANCHOR_MATCH_SYSTEM_TEMPLATE for why that annotation exists (a generic
    "this shirt" is otherwise ambiguous among several same-category
    candidates, several of which were only ever shown, not actually
    bought). `history` (last few turns, mirroring bundle.intent's own
    parser) lets a deictic reference ("that one", "yes, use it") resolve
    against something named earlier rather than only the current message.
    Fails closed to [] on any error, the same degrade-safe shape every other
    bundle LLM call in this module uses."""
    if not items:
        return []
    valid_ids = {it["id"] for it in items if it.get("id")}
    if not valid_ids:
        return []
    try:
        raw = await chat_completion(
            _build_anchor_match_messages(message, items, cart_sku_set, history), temperature=0.0
        )
    except Exception:
        log.exception("bundle: anchor-match LLM call failed")
        return []
    parsed = _extract_json(raw)
    if not isinstance(parsed, dict) or not parsed.get("is_anchor_request"):
        return []
    raw_ids = parsed.get("anchor_ids")
    if not isinstance(raw_ids, list):
        return []
    return [i for i in raw_ids if isinstance(i, str) and i in valid_ids]


def _slim_bundle_items(items: list[dict]) -> list[dict]:
    """id/title/category only -- just enough for _match_look_edit_target to
    show the customer's current look to an LLM, and small enough to persist
    in convo["last_bundle"] every turn without bloating session-store state.
    Sourced straight from a /bundle/solve response's `items` (already in
    hand at every convo["last_bundle"] write site) -- no extra network call,
    no dependency on cart.common's own (differently-shaped) slimming."""
    return [{"id": it["id"], "title": it.get("title"), "category": it.get("category")} for it in items if it.get("id")]


def _shown_bundle_items(convo: dict, last_bundle: dict) -> list[dict]:
    """The subset of last_bundle["items"] the customer has actually SEEN,
    not the whole look. convo["last_shown"] is the same "what's currently in
    view" tracker cart.ops's own _do_add/_do_replace resolve ordinals/
    names against -- reusing it here (rather than the full look) keeps this
    consistent with how the rest of the app already treats "shown": a
    request naming something outside it degrades to a clarify
    (bundle.replies.not_shown_edit_text) instead of silently acting on a
    piece the customer never actually saw (e.g. an accessory the responder
    didn't cite in its last reply, and so was never rendered as a card
    either -- see graph.responder.select_cited_products)."""
    shown_ids = {it.get("id") for it in (convo.get("last_shown") or []) if it.get("id")}
    if not shown_ids:
        return []
    return [it for it in (last_bundle.get("items") or []) if it.get("id") in shown_ids]


# "Change/swap/replace ONE piece of the current look for something else,
# keep the rest" OR "drop ONE piece entirely, nothing in its place" -- this
# is the part of the mechanism that decides WHICH piece and WHICH of the two
# actions, and it is deliberately independent of any fixed vocabulary
# (unlike bundle.intent.fast_parse_replace_hint, a cheap router-level
# shortcut for the common explicit-verb swap phrasing -- there's no drop
# equivalent of that shortcut, this LLM call is the only path to a drop). A
# short LLM call reading the look's own contents generalizes to any future
# item or wording ("the blouse isn't really my style", "can you find a
# different belt", "we don't need the sarong, we already have a dress")
# without any code change -- the same way
# bundle.intent.parse_bundle_intent's occasion matching is LLM-driven
# rather than a profile keyword list.
#
# Three-way ACTION outcome (not just found/not-found): a message can (a) not
# be a swap/drop request at all ("increase the budget"), (b) ask to REPLACE
# one piece with a different one, or (c) ask to DROP one piece with nothing
# put in its place. Each of (b)/(c) then has its own found/not-found split
# against what's currently shown -- see the module note above this block for
# why silently falling through to normal handling on a not-found piece would
# be confusing, not degrade-safe.
_LOOK_EDIT_MATCH_SYSTEM_TEMPLATE = (
    "The customer can currently see these pieces of their assembled outfit/look:\n"
    "{items}\n\n"
    "Decide what, if anything, the customer's LAST message asks to do to ONE "
    "specific piece of this look, keeping the rest unchanged. There are three "
    "possible outcomes for `action`:\n"
    "- \"replace\": swap ONE named piece for a DIFFERENT one -- e.g. 'I don't "
    "love the shoes, try another pair', 'the blouse isn't really my style', "
    "'can you find a different belt', 'swap the shorts', 'change the flats "
    "for other'. The slot should still be filled, just with something else.\n"
    '- "drop": remove ONE named piece from the look ENTIRELY -- nothing takes '
    "its place -- e.g. 'we don't need the sarong, we already have a dress', "
    "'skip the belt, I already have one', 'leave out the hat', 'that sarong "
    "isn't necessary if we already have a dress'. The deciding signal is that "
    "the customer wants ONE LESS piece, not a substitute for it.\n"
    '- "none": anything else -- a request for a whole different set with '
    "nothing specific named ('any other options?', 'show me something else', "
    "'got any other looks?' -- these regenerate everything, not touch one "
    "named piece), a new budget, adding an extra piece, or a general "
    "question.\n"
    "The deciding signal between replace and drop is whether the customer "
    "wants a SUBSTITUTE (replace) or NOTHING in that slot (drop) -- not the "
    "presence of any particular word ('other'/'else'/'don't need' can each "
    "show up in either).\n"
    'If action is "replace" or "drop", set target_id to the id of the '
    "matching piece FROM THE LIST ABOVE. If the piece they're naming is NOT "
    "in the list above (something not currently visible to them), still set "
    "the action (replace or drop, whichever applies) but leave target_id "
    'null -- do NOT fall back to action="none" just because you can\'t find '
    "a match; those are different outcomes with different replies.\n"
    "For example, given a list containing a blouse, trousers, and shoes:\n"
    '- "change the shoes for something else" -> '
    '{{"action": "replace", "target_id": "<the shoes\' id>"}}\n'
    '- "we don\'t need the trousers, I already have a skirt" -> '
    '{{"action": "drop", "target_id": "<the trousers\' id>"}}\n'
    '- "can you swap the sunglasses for something else" (no sunglasses in '
    'the list) -> {{"action": "replace", "target_id": null}}\n'
    '- "remove the sunglasses" (no sunglasses in the list) -> '
    '{{"action": "drop", "target_id": null}}\n'
    '- "remove the trousers" -> '
    '{{"action": "drop", "target_id": "<the trousers\' id>"}}\n'
    '- "any other options?" (nothing specific named) -> '
    '{{"action": "none", "target_id": null}}\n'
    'Reply with ONLY a JSON object: {{"action": "replace"|"drop"|"none", '
    '"target_id": "<id from the list above>" or null}}. No prose, no '
    "markdown fences."
)


def _build_look_edit_match_messages(message: str, items: list[dict], history: list[dict]) -> list[dict]:
    lines = [
        f'{it["id"]}: {it.get("title") or "(untitled)"}' + (f' [{it["category"]}]' if it.get("category") else "")
        for it in items
        if it.get("id")
    ]
    system = _LOOK_EDIT_MATCH_SYSTEM_TEMPLATE.format(items="\n".join(lines))
    messages = [{"role": "system", "content": system}]
    messages += [{"role": m["role"], "content": m["content"]} for m in history[-6:]]
    messages.append({"role": "user", "content": message})
    return messages


async def _match_look_edit_target(message: str, items: list[dict], history: list[dict]) -> tuple[str, Optional[str]]:
    """Returns (action, target_id) where action is "replace", "drop", or
    "none". "none" means the message isn't asking to edit one specific piece
    at all (fall through to bundle.turn.run_bundle_turn's normal budget/
    occasion handling). "replace"/"drop" with target_id=None means it IS
    that kind of request but for something not in `items` -- the caller
    should show bundle.replies.not_shown_edit_text, NOT fall through (see
    the module note above for why those two cases must be kept distinct).
    `history` (last few turns, mirroring bundle.intent's own parser) lets a
    deictic follow-up ("ok let's swap this", "yes, drop it") resolve against
    the piece named earlier in the exchange rather than only the current
    message, which on its own may name no item at all. Fails closed to
    ("none", None) on any error or malformed reply, the same degrade-safe
    shape every other bundle LLM call in this module uses -- a missed edit is
    a worse experience than a wrongly-blocked one, but never a broken one."""
    if not items:
        return "none", None
    valid_ids = {it["id"] for it in items if it.get("id")}
    if not valid_ids:
        return "none", None
    try:
        raw = await chat_completion(_build_look_edit_match_messages(message, items, history), temperature=0.0)
    except Exception:
        log.exception("bundle: look-edit-match LLM call failed")
        return "none", None
    parsed = _extract_json(raw)
    if not isinstance(parsed, dict):
        log.warning("bundle: look-edit-match returned no JSON object; raw=%r", raw[:300])
        return "none", None
    action = parsed.get("action")
    if action not in ("replace", "drop"):
        log.info("bundle: look-edit-match action=%r (not replace/drop); raw=%r", action, raw[:300])
        return "none", None
    sku = parsed.get("target_id")
    sku = sku if isinstance(sku, str) and sku in valid_ids else None
    return action, sku


# Words that never name a piece of the look -- stripped from a drop message
# before comparing what's left against the shown items' own title/category.
_DROP_NAME_STOPWORDS = {
    "remove", "drop", "delete", "ditch", "lose", "skip", "take", "out", "get", "rid", "of",
    "the", "a", "an", "my", "this", "that", "these", "those", "it", "from", "please",
    "outfit", "look", "ensemble", "set", "combo", "bundle", "can", "you", "i", "to", "and",
}  # fmt: skip


def _name_tokens(text: str) -> set[str]:
    # Trailing "s" stripped so "flats"/"flat" and "shoes"/"shoe" compare equal.
    return {w[:-1] if len(w) > 3 and w.endswith("s") else w for w in re.findall(r"[a-z]+", text.lower())}


def _resolve_shown_by_name(message: str, shown_items: list[dict]) -> list[dict]:
    """Deterministic fallback for a drop request _match_look_edit_target did
    not classify. Returns the shown items whose own title + category cover
    EVERY content word of the message ("remove the ballet flats" -> the flats;
    "remove the shoes" -> the item categorised as shoes). A word that names
    nothing shown ("trench", "coat") makes the whole message match nothing, so
    the caller reports it as not shown instead of dropping a near-miss like a
    "Trench Coat Belt". A message with no content word at all ("remove it")
    matches every item, which the caller treats as ambiguous. Only title and
    category are consulted -- never free-text fields (see _shown_bundle_items)."""
    stop = {w[:-1] if len(w) > 3 and w.endswith("s") else w for w in _DROP_NAME_STOPWORDS}
    wanted = _name_tokens(message) - stop
    if not wanted:
        return list(shown_items)
    return [it for it in shown_items if wanted <= _name_tokens(f'{it.get("title") or ""} {it.get("category") or ""}')]


# "Add sunglasses" / "throw in a necklace" / "can you add a bag to this" --
# growing the look with a SPECIFIC, named accessory, as distinct from
# bundle.intent.fast_parse_augment's generic-placeholder case ("add another
# thing"/"one more item"), which never reaches here because bundle.turn.
# run_bundle_turn checks that cheap fast-path first. A real product name has
# no fixed vocabulary to match against (unlike the generic case), and also
# needs to be resolved to WHICH accessory slot the solver should fill -- both
# are semantic judgments, so this is an LLM call, mirroring
# _match_look_edit_target's role for replace/drop. The slot vocabulary itself
# is fetched from product-search's GET /bundle/accessory-slots (cached
# in-process, mirroring bundle.intent._profiles' own cache for profile_key)
# rather than hardcoded here -- bundle_rules.md's Slots table stays the
# single source of truth, the same rationale as bundle.intent.parse_bundle_
# intent's profile_key matching: a new accessory slot added to the rules
# file (or a category re-mapped to a different one) needs no code change
# here to be recognised.
_accessory_slots_cache: Optional[list[dict]] = None


async def _accessory_slots() -> list[dict]:
    global _accessory_slots_cache
    if _accessory_slots_cache is None:
        _accessory_slots_cache = await product_client.list_bundle_accessory_slots()
    return _accessory_slots_cache


_AUGMENT_MATCH_SYSTEM_TEMPLATE = (
    "Decide whether the customer's LAST message asks to ADD a brand-new accessory "
    "piece to their current outfit/look -- one that is NOT already part of it -- "
    "e.g. 'add sunglasses', 'throw in a necklace', 'can you add a bag to this', "
    "'I'd like a hat with this too'.\n"
    "This is DIFFERENT from editing a piece ALREADY in the look (swapping it for "
    "something else, or dropping it entirely -- a separate mechanism, not this "
    "one), different from a plain budget/occasion change with nothing specific "
    "named ('increase the budget to $300', 'any other options?'), and different "
    "from a message that explicitly asks to put the item straight into the "
    "shopping CART rather than into the outfit/look ('add sunglasses to my "
    "cart', 'buy the necklace', 'put the bag in my cart') -- an explicit cart "
    "instruction is a cart operation, not growing the look, even when it names "
    "an accessory-shaped item. Set is_add_request=false for all three of those.\n"
    "If is_add_request is true, set slot to the ONE closest matching category "
    "from this list (key: catalogue categories it covers):\n"
    "{slots}\n"
    "If the named item doesn't clearly match any category above (e.g. it names a "
    "top, bottom, or pair of shoes -- a CORE piece, not an accessory), still set "
    "is_add_request=true but leave slot null -- do NOT set is_add_request=false "
    "just because you can't match a slot; those are different outcomes.\n"
    "For example:\n"
    "{examples}"
    "- 'swap the shoes for something else' (editing an existing piece) -> "
    '{{"is_add_request": false, "slot": null}}\n'
    "- 'increase the budget to $300' (no item named) -> "
    '{{"is_add_request": false, "slot": null}}\n'
    "- 'add sunglasses to my cart' (explicit cart instruction) -> "
    '{{"is_add_request": false, "slot": null}}\n'
    'Reply with ONLY a JSON object: {{"is_add_request": true|false, "slot": '
    '"<one of the keys above>" or null}}. No prose, no markdown fences.'
)


def _build_augment_match_messages(message: str, slots: list[dict], history: list[dict]) -> list[dict]:
    slot_lines = "\n".join(f"- {s['key']}: {', '.join(s['categories'])}" for s in slots)
    # One worked example per slot, generated from its own catalogue category
    # -- ties the few-shot examples to whatever bundle_rules.md actually
    # defines right now, rather than hand-picking a couple of items.
    example_lines = "".join(
        f"- 'add {s['categories'][0].lower()}' -> " + '{"is_add_request": true, "slot": "%s"}\n' % s["key"]
        for s in slots
    )
    system = _AUGMENT_MATCH_SYSTEM_TEMPLATE.format(slots=slot_lines, examples=example_lines)
    messages = [{"role": "system", "content": system}]
    messages += [{"role": m["role"], "content": m["content"]} for m in (history or [])[-6:]]
    messages.append({"role": "user", "content": message})
    return messages


async def _match_augment_target(message: str, history: Optional[list[dict]] = None) -> Optional[str]:
    """The accessory slot (one of product-search's GET /bundle/accessory-
    slots keys) the customer asked to add a new, specifically-named piece
    for, or None -- both when the message isn't an add-a-new-piece request
    at all, and when it is one but names something that isn't an accessory
    slot (a core piece, or nothing this vocabulary covers). Callers can't
    tell those two None cases apart, same as _match_anchor_items -- there's
    no dedicated reply for "I can't add that", it just falls through to
    ordinary handling. `history` (last few turns, mirroring this module's
    other matchers) lets a short follow-up resolve against something named
    earlier. Fails closed to None on any error (including a failed
    _accessory_slots() fetch) or malformed reply, the same degrade-safe
    shape every other bundle LLM call in this module uses."""
    try:
        slots = await _accessory_slots()
        raw = await chat_completion(_build_augment_match_messages(message, slots, history or []), temperature=0.0)
    except Exception:
        log.exception("bundle: augment-match LLM call failed")
        return None
    parsed = _extract_json(raw)
    if not isinstance(parsed, dict) or not parsed.get("is_add_request"):
        return None
    slot = parsed.get("slot")
    valid_keys = {s["key"] for s in slots}
    return slot if slot in valid_keys else None


# "Add the bikini back" / "add a bikini" (having just dropped the only
# bikini) / "put the sunglasses back on" -- the customer wants a SPECIFIC
# piece they (or the assistant, on their behalf) already REMOVED from this
# same look back in it, as distinct from _match_augment_target's job (a
# genuinely NEW accessory the look never had). Without this, a dropped CORE
# item (a bikini, a dress, a pair of trousers) has no path back at all --
# _match_augment_target only resolves accessory-slot vocabulary, so it
# leaves a core item's `slot` null and the caller falls through to
# _match_look_edit_target, which only knows about items currently SHOWN and
# so misreads "add a bikini" as a "replace" request for something it can't
# find. A dropped ACCESSORY has the same gap for a subtler reason:
# _match_augment_target WOULD resolve "add sunglasses" to slot="eyewear" and
# hand it to run_bundle_augment_turn, but that treats it as an unconstrained
# NEW pick -- convo["last_bundle"]["dropped_skus"] still excludes the exact
# pair that was dropped, so the customer could get back a different pair (or
# nothing, if that was the catalog's only eyewear item) instead of what they
# actually asked to restore.
#
# Checked in bundle.turn.run_bundle_turn BEFORE _match_augment_target (see
# that module's docstring for the ordering rationale): naming something that
# was JUST dropped from THIS look is a much more specific, higher-confidence
# signal than a generic accessory-category guess, so it gets first refusal
# the same way augment already gets first refusal over edit.
_RESTORE_MATCH_SYSTEM_TEMPLATE = (
    "The customer previously had these pieces in their outfit/look, but they "
    "were REMOVED (dropped) from it earlier in this conversation:\n"
    "{items}\n\n"
    "Decide whether the customer's LAST message asks to bring one of these "
    "SPECIFIC previously-removed pieces back into the look -- e.g. 'add the "
    "bikini back', 'actually put the sunglasses back on', 'can I get the hat "
    "again', or simply naming the same item/category again right after "
    "dropping it ('add a bikini' when a bikini was just removed).\n"
    "This is DIFFERENT from asking to add a genuinely NEW piece that was "
    "never part of the look and isn't in the list above (a separate "
    "mechanism, not this one), and DIFFERENT from a message that explicitly "
    "asks to put the item straight into the shopping CART rather than back "
    "into the outfit/look ('add the bikini to my cart', 'buy the bikini', "
    "'put the bikini in my cart') -- an explicit cart instruction is a cart "
    "operation, not restoring the look, even when it names one of the pieces "
    "listed above. Set is_restore_request=false for both of those cases.\n"
    "If is_restore_request is true, set restore_id to the id of the matching "
    "piece FROM THE LIST ABOVE. If the piece they're naming doesn't match "
    "anything in the list, set is_restore_request=false instead of guessing.\n"
    "For example, given a list containing a dropped bikini:\n"
    "- 'add a bikini' -> "
    '{{"is_restore_request": true, "restore_id": "<the bikini\'s id>"}}\n'
    "- 'add sunglasses' (sunglasses not in the list) -> "
    '{{"is_restore_request": false, "restore_id": null}}\n'
    "- 'add the bikini to my cart' (explicit cart instruction) -> "
    '{{"is_restore_request": false, "restore_id": null}}\n'
    'Reply with ONLY a JSON object: {{"is_restore_request": true|false, '
    '"restore_id": "<id from the list above>" or null}}. No prose, no '
    "markdown fences."
)


def _build_restore_match_messages(message: str, dropped_items: list[dict], history: list[dict]) -> list[dict]:
    lines = [
        f'{it["id"]}: {it.get("title") or "(untitled)"}' + (f' [{it["category"]}]' if it.get("category") else "")
        for it in dropped_items
        if it.get("id")
    ]
    system = _RESTORE_MATCH_SYSTEM_TEMPLATE.format(items="\n".join(lines))
    messages = [{"role": "system", "content": system}]
    messages += [{"role": m["role"], "content": m["content"]} for m in (history or [])[-6:]]
    messages.append({"role": "user", "content": message})
    return messages


async def _match_restore_target(
    message: str, dropped_items: list[dict], history: Optional[list[dict]] = None
) -> Optional[str]:
    """The id of the previously-dropped piece (from `dropped_items`, see
    convo["last_bundle"]["dropped_items"]) the customer asked to bring back
    into the look, or None -- both when the message isn't a restore request
    at all, and when it is one but names something not in `dropped_items`.
    Callers can't tell those two None cases apart, same as the other
    matchers in this module -- a miss here just falls through to
    _match_augment_target's ordinary "new accessory" handling. Fails closed
    to None on any error or malformed reply."""
    if not dropped_items:
        return None
    valid_ids = {it["id"] for it in dropped_items if it.get("id")}
    if not valid_ids:
        return None
    try:
        raw = await chat_completion(
            _build_restore_match_messages(message, dropped_items, history or []), temperature=0.0
        )
    except Exception:
        log.exception("bundle: restore-match LLM call failed")
        return None
    parsed = _extract_json(raw)
    if not isinstance(parsed, dict) or not parsed.get("is_restore_request"):
        return None
    restore_id = parsed.get("restore_id")
    return restore_id if restore_id in valid_ids else None
