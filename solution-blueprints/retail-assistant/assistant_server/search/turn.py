# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Search turn engine for assistant-server: an optional one-round
preference clarification (color, Iteration 1) before running product-search,
mirroring bundle.turn's pending/clarify shape (see PENDING_KIND below).

Gated entirely by as_config.PREFERENCE_CLARIFY_ENABLED -- callers
(graph.graph.search_node, chat.sse.sse_chat) only reach this module when the
flag is on; with it off they keep calling as_product_client.search()
directly, byte-for-byte unchanged.

Flow per turn:
  1. convo["pending"].kind == PENDING_KIND from the last turn? -> this
     message is the customer's ANSWER to our clarifying question ("black
     probably"), not a product query -- extract a color_family from it and
     proceed to search, but search on the ORIGINAL request that triggered
     the question (pending["topic_query"], e.g. "find shorts"), not on the
     answer text itself. Never re-ask, even on a refusal ("just show me
     anything") or a vague answer that extracts to nothing.
  2. Otherwise, every turn tries to extract a color stated in THIS message
     (see search.preferences.parse_search_preference) -- e.g. "show me red
     shorts" needs no round trip, and a later "actually, blue shorts"
     overrides whatever color was captured earlier. When no color is stated
     and none is known yet, ask -- but only when the LLM judges it natural
     for this request, and only once per session (see
     convo["preference_asked"] below). The message is saved as
     pending["topic_query"] so the answer, when it comes, still searches
     for the right thing.
  3. Run the actual search, with an attribute_filters built from whatever
     color preference is known (see search.preferences; the customer's own
     literal word, e.g. "black", is kept alongside it as
     preferences["color_word"] for MESSAGING only, never for filtering),
     PLUS a `category` lock and an optional `price_max` ceiling resolved
     fresh every turn from the current message (see search.refinement) --
     these AND onto every search source, not just the color filter. If the
     color filter was applied and came back with too few hits, retry once
     without it (keeping category/price_max) and note the fallback so the
     responder tells the customer plainly instead of presenting a near-miss
     as an exact match. If a price_max search comes back empty, that means
     nothing beats the price already shown in that category -- say so
     plainly instead of "found nothing" (see cheapest_already_note).

"Ask at most once per session" (not per topic): convo["preference_asked"]
gates only the clarifying QUESTION, never color extraction -- extraction
(step 2 above) runs on every turn regardless of this flag, so a color
stated for the first time on turn 3, or restated to override an earlier
one, is always picked up. The flag itself is set the moment we've asked AND
gotten an answer (captured or not), or a color was captured unprompted --
NOT merely when convo["preferences"] is non-empty, since an explicit
decline ("just show me anything") or an answer that fails to extract a
color would otherwise leave `preferences` empty and re-trigger the ask on
the very next, unrelated search topic. When the LLM decides asking isn't
natural for THIS particular turn (e.g. a request for one specific SKU)
neither flag is set, leaving the door open to ask on a more suitable later
turn instead. Simpler than tracking which topics were already asked, and
arguably a better fit for "a personal shopper who remembers your taste"
than re-asking on every new item category. The clarifying question itself
is a FIXED string (not LLM-authored), matching
bundle.replies.clarify_text's convention of keeping customer-facing
dead-end text deterministic even when an LLM call decides whether/what to
fill in.
"""

import logging
from collections import Counter
from dataclasses import dataclass, field
from typing import Optional

import as_product_client as product_client
from as_config import SEARCH_TOP_K

from .preferences import parse_search_preference
from .refinement import parse_search_refinement

log = logging.getLogger("assistant-server")

# Marks convo["pending"] while a preference clarifying question is
# outstanding -- mirrors bundle.turn.PENDING_KIND. graph.router.route_with_pending
# forces the NEXT turn back to "product_search" when this is set, since a
# one-word answer like "red" is lexically indistinguishable from an ordinary
# chat message to the router.
PENDING_KIND = "search_clarify"

# Below this many hits, a structured attribute filter's own (non-empty)
# result set is treated as "narrow" -- still shown as-is (see
# run_search_turn), but flagged so the responder invites the customer to
# see other colors too instead of silently presenting a thin list as the
# full range on offer.
_MIN_FILTERED_RESULTS = 3

_CLARIFY_QUESTION = "Any particular color you're looking for, or should I just show you the best matches?"


@dataclass
class SearchTurn:
    """`response` non-empty means a clarifying question was asked -- the
    caller must NOT run the responder LLM this turn (mirrors
    bundle.replies.BundleTurn). `response` empty means the search actually
    ran: `products` carries the result (possibly an empty list, meaning
    "searched, found nothing"), exactly like a plain
    as_product_client.search() call.

    `query` is the ACTUAL text searched on -- callers should pass it to the
    responder as the effective "current ask" instead of the raw incoming
    message: on a turn that resolves a pending clarify, the raw message is
    the customer's preference ANSWER ("black probably"), not the product
    request, and grounding the responder on that instead of "find shorts"
    makes it lose track of what category was actually asked for.

    `fallback_note` and `preference_applied_note` are mutually exclusive:
    the former means the filter matched NOTHING and got dropped for a
    fallback search (the responder must say so plainly); the latter means
    the filter produced at least one result and the responder should just be
    careful not to overclaim exact-color precision from a coarse family
    match (see search.preferences/ps_attribute_families -- "neutral" alone
    covers black/white/beige/khaki/navy/... -- it is not "black")."""

    response: str = ""
    products: Optional[list[dict]] = None
    convo: dict = field(default_factory=dict)
    fallback_note: Optional[str] = None
    preference_applied_note: Optional[str] = None
    # Only meaningful when preference_applied_note is set: whether at least
    # one returned product's listed color attribute is literally (or very
    # closely) the customer's own word -- computed here, deterministically,
    # rather than left for the responder LLM to judge on its own, since the
    # whole point of this note is to stop it from overclaiming.
    preference_exact_match: bool = False
    # Only meaningful when preference_applied_note is set: fewer than
    # _MIN_FILTERED_RESULTS items matched the filter -- the responder should
    # present them (never discard a real match just because there are few)
    # but invite the customer to see other colors too if they want more
    # options, instead of implying this thin list is the full range.
    preference_narrow: bool = False
    query: str = ""
    # Set when the customer asked for a cheaper alternative (see
    # search.refinement) and nothing in the resolved category beats the
    # cheapest price already shown this session -- holds that category's
    # label so the responder states plainly that it's already the cheapest
    # available, instead of presenting `products` (the confirmed-cheapest
    # item(s), reused here rather than re-searched) as a fresh find.
    cheapest_already_note: Optional[str] = None


def _attribute_filters(preferences: dict) -> Optional[dict[str, str]]:
    color_family = (preferences or {}).get("color_family")
    return {"color_family": color_family} if color_family else None


def _describe_preferences(preferences: dict) -> str:
    color_family = (preferences or {}).get("color_family")
    if not color_family:
        return ""
    color_word = (preferences or {}).get("color_word")
    if color_word and color_word.lower() != color_family.lower():
        return f"{color_word} (color family: {color_family})"
    return f"color: {color_family}"


def _primary_category(products: list[dict]) -> Optional[str]:
    """The most common `category` among `products` -- a proxy for "the kind
    of item the customer actually asked for" (e.g. "Shorts"), used as a
    fallback for turns where search.refinement couldn't resolve a category
    (an ambiguous or multi-category request), and to label the category in
    a "this is already the cheapest we have" note."""
    categories = Counter(p.get("category") for p in products if p.get("category"))
    return categories.most_common(1)[0][0] if categories else None


def _has_exact_color_match(products: list[dict], color_word: Optional[str]) -> bool:
    """Whether the catalog actually has `color_word` (e.g. "black") WITHIN
    the category the customer was actually asking about -- not just
    anywhere in `products`. Checking the raw, unscoped list would give a
    false positive whenever a same-color item from an UNRELATED category
    (a black skirt, when the ask was shorts) got pulled into the results
    purely by the color-family filter -- see _primary_category. Scoped to
    the majority category among `products` as a proxy for that intent."""
    needle = (color_word or "").strip().lower()
    if not needle:
        return False
    primary_category = _primary_category(products)
    relevant = [p for p in products if p.get("category") == primary_category] if primary_category else products
    for p in relevant:
        color = ((p.get("attributes") or {}).get("color") or "").lower()
        if needle in color or color in needle:
            return True
    return False


async def _color_families() -> list[str]:
    try:
        options = await product_client.get_preference_options()
    except Exception:
        log.exception("search: could not load preference options; skipping clarification for this turn")
        return []
    return options.get("color_families", [])


async def _categories() -> list[str]:
    try:
        options = await product_client.get_preference_options()
    except Exception:
        log.exception("search: could not load preference options; skipping category lock for this turn")
        return []
    return options.get("categories", [])


def _reference_price(last_shown: list[dict], category: Optional[str]) -> Optional[float]:
    """The cheapest price among `last_shown` (scoped to `category` when one
    was resolved, otherwise all of it) -- the price a "find something
    cheaper" request needs to beat. None means nothing priced has been
    shown yet in that category this session, so there's nothing to compare
    against."""
    pool = [p for p in last_shown if not category or p.get("category") == category]
    prices = [p["price"] for p in pool if isinstance(p.get("price"), (int, float))]
    return min(prices) if prices else None


async def run_search_turn(
    session_id: str,
    message: str,
    history: list[dict],
    convo: dict,
    top_k: int = SEARCH_TOP_K,
    trace=None,
    timings=None,
) -> SearchTurn:
    preferences = dict(convo.get("preferences") or {})
    pending = convo.get("pending")
    # The actual catalog query to run. Defaults to this turn's message, but
    # when this turn is the customer's ANSWER to our clarifying question
    # ("black probably"), that text is a preference statement, not a product
    # query -- the real query is whatever they originally asked for ("find
    # shorts"), preserved below in pending["topic_query"] when we asked.
    search_query = message

    if isinstance(pending, dict) and pending.get("kind") == PENDING_KIND:
        search_query = pending.get("topic_query") or message
        color_families = await _color_families()
        parsed = await parse_search_preference(message, history, color_families) if color_families else {}
        if parsed.get("color_family"):
            preferences["color_family"] = parsed["color_family"]
            preferences["color_word"] = parsed.get("color_word")
            if trace:
                trace.action(
                    f"search: preference captured -> color_word={parsed.get('color_word')!r} "
                    f"color_family={parsed['color_family']}"
                )
        elif trace:
            trace.action("search: preference clarify answered with no recognizable color -- proceeding without one")
        convo["preferences"] = preferences
        # We asked; whatever the answer was (including a non-answer like
        # "just show me anything"), that's our one attempt for the session --
        # see the `elif` below, gated on this flag rather than on
        # `preferences` being non-empty, so a declined/unrecognized answer
        # doesn't leave the door open to ask again on the NEXT, unrelated
        # search topic.
        convo["preference_asked"] = True
        convo["pending"] = None
    else:
        color_families = await _color_families()
        parsed = await parse_search_preference(message, history, color_families) if color_families else {}
        if parsed.get("color_family"):
            preferences["color_family"] = parsed["color_family"]
            preferences["color_word"] = parsed.get("color_word")
            convo["preferences"] = preferences
            # A stated color is always our answer, whether it's the first
            # one this session or an explicit override of an earlier one --
            # either way there's nothing left to ask about.
            convo["preference_asked"] = True
            if trace:
                trace.action(
                    f"search: preference stated -> color_word={parsed.get('color_word')!r} "
                    f"color_family={parsed['color_family']}"
                )
        elif parsed.get("ask") and not convo.get("preference_asked"):
            convo["pending"] = {"kind": PENDING_KIND, "topic_query": message}
            if trace:
                trace.action("search: asking preference clarifying question")
            return SearchTurn(response=_CLARIFY_QUESTION, convo=convo)

    attribute_filters = _attribute_filters(preferences)

    # Locks the search to the catalog category the customer is actually
    # asking about (e.g. "Shirts & Blouses"), and recognizes an explicit
    # "cheaper/less expensive" ask -- both ANDed onto every search source,
    # not just Chroma (see as_product_client.search()/ps_db.py), so a
    # structured color filter can no longer backfill top_k with an
    # unrelated category's items (e.g. a denim jacket when asking for
    # shirts) the way an unscoped attribute_filters search used to.
    categories = await _categories()
    refinement = await parse_search_refinement(search_query, history, categories) if categories else {}
    category = refinement.get("category")
    price_direction = refinement.get("price_direction")
    if trace and category:
        trace.action(f"search: item-type locked to category={category!r}")

    price_max = None
    cheapest_already_note = None
    if price_direction == "cheaper":
        reference_price = _reference_price(convo.get("last_shown") or [], category)
        if reference_price is not None:
            price_max = reference_price
            if trace:
                trace.action(f"search: 'cheaper' ask -> price_max={price_max} (category={category!r})")
        elif trace:
            trace.action("search: 'cheaper' ask but nothing priced already shown in that category -- searching plain")

    products = await product_client.search(
        search_query, top_k=top_k, attribute_filters=attribute_filters, category=category, price_max=price_max
    )

    if price_max is not None and not products:
        # Nothing beats the reference price -- say so plainly instead of a
        # bare "found nothing", and ground the reply on the item(s) that
        # already hold that price rather than re-searching for them.
        cheapest_already_note = category or _primary_category(convo.get("last_shown") or [])
        products = [p for p in (convo.get("last_shown") or []) if p.get("price") == price_max]
        if trace:
            trace.action(f"search: nothing cheaper than {price_max} in category={category!r} -- already the cheapest")

    fallback_note = None
    preference_applied_note = None
    preference_exact_match = False
    preference_narrow = False
    if attribute_filters and cheapest_already_note is None:
        if not products:
            if trace:
                trace.action(
                    f"search: no hits with attribute_filters={attribute_filters} -- retrying without the color filter"
                )
            fallback_products = await product_client.search(
                search_query, top_k=top_k, category=category, price_max=price_max
            )
            if fallback_products:
                products = fallback_products
                fallback_note = _describe_preferences(preferences)
        if fallback_note is None:
            # The filter's own results (however many -- even just one) are
            # what's being shown -- flag the family-level caveat so the
            # responder doesn't promote "neutral" into a specific claimed
            # color, tell it up front whether the catalog actually has the
            # exact color, and flag a thin result set so it invites the
            # customer to see other colors too instead of implying this is
            # the full range.
            preference_applied_note = _describe_preferences(preferences)
            preference_exact_match = _has_exact_color_match(products, preferences.get("color_word"))
            preference_narrow = len(products) < _MIN_FILTERED_RESULTS
            if trace:
                trace.action(f"search: exact color match among results = {preference_exact_match}")

    return SearchTurn(
        products=products,
        convo=convo,
        fallback_note=fallback_note,
        preference_applied_note=preference_applied_note,
        preference_exact_match=preference_exact_match,
        preference_narrow=preference_narrow,
        query=search_query,
        cheapest_already_note=cheapest_already_note,
    )
