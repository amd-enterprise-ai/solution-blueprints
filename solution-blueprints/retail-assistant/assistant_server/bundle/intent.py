# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Turns a bundle-route message (+ recent history) into structured parameters:

    {"budget": float|None, "profile_key": str|None,
     "more_variants": bool, "cart_basis": "cart"|"fresh"|None,
     "budget_scope": "additional"|"total"|None}

budget uses a deterministic fast-path: an explicit dollar amount is an
unambiguous format and is parsed directly. profile_key does not: matching an
occasion description to one of the configured profiles ('official' ->
city_office) is a semantic judgment, not a keyword/substring match, so it
always goes through one LLM call (thinking off, temperature 0) that also
sees recent history -- so a bare one-word reply like "office" to a
clarifying question resolves correctly. This call only parses; it never
computes a bundle and never sees prices/scores.

cart_basis ("cart" | "fresh" | None) is the customer's explicit choice for a
look with nothing specific named. A separate LLM call in bundle.matching
(_match_anchor_items) resolves a specific named item ("with this linen
shirt") against what's shown/focused/in the cart; naming one item is a
narrower answer to the same underlying question and bypasses cart_basis
entirely (see bundle.turn.run_bundle_turn).

budget_scope ("additional" | "total" | None) disambiguates what a stated
budget covers whenever the look is built around something already owned
(the whole cart, or a specific anchored item): whether it's the ceiling for
the NEW pieces alone, on top of what's already there, or the ceiling for the
WHOLE finished look, that owned cost included. Only set from explicit
wording ("on top of my cart" -> additional, "$300 total including my cart"
-> total) or from a short reply resolving our own question about it; null
when the message says nothing either way, in which case
bundle.turn.run_bundle_turn asks (see its own docstring).

Also provides five cheap, deterministic router-level signals used by
graph.router.route_with_pending to force route="bundle" without waiting on
the LLM classifier for common, explicit phrasing:
  * fast_parse_augment       -- "add another thing to the look"
  * fast_parse_replace_hint  -- "change/swap/replace <a piece of the look>"
  * fast_parse_drop_hint     -- "remove/drop <a piece> from this outfit/look"
  * fast_parse_restore_hint  -- "add <a piece PREVIOUSLY DROPPED from the
                                 look> back"
  * fast_parse_new_look      -- "an outfit/look/complete look" for a NEW,
                                 independent request once a look already
                                 exists this session
None of them decide WHICH piece or cover every phrasing -- that full,
word-independent understanding is bundle.matching._match_look_edit_target's
(replace/drop) or _match_restore_target's (restore) job, both LLM calls that
read the look's actual contents. A miss here falls through to that LLM
classification -- and, at the router level, to graph.router.ROUTER_PROMPT's
own system-note-driven reasoning (see _last_bundle_note), which is what
actually makes this generalise to phrasing these fast-paths don't cover.

fast_parse_drop_hint is narrower than fast_parse_replace_hint: "change"/
"swap"/"replace" rarely mean a literal cart mutation, but "remove"/"drop" are
cart_action's own canonical vocabulary (see ROUTER_PROMPT's cart_action
example: "remove the hat"). Firing on the bare verb alone would hijack a
genuine cart removal whenever a look also happens to be open, so this only
fires when the message also names the outfit/look itself -- a combination
that has no ordinary cart_action reading.
"""

import json
import logging
import re
from typing import Optional

import as_product_client as product_client
from as_llm import chat_completion

log = logging.getLogger("assistant-server")

_MONEY_RE = re.compile(r"\$\s*(\d{2,6}(?:\.\d{1,2})?)|(\d{2,6}(?:\.\d{1,2})?)\s*(?:usd|dollars|bucks)\b", re.IGNORECASE)

_MORE_VARIANTS_PHRASES = (
    "more option",
    "another option",
    "different option",
    "other option",
    "anything else",
    "something else",
    "show me more",
    "any other",
    "alternative",
    "another one",
    "different one",
)

# "Add another thing/item/piece to the look" -- grows the current bundle by
# one, distinct from more_variants ("show me a completely different set").
# Token-based rather than regex, since this is a plain boolean classifier
# over a handful of words. Checked with priority over more_variants wherever
# both are consulted (see bundle.turn.run_bundle_turn / cart.ops._do_add's
# backstop), since "add ANOTHER ONE thing" would otherwise match
# _MORE_VARIANTS_PHRASES's "another one" substring.
_AUGMENT_ADD_VERBS = {"add", "throw", "include", "get", "put", "want"}
_AUGMENT_SIZE_WORDS = {"another", "extra", "additional"}
_AUGMENT_NOUNS = {"thing", "item", "piece", "one", "more", "accessory", "layer"}


def fast_parse_augment(message: str) -> bool:
    """True for messages like "add another thing to the look" / "add one
    more item" / "throw in an extra piece". Only fires when no specific
    product is named -- the noun is a generic placeholder like "thing"/
    "item"/"piece"/"one" -- which is exactly the case where there's nothing
    for the normal add-resolution path to resolve against anyway."""
    words = re.findall(r"[a-z']+", message.lower())
    has_add_verb = any(w in _AUGMENT_ADD_VERBS for w in words)
    has_noun = any(w in _AUGMENT_NOUNS for w in words)
    has_size_word = any(w in _AUGMENT_SIZE_WORDS for w in words)
    has_one_more = any(a == "one" and b == "more" for a, b in zip(words, words[1:]))
    return has_add_verb and has_noun and (has_size_word or has_one_more)


# "increase the budget to 300" / "ok raise it to 400" -- a bare budget change
# naming no piece to add. bundle.turn.run_bundle_turn skips the (history-aware)
# _match_augment_target LLM call for these: with an earlier "add sunglasses"
# still in the recent history that call re-resolves the budget change as a
# repeat of the accessory request, which made the budget-only continuation
# branch unreachable. Needs a number, a budget word, and NO add-ish verb, so
# anything that might also name an item to add still reaches augment-match.
_BUDGET_WORDS = {"budget", "increase", "raise", "bump", "lift", "higher"}
_ADD_INTENT_WORDS = _AUGMENT_ADD_VERBS | {"like", "need", "also", "plus"}


def fast_parse_budget_only(message: str) -> bool:
    if not _message_states_a_number(message):
        return False
    words = re.findall(r"[a-z']+", message.lower())
    return any(w in _BUDGET_WORDS for w in words) and not any(w in _ADD_INTENT_WORDS for w in words)


# Router-level shortcut for common explicit-verb swap phrasing ("change/
# swap/replace/switch <a piece of the look>"), used by
# graph.router.route_with_pending to force route="bundle" without waiting on
# the LLM classifier. Does not try to decide WHICH piece, or handle every
# possible phrasing ("I don't love the shoes, try another pair" has no verb
# from this list) -- that full understanding is
# bundle.matching._match_look_edit_target's job (an LLM call that reads the
# actual look contents); ROUTER_PROMPT's own bundle description lets the
# classifier catch phrasings this misses. A miss here falls through to that
# classification.
_REPLACE_HINT_VERBS = {"change", "swap", "replace", "switch"}


def fast_parse_replace_hint(message: str) -> bool:
    """Deterministic signal that the message is likely asking to swap one
    piece of the current look. Does not resolve which piece or cover every
    phrasing -- see the module note above."""
    words = re.findall(r"[a-z']+", message.lower())
    return any(w in _REPLACE_HINT_VERBS for w in words)


# Router-level shortcut for dropping one piece of the current look entirely
# (no replacement), mirroring fast_parse_replace_hint. Requires an explicit
# outfit/look noun in addition to the verb: cart_action's own canonical
# phrasing is "remove the hat", never "remove the hat from this outfit/
# look", so the combination of a drop verb and a look noun has no ordinary
# cart_action reading to collide with. Does not decide WHICH piece (that's
# bundle.matching._match_look_edit_target's job, same as replace) and misses
# phrasings that omit the outfit/look noun ("get rid of the sarong");
# ROUTER_PROMPT's own bundle description catches those via the LLM
# classifier instead.
_DROP_HINT_VERBS = {"remove", "drop", "delete", "ditch", "lose", "skip"}
_LOOK_NOUNS = {"outfit", "look", "ensemble", "set", "combo", "bundle"}


def fast_parse_drop_hint(message: str) -> bool:
    """Deterministic signal that the message is likely asking to drop one
    piece of the current look entirely, with nothing put in its place.
    Requires an explicit outfit/look reference; does not resolve which
    piece -- see the module note above."""
    lowered = message.lower()
    words = re.findall(r"[a-z']+", lowered)
    has_drop_verb = any(w in _DROP_HINT_VERBS for w in words) or "take out" in lowered or "get rid of" in lowered
    has_look_noun = any(w in _LOOK_NOUNS for w in words)
    return has_drop_verb and has_look_noun


def fast_parse_drop_verb(message: str) -> bool:
    """Deterministic signal that the message uses a drop verb ("remove the
    X", "get rid of the X"), with no outfit/look noun required --
    fast_parse_drop_hint's stricter router-level variant. Only meaningful
    where the caller has already established there IS a look to edit (see
    bundle.turn.run_bundle_turn's not-shown guard); on its own it would
    collide with cart_action's own "remove the hat"."""
    lowered = message.lower()
    words = re.findall(r"[a-z']+", lowered)
    return any(w in _DROP_HINT_VERBS for w in words) or "take out" in lowered or "get rid of" in lowered


def fast_parse_new_look(message: str) -> bool:
    """Deterministic signal that the message explicitly asks for a complete
    outfit/look -- ROUTER_PROMPT's own bundle case (1) criterion ('outfit',
    'look', 'put together', 'complete look'), which alone is supposed to be
    enough to classify as bundle regardless of anything else. Used by
    graph.router.route_with_pending to force route="bundle" without waiting
    on the LLM classifier once convo["last_bundle"] is already set: that's
    exactly where classify_route's own per-call variance is highest, since
    _last_bundle_note's SWAP/DROP/ADD framing for the CURRENT look competes
    for the model's attention with an otherwise unrelated "put together an
    outfit for spring" request for a NEW, separate one, and the model can
    lose track of case (1)'s own explicit-word criterion in the process.

    Does not distinguish a fresh build from an edit to the existing look --
    that split is bundle.turn.run_bundle_turn's own job downstream, and it
    falls through to a fresh build correctly whenever none of its
    edit-specific checks (augment/restore/replace/drop, all checked first)
    match. Excludes explicit cart wording via _CART_WORDS, same discriminator
    as fast_parse_restore_hint -- "add this outfit to my cart" is cart_action,
    not a new-look request, regardless of the word "outfit" appearing in it."""
    words = re.findall(r"[a-z']+", message.lower())
    if any(w in _CART_WORDS for w in words):
        return False
    return any(w in _LOOK_NOUNS for w in words)


# Router-level shortcut for "add back" a piece PREVIOUSLY DROPPED from the
# current look ("add a bikini" right after "remove the bikini"). Unlike
# fast_parse_augment/replace_hint/drop_hint above, this can't be a fixed verb
# list alone -- WHICH piece matters here, since an add-verb with no relation
# to anything actually dropped is an ordinary product_search/cart_action
# request, not this. So this checks two things: an add-ish verb (the same
# vocabulary fast_parse_augment uses) AND at least one non-trivial word
# shared with one of `dropped_items`'s titles (bundle.edit's dropped-item
# detail, id/title/category) -- a cheap bag-of-words overlap, not a full
# match, since "add a bikini" only shares the single word "bikini" with a
# title like "Ruffle Bandeau Bikini Set". This is ONLY a fast-path saving the
# router LLM call's round trip for the common case; graph.router's own
# ROUTER_PROMPT + _last_bundle_note also describe this case (7) in the
# system note handed to the classifier, so a miss here (different phrasing,
# no shared word) still routes correctly via that reasoning, not a keyword
# match. Without EITHER of these, the router has literally no signal at all
# that "bikini" relates to the current look once it's no longer one of
# last_bundle's CURRENT items -- see bundle.matching._match_restore_target's
# own docstring for the matching mechanism this only routes traffic to.
#
# _CART_WORDS is a hard exclusion, checked FIRST: "add the bikini to my
# cart" / "buy the bikini" is an explicit, unambiguous cart_action signal --
# unlike the other three fast-paths above, which use verb/noun vocabulary
# that essentially never collides with genuine cart_action phrasing (a
# generic "add another thing" or a swap/drop verb has no cart reading), this
# one matches on the NAME of a real product that was previously visible,
# which is exactly the kind of thing a genuine "add X to my cart" ALSO
# names. Deferring to the classifier (ROUTER_PROMPT's own case (7) carve-out
# mirrors this same exclusion) rather than hard-overriding keeps this
# fast-path from hijacking an explicit cart request -- see graph.router.
# route_with_pending's docstring for why this discriminator matters here
# specifically.
_CART_WORDS = {"cart", "buy", "purchase", "checkout", "order"}

_STOPWORDS = (
    _AUGMENT_ADD_VERBS
    | _AUGMENT_SIZE_WORDS
    | {
        "a",
        "an",
        "the",
        "my",
        "to",
        "it",
        "this",
        "that",
        "back",
        "again",
        "please",
        "one",
        "more",
        "some",
        "and",
    }
)


def fast_parse_restore_hint(message: str, dropped_items: list[dict]) -> bool:
    """Deterministic signal that the message is likely asking to bring one
    of `dropped_items` back into the current look. See the module note above
    for why this is a bag-of-words overlap rather than a full-title match or
    a fixed vocabulary, and why a miss here is not the end of the story --
    and why explicit cart wording (_CART_WORDS) always defers to the
    classifier/cart_action instead of firing this override."""
    if not dropped_items:
        return False
    words = re.findall(r"[a-z']+", message.lower())
    if any(w in _CART_WORDS for w in words):
        return False
    if not any(w in _AUGMENT_ADD_VERBS for w in words):
        return False
    content_words = {w for w in words if w not in _STOPWORDS and len(w) >= 3}
    if not content_words:
        return False
    for it in dropped_items:
        title_words = set(re.findall(r"[a-z']+", str(it.get("title") or "").lower()))
        if content_words & title_words:
            return True
    return False


# Cached in-process from GET /bundle/profiles; refreshed only on pod
# restart, matching the lifecycle of product-search's underlying rules file.
_profiles_cache: Optional[list[dict]] = None


async def _profiles() -> list[dict]:
    global _profiles_cache
    if _profiles_cache is None:
        _profiles_cache = await product_client.list_bundle_profiles()
    return _profiles_cache


def _fast_parse_budget(message: str) -> Optional[float]:
    m = _MONEY_RE.search(message)
    if not m:
        return None
    raw = m.group(1) or m.group(2)
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if value > 0 else None


# A bare 2+ digit number ANYWHERE in the CURRENT message -- looser than
# _MONEY_RE/_fast_parse_budget on purpose (no "$"/currency marker required,
# so "increase to 700" or "raise it to 700" counts, not just "$700"). Used by
# bundle.turn.run_bundle_turn / cart.turn.run_cart_turn's augment call sites
# to decide whether it's safe to trust parse_bundle_intent's own budget
# field (LLM-resolved, understands "increase to 700" perfectly) as a NEW
# budget for THIS turn -- that field is otherwise history-aware and can
# silently backfill a figure from several turns back even when this message
# states no number at all, which is right for an ordinary bundle build but
# wrong for "did THIS message actually change the budget". Gating on "this
# message contains some number" keeps the LLM's real language understanding
# for what counts as a budget while still refusing to reuse a stale one.
_BARE_NUMBER_RE = re.compile(r"\d{2,6}(?:\.\d{1,2})?")


def _message_states_a_number(message: str) -> bool:
    return bool(_BARE_NUMBER_RE.search(message or ""))


def _fast_parse_more_variants(message: str) -> bool:
    lowered = message.lower()
    return any(phrase in lowered for phrase in _MORE_VARIANTS_PHRASES)


def _build_parser_messages(message: str, history: list[dict], profiles: list[dict]) -> list[dict]:
    keys = ", ".join(p["key"] for p in profiles)
    labels = "; ".join(f'{p["key"]}={p["label"]}' for p in profiles)
    system = (
        "Extract budget-shopping parameters from the customer's LATEST message. "
        "Reply with ONLY a JSON object, nothing else, no markdown fences:\n"
        '{"budget": <number or null>, "profile_key": <one of [' + keys + "] or null>, "
        '"more_variants": <true or false>, "cart_basis": <"cart" or "fresh" or null>, '
        '"budget_scope": <"additional" or "total" or null>}\n'
        f"profile_key options: {labels}\n"
        "budget: the total amount in dollars the customer wants to spend, as a plain "
        "number (no currency symbol). profile_key: use your own judgement to match "
        "the occasion/vibe the customer described to the closest option above, even "
        "if they used a completely different word for it -- e.g. 'official', "
        "'business', 'formal', or 'work' all mean city_office; 'wedding', "
        "'celebration', or 'cocktail' mean garden_party; 'vacation' or 'poolside' "
        "mean beach_day. Don't require an exact word match -- reason about what "
        "occasion they actually mean. Use null only if it's genuinely ambiguous or "
        "not mentioned at all. more_variants: true ONLY if the customer is asking to "
        "see a DIFFERENT set of options than whatever was already shown (e.g. "
        "'anything else?', 'show me another one'), false otherwise. cart_basis: "
        '"cart" if the customer says they want the look built around, based on, or '
        "including something already in their cart or already added -- e.g. 'use "
        "what I've already added', 'build on top of my cart'; \"fresh\" if they say "
        "they want a look that's separate from their cart, want to start over, or "
        "explicitly want the cart left out -- e.g. 'ignore my cart', 'just a new "
        "look, don't worry about what's in my cart'; null if the message (and the "
        "history below) says nothing either way. Never infer cart_basis from budget "
        "or occasion words alone, or from a specific named item -- only from an "
        "actual statement ABOUT the cart itself. The conversation "
        "history below may contain a budget/profile the customer already gave, an "
        "occasion the ASSISTANT already asked about, or an occasion the assistant "
        "already recommended things for -- use it to resolve a short reply like a "
        "bare 'office' or '$150' that only makes sense as an answer to that; don't "
        "invent a budget/profile that was never stated by either side. "
        "budget_scope: only relevant when the look is built around something "
        "already owned (the cart, or a specific named item) -- whether the "
        "stated budget covers ONLY the new pieces being added on top of that "
        "('additional'), or the WHOLE finished look including it ('total'). "
        "Set this ONLY from explicit wording -- 'on top of my cart', 'plus "
        "what I already have', 'not counting the cart' mean 'additional'; "
        "'$300 total including my cart', 'the whole thing for $300' mean "
        "'total'. If this message is a short reply directly answering our "
        "own question about this (e.g. 'just the new stuff' -> additional, "
        "'the whole look' -> total), resolve it from that. Use null when the "
        "message says nothing either way -- do not guess from the budget "
        "number or cart_basis alone."
    )
    messages = [{"role": "system", "content": system}]
    messages += [{"role": m["role"], "content": m["content"]} for m in history[-6:]]
    messages.append({"role": "user", "content": message})
    return messages


def _extract_json(raw: str) -> Optional[dict]:
    start, end = raw.find("{"), raw.rfind("}")
    if start == -1 or end == -1 or end < start:
        return None
    try:
        parsed = json.loads(raw[start : end + 1])
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


async def parse_bundle_intent(message: str, history: list[dict]) -> dict:
    """Returns {"budget": float|None, "profile_key": str|None,
    "more_variants": bool, "cart_basis": "cart"|"fresh"|None,
    "budget_scope": "additional"|"total"|None}.

    budget uses a deterministic regex fast-path (an explicit dollar amount
    is an unambiguous format). profile_key does not: matching an occasion
    description to one of the configured profiles ('official' ->
    city_office, 'a friend's wedding' -> garden_party) is a semantic task,
    not a substring/keyword match, so it always goes to the LLM, which also
    gets the recent conversation history to resolve a bare reply like
    'office' against whatever budget-shopping request it's continuing.

    cart_basis is the customer's explicit "cart" vs "fresh" choice for a
    look with nothing specific named (see bundle.turn.run_bundle_turn's
    needs_cart_basis clarify) -- also LLM-judged, since "use what's already
    there" vs "ignore my cart" is phrased too many different ways for a
    keyword match. Naming a specific item ("with this shirt") is handled
    separately by bundle.matching._match_anchor_items and does not set
    cart_basis.

    budget_scope is the same kind of LLM judgement, for whether a stated
    budget covers the new pieces alone or the whole look including anything
    already owned -- see bundle.turn.run_bundle_turn's own docstring for how
    it's used."""
    profiles = await _profiles()
    budget = _fast_parse_budget(message)
    more_variants = _fast_parse_more_variants(message)

    degraded = {
        "budget": budget,
        "profile_key": None,
        "more_variants": more_variants,
        "cart_basis": None,
        "budget_scope": None,
    }
    try:
        raw = await chat_completion(_build_parser_messages(message, history, profiles), temperature=0.0)
    except Exception:
        log.exception("bundle: LLM parameter extraction failed; degrading to budget-only fast-path result")
        return degraded

    parsed = _extract_json(raw)
    if parsed is None:
        log.warning(
            "bundle: LLM extraction returned non-JSON (%r); degrading to budget-only fast-path result", raw[:120]
        )
        return degraded

    valid_keys = {p["key"] for p in profiles}
    llm_profile = parsed.get("profile_key")
    out_profile = llm_profile if llm_profile in valid_keys else None

    llm_budget = parsed.get("budget")
    out_budget = float(llm_budget) if isinstance(llm_budget, (int, float)) and llm_budget > 0 else budget

    out_more = bool(parsed.get("more_variants")) or more_variants

    llm_cart_basis = parsed.get("cart_basis")
    out_cart_basis = llm_cart_basis if llm_cart_basis in ("cart", "fresh") else None

    llm_budget_scope = parsed.get("budget_scope")
    out_budget_scope = llm_budget_scope if llm_budget_scope in ("additional", "total") else None

    log.info(
        "bundle: LLM-EXTRACTED budget=%s profile_key=%s more_variants=%s cart_basis=%s budget_scope=%s",
        out_budget,
        out_profile,
        out_more,
        out_cart_basis,
        out_budget_scope,
    )
    return {
        "budget": out_budget,
        "profile_key": out_profile,
        "more_variants": out_more,
        "cart_basis": out_cart_basis,
        "budget_scope": out_budget_scope,
    }
