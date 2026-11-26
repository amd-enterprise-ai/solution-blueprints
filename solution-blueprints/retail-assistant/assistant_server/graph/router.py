# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Classifies a turn into one of graph.state.KNOWN_ROUTES
(product_search / bundle / cart_action / chat).

classify_route makes ONE LLM call (thinking off, temperature 0) using a
short recent-history window -- just enough to see "did the assistant just
ask a clarifying question this reply might be answering", not the whole
conversation, since this runs on every turn regardless of route.

route_with_pending then applies a handful of deterministic overrides the
LLM router can't be trusted to get right on its own: bare ordinals ("the
third one"), a full item name after "open", the augment/replace-hint/
drop-hint phrasings for growing or editing an existing bundle look, and
forcing a stalled disambiguation/clarification back to the route that
raised it. None of these decide the FULL intent -- they only correct the
route, leaving the actual parsing/resolution to cart.intent / bundle.intent's
own mechanisms.

Both functions take an optional `trace` (graph.state's TurnTrace, see
as_trace.py) and record their own decisions into it when present -- this is
the SINGLE place that knows which override (if any) fired, so callers
(graph.graph.router_node, chat.sse.sse_chat) don't need to re-derive the
same conditions a second time just to log them. Content-wise this is safe
under TRACE_TRANSCRIPT: only route labels / pending.kind / booleans are
recorded, never candidate lists, product payloads, or free text beyond what
TurnTrace already carries (the user's own message, which it already logs
verbatim when tracing is on).
"""

import logging
from typing import Optional

from as_llm import chat_completion
from bundle.intent import (
    fast_parse_augment,
    fast_parse_drop_hint,
    fast_parse_new_look,
    fast_parse_replace_hint,
    fast_parse_restore_hint,
)
from cart.intent import fast_parse_bare_ordinal, fast_parse_open_by_name

from .state import KNOWN_ROUTES

log = logging.getLogger("assistant-server")

# router_node classifies and a conditional edge dispatches: product_search ->
# search_node -> responder, cart_action -> cart_node, bundle -> bundle_node,
# chat -> responder directly. An uploaded image short-circuits the classifier
# straight to product_search (an image is unambiguous search intent).
#
# The bundle route also covers a single-piece EDIT against an existing look
# -- a SWAP ("change the shoes for something else"), a DROP ("remove the
# sarong from this outfit", nothing put in its place), or an ADD of a new,
# specifically-named accessory ("add sunglasses to this"): classify_route
# appends a system note naming the customer's current look whenever
# convo["last_bundle"] is set (see _last_bundle_note below), and the bundle
# bullets below tell the model to treat any of the three against that look
# as bundle, judged by intent rather than specific verbs, so it generalises to
# any future item or wording. Which piece gets edited (or which accessory
# slot gets added), and which of the three this is, is resolved separately,
# by an LLM match against the look's actual contents
# (bundle.matching._match_look_edit_target for swap/drop,
# _match_augment_target for add) once the turn reaches
# bundle.turn.run_bundle_turn -- this prompt only needs to get the ROUTE
# right. fast_parse_replace_hint / fast_parse_drop_hint / fast_parse_augment
# (bundle/intent.py) are narrow, cheap backstops for the common explicit-verb
# phrasings; they are not the mechanism that makes this generalise, the
# prompt is.
#
# The drop case is the hardest to route correctly: "remove" is BOTH the
# drop verb for a look-piece AND cart_action's own canonical example verb
# ("remove the hat" meaning a cart line). The two bundle bullets below
# resolve this by INTENT (is this piece from the system-noted look,
# kept-rest-unchanged, vs. a line already sitting in the cart) rather than
# by which verb was used, so a drop generalises the same way a swap does.
#
# The chat route's store-policy examples exist to disambiguate from
# cart_action: a return/shipping/warranty question right after a
# product_search or cart hit can otherwise misroute to cart_action, since
# both mention an item that was just discussed.
ROUTER_PROMPT = (
    "Classify the customer's LAST message into exactly one route. Use the "
    "conversation history above it for context -- in particular, if the "
    "assistant's immediately preceding message asked a clarifying question "
    "(e.g. about a budget or an occasion for an outfit) and this message "
    "directly answers it, classify it under the SAME route as that ongoing "
    "request, even if the reply alone would look like something else (e.g. "
    "the assistant asked 'what's the occasion?' and the customer just replied "
    "'office' or 'a wedding' -- that's bundle, not product_search, because "
    "it's answering the outfit-budget question, not starting a new search).\n"
    "Reply with a single lowercase word, nothing else.\n"
    "Routes:\n"
    "- product_search: the customer wants to FIND or BROWSE products, or get "
    "recommendations (e.g. 'show me summer dresses', 'I need running shoes "
    "under 100', 'what jackets do you have', 'find shorts'). This INCLUDES "
    "styling/pairing questions about a specific product already shown or "
    "discussed -- 'what goes well with these jeans', 'what would I wear "
    "these with', 'what pairs with this' -- because answering them well "
    "means searching the catalog, not guessing from memory. It ALSO "
    "includes a SINGLE named item mentioned together with an occasion or "
    "context -- 'a linen shirt for a harbour lunch', 'shoes for a wedding', "
    "'a dress for date night', 'something for the office' -- these name ONE "
    "product to find, they are not a request to assemble a whole outfit, "
    "even though an occasion is mentioned. Mentioning an occasion alone is "
    "NOT a bundle signal (see bundle's requirements below).\n"
    "- bundle: the customer wants a COMPLETE OUTFIT or LOOK made of MULTIPLE "
    "pieces, put together within a BUDGET. This route requires at least one "
    "of: (1) an explicit whole-outfit word ('outfit', 'look', 'put together', "
    "'complete look'), (2) a stated budget/dollar amount for that outfit, (3) "
    "continuing an already-open bundle flow -- directly answering a budget/"
    "occasion question the assistant just asked (see above), or replying "
    "'any other options?' while still in this budget-shopping flow -- (4) "
    "-- when a system note above describes the customer's current "
    "assembled look -- wants to SWAP ONE specific piece of that look for a "
    "different one while keeping the rest (e.g. 'change the shoes for "
    "something else', 'I don't love the blouse, try another', 'these shorts "
    "aren't really my style, do you have a different pair', 'swap the "
    "belt'). This can be phrased any way, not just with 'change'/'swap'/"
    "'replace' -- judge it by the INTENT (one named piece of the current "
    "look, swapped for something else), not by specific wording. This is "
    "bundle, NOT cart_action ('change quantity' there means how MANY, not "
    "swapping for a different item) and NOT product_search (the customer "
    "already has one specific piece of an assembled look in mind to swap, "
    "they are not starting an open-ended browse) -- even though words like "
    "'different' or 'something else' can sound like a fresh search -- or (5) "
    "-- same system-note condition as (4) -- wants to DROP one specific "
    "piece of that look ENTIRELY, with nothing put in its place, while "
    "keeping the rest (e.g. 'remove the sarong from this outfit', 'drop the "
    "hat', 'I don't want the sunglasses in this look', 'take the belt out "
    "of the set', 'lose the scarf'). This is the SAME situation as (4) -- an "
    "edit to the current look -- just a removal instead of a substitution; "
    "judge it the same way, by INTENT against the system-noted look, not by "
    "the verb. This matters because 'remove' is ALSO cart_action's own "
    "canonical example verb below -- the discriminator is WHAT is being "
    "removed: a piece the system note just listed as part of the customer's "
    "current assembled look is bundle (they're editing the proposed look, "
    "which may not even be in the cart yet), while a line the customer "
    "already confirmed into their cart is cart_action. When genuinely "
    "unsure which the customer means, prefer bundle if the named item "
    "matches something in the system-noted look. Or (6) -- same system-note "
    "condition as (4)/(5) -- wants to ADD a brand-new accessory to that "
    "look, one that is NOT already one of its pieces (e.g. 'add sunglasses "
    "to this', 'throw in a necklace', 'can you add a bag') -- this grows the "
    "look by one piece, judged the same way as (4)/(5): by INTENT against "
    "the system-noted look, not by the verb. This is bundle, NOT cart_action "
    "-- 'add' alone is not enough to make it cart_action when a look is "
    "open and nothing specific is already sitting in the cart to add to. Or "
    "(7) -- when a system note above ALSO lists pieces the customer PREVIOUSLY "
    "REMOVED from that look -- wants one of THOSE specific pieces back in the "
    "look (e.g. 'add the bikini back', 'add a bikini' right after removing "
    "it, 'actually put the sunglasses back on'). This is the SAME situation "
    "as (6) -- growing the look by one piece -- except the piece is one the "
    "system note names as previously removed, not a genuinely new one; it is "
    "still bundle, NOT product_search, even though naming one item with no "
    "other outfit words ('add a bikini') would ordinarily read as a plain "
    "product search -- the system note is what makes the difference here, "
    "so always check it before classifying a bare 'add <item>' as "
    "product_search. BUT, same discriminator as (5) above: if the message "
    "itself explicitly asks for a CART mutation -- 'add the bikini to my "
    "cart', 'add the bikini into cart', 'buy the bikini' -- that IS "
    "cart_action, not (7), regardless of the piece being one the system note "
    "names as previously removed; a genuinely explicit cart signal in the "
    "wording always outranks the previously-removed-piece note.\n"
    "- cart_action: the customer wants to act on items already IN THE CART, "
    "or pick from items already shown -- add / buy / remove a CART LINE / "
    "change quantity / view the cart / cart total / clear / undo / finalize "
    "the purchase, or open a specific shown item (e.g. 'add the first "
    "one', \"I'll buy it\", 'remove the hat', 'add one more', 'show my cart', "
    "'how much is that altogether', 'undo that', 'open the second one', 'the "
    "cheapest one', 'checkout', 'place my order', \"I'm ready to check "
    'out"). Reply with the route word cart_action for these, never the '
    'customer\'s own word (e.g. NOT "checkout"). Do NOT use '
    "cart_action for 'remove <item>' when that item is one of the pieces a "
    "system note above lists as the customer's current assembled look and "
    "there is no other sign they mean an actual cart line -- that's bundle "
    "case (5) above, even without the words 'outfit' or 'look' attached.\n"
    "- chat: greetings, general conversation, or questions ABOUT a shown "
    "product's own attributes -- what it IS, not what goes with it (e.g. "
    "'what colour is it', 'what is it made of', 'does it run small'), or "
    "general store-policy questions about a product (returns, shipping, "
    "warranty) -- e.g. 'how many days do I have to return it', 'what's your "
    "return policy', 'does this ship internationally'. These are NOT "
    "cart_action even when a related item is already in the cart or was "
    "just discussed -- returning/shipping/warranty are store POLICY "
    "questions, not an instruction to add/remove/buy/view/clear the cart. "
    "Do NOT use chat for a 'what goes with X' / 'what would I pair this "
    "with' question -- that's product_search (see above), even though it's "
    "phrased as a question about something already shown.\n"
    "Route:"
)


def _message_names_look_piece(message: str, convo: Optional[dict]) -> bool:
    """True when `message` literally names one of convo["last_bundle"]'s
    current OR previously-dropped pieces (every word of that piece's title
    appears in the message) -- a cheap, purely lexical signal used only as
    classify_route's last-resort backstop when the LLM classifier's raw
    output doesn't parse into any known route at all. Defaulting an
    unparseable verdict straight to "chat" is fine for a genuinely ambiguous
    message, but not for one that names a look piece (current or dropped):
    chat has no access to bundle.turn.run_bundle_turn's actual state, only a
    text snapshot (graph.responder.build_convo_context), so its reply cannot
    reflect an actual change to the look. Dropped pieces are included here
    for the same reason _last_bundle_note below mentions them -- "add the
    bikini back" is bundle case (7), not chat, even on this rare fallback
    path."""
    last_bundle = convo.get("last_bundle") if isinstance(convo, dict) else None
    if not isinstance(last_bundle, dict):
        return False
    items = list(last_bundle.get("items") or []) + list(last_bundle.get("dropped_items") or [])
    if not items:
        return False
    lowered = (message or "").lower()
    for it in items:
        title = str(it.get("title") or "").lower()
        words = title.split()
        if words and all(w in lowered for w in words):
            return True
    return False


def _last_bundle_note(convo: Optional[dict]) -> Optional[str]:
    """A one-line (or two-line, when something's been dropped) system note
    naming the customer's current assembled look -- and anything they've
    already removed from it -- so classify_route can recognise a
    single-piece SWAP ('change the shoes for something else'), DROP ('remove
    the sarong from this outfit'), ADD of a new accessory ('add sunglasses
    to this'), or ADD BACK of a previously-dropped piece ('add the bikini
    back') regardless of how many turns have passed since the look was built
    or the piece was dropped -- convo["last_bundle"] is exact, current
    state, whereas widening the raw history window would be both more
    expensive per call and still just a guess at how far back the look (or
    the drop) might have scrolled. Returns None when there's no look to
    mention (nothing to add for a turn's messages in that case).

    The dropped-pieces half of this note exists because, without it, a bare
    'add <item>' naming something no longer in the look (bundle.edit.
    run_bundle_drop_turn moved it out of `items` and into `dropped_items`)
    has NO lexical signal connecting it to this look at all -- the
    classifier would otherwise see only a single named product with no
    outfit words attached, which ROUTER_PROMPT's own product_search bullet
    describes almost verbatim ('a linen shirt for a harbour lunch'), making
    a misroute to product_search a very easy mistake to make, not a rare
    one."""
    last_bundle = convo.get("last_bundle") if isinstance(convo, dict) else None
    if not isinstance(last_bundle, dict):
        return None
    items = last_bundle.get("items") or []
    pieces = ", ".join(str(it.get("title") or it.get("id")) for it in items if it.get("title") or it.get("id"))
    dropped = last_bundle.get("dropped_items") or []
    dropped_pieces = ", ".join(
        str(it.get("title") or it.get("id")) for it in dropped if it.get("title") or it.get("id")
    )
    if not pieces and not dropped_pieces:
        return None
    note = ""
    if pieces:
        note += (
            f"The customer currently has an assembled outfit/look with these pieces: {pieces}. "
            "See the bundle route's description above for how to classify a message that asks "
            "to swap ONE of these specific pieces for something else (case 4), to DROP one of "
            "them entirely with nothing replacing it (case 5) -- including a bare 'remove <piece>' "
            "naming one of the pieces listed here, which is bundle (case 5), not cart_action, even "
            "without the words 'outfit' or 'look' -- or to ADD a brand-new accessory to this look "
            "that is NOT one of the pieces listed here (case 6), which is bundle even when phrased "
            "as a bare 'add <item>' with no cart line for it to land on."
        )
    if dropped_pieces:
        note += (
            f"{' ' if note else ''}The customer PREVIOUSLY REMOVED these pieces from that same "
            f"look earlier in this conversation: {dropped_pieces}. A message asking to add one of "
            "THESE back (case 7) is bundle too, even when phrased as a bare 'add <item>' with "
            "nothing else outfit-related about it -- e.g. 'add a bikini' after removing it earlier "
            "reads like an ordinary product_search request in isolation, but is bundle here because "
            "the item is one of these previously-removed pieces. UNLESS the message itself explicitly "
            "asks for a cart mutation ('add the bikini to my cart', 'buy the bikini') -- that's "
            "cart_action, same discriminator as the case-5 note above."
        )
    return note


async def classify_route(
    user_message: str,
    history: Optional[list[dict]] = None,
    convo: Optional[dict] = None,
    trace=None,
) -> str:
    """Run the LLM classifier. `trace` (as_trace.TurnTrace, optional) records
    the diagnostic bits of this call -- whether a last_bundle note was
    appended, and the RAW route the model returned BEFORE route_with_pending
    has a chance to override it. This is the only place that raw value is
    observable; route_with_pending only ever sees the string, not whether it
    matched the classifier's own guess or a fast_parse override, so any
    debugging of "did the classifier get it wrong, or did an override
    hijack a correct answer" has to start here.
    """
    # A short window of recent turns, not the full history -- this call runs
    # on EVERY turn (chat/search/cart/bundle alike), so keep it cheap. It only
    # needs to be enough to see "did the assistant just ask a clarifying
    # question this reply might be answering", not the whole conversation.
    # NOTE: message content is never logged -- only its length -- so router
    # logs stay clear of customer PII / free-text for the CI log scanner.
    # (trace.action content is a separate, TRACE_TRANSCRIPT-gated channel --
    # see as_trace.py -- and only ever carries route labels/booleans here,
    # never message text.)
    messages = [{"role": "system", "content": ROUTER_PROMPT}]
    note = _last_bundle_note(convo)
    if note:
        messages.append({"role": "system", "content": note})
    if trace:
        trace.action(f"classify_route: last_bundle_note={'yes' if note else 'no'}")
    messages += [{"role": m["role"], "content": m["content"]} for m in (history or [])[-4:]]
    messages.append({"role": "user", "content": user_message})
    try:
        raw = (await chat_completion(messages, temperature=0.0)).strip().lower()
    except Exception:
        log.exception("router: classification call failed; defaulting to 'chat'")
        if trace:
            trace.action("classify_route: LLM call FAILED -> defaulting to chat")
        return "chat"

    if raw in KNOWN_ROUTES:
        log.info("router: route=%s (msg_len=%d)", raw, len(user_message))
        if trace:
            trace.action(f"classify_route: raw LLM verdict (pre-override) = {raw}")
        return raw

    # Model drifted outside the known set -- carries no reliable route
    # signal, so this falls back to a deterministic lexical check before
    # giving up to "chat" (see _message_names_look_piece's docstring for why
    # "chat" specifically is the wrong default here).
    if _message_names_look_piece(user_message, convo):
        log.warning(
            "router: unrecognized route %r; message names a current look piece -- defaulting to 'bundle'",
            raw[:40],
        )
        if trace:
            trace.action(
                f"classify_route: unrecognized raw verdict {raw[:40]!r} -> names a look piece -> defaulting to bundle"
            )
        return "bundle"

    # Log a bounded slice of the label (a route token, not user content) so
    # misclassification is visible.
    log.warning("router: unrecognized route %r; defaulting to 'chat'", raw[:40])
    if trace:
        trace.action(f"classify_route: unrecognized raw verdict {raw[:40]!r} -> defaulting to chat")
    return "chat"


def route_with_pending(route: str, convo: Optional[dict], user_message: str = "", trace=None) -> str:
    """Apply deterministic overrides the LLM router can't be trusted to get
    right on its own.

    "Add another thing" / "add one more item" override -- checked FIRST,
    unconditionally. This phrasing is genuinely ambiguous free text, and the
    classifier can read it as bundle, cart_action, or product_search
    depending on the run; a per-route backstop only guards a misfire INTO
    that specific route, leaving product_search unguarded. Overriding here
    instead covers all three at once: if there's a bundle look to grow and
    the phrasing matches, it's never anything BUT bundle, regardless of what
    the classifier guessed.

    When a disambiguation / confirmation is outstanding, the customer's reply
    ("the second one", "yes", "no") only makes sense as a resolution of it --
    but a bare ordinal / yes / no is exactly what the router struggles to place.
    So if something is pending and the router didn't clearly detect a NEW
    product search, force cart_action; cart.ops._handle_pending then decides
    whether the reply resolves the pending action or is a topic change. A clear
    product_search is honoured (it's a genuine topic change) and clears pending
    downstream.

    A bundle clarification (pending.kind == "bundle_clarify") needs the
    OPPOSITE bias: a one-word answer to "what's your budget?" / "what's the
    occasion?" (e.g. "office", "$150") is lexically indistinguishable from an
    ordinary product_search query -- that's exactly what the router keeps
    misclassifying it as. So here we force back to "bundle" unless the router
    detected an explicit cart_action (a real "add it" / "show my cart" is
    honoured as a genuine topic change; bundle.turn.run_bundle_turn itself
    decides whether the reply resolves the clarification or still can't be
    parsed, re-asking if needed).

    "Add <a piece PREVIOUSLY DROPPED from the look> back" override -- same
    priority tier as the augment override just above (checked right after
    it), and for the same reason: fast_parse_restore_hint needs an add-ish
    verb AND a shared word with one of convo["last_bundle"]["dropped_items"]'s
    titles, so it only fires for the common, unambiguous phrasing. This one
    matters more than the others for staying OUT of product_search
    specifically: a bare 'add a bikini' naming something no longer in the
    look has no other bundle signal at all once it drops out of
    convo["last_bundle"]["items"] -- ROUTER_PROMPT's own system note
    (_last_bundle_note) covers the phrasing this fast-path misses, but the
    LLM classifier reads conversation history too and has shown real
    turn-to-turn variance on this exact case, so this override exists to
    remove that variance for the common phrasing rather than leave it to
    chance every time. It deliberately does NOT fire on explicit cart wording
    ('add the bikini to my cart', 'buy the bikini') -- fast_parse_restore_
    hint's own _CART_WORDS exclusion hard-defers those to the classifier
    (whose ROUTER_PROMPT case (7) carve-out and this docstring's case (5)
    reasoning both already treat an explicit cart instruction as cart_action,
    never bundle, regardless of a previously-removed-piece match) rather than
    risk this cheap override hijacking a genuine cart_action request the way
    a pure keyword match unconditionally would.

    "Change/swap/replace the <item> for something else" override -- a cheap
    backstop for the common explicit-verb phrasing, mirroring the augment
    override above but narrower on purpose: fast_parse_replace_hint only
    recognises a handful of verbs, it does NOT decide which piece gets
    swapped (that needs to read the actual look contents, so it happens
    later via an LLM call in bundle.matching._match_look_edit_target) and
    it will miss plenty of real phrasings ("I don't love the shoes, try
    another pair" has none of these verbs). Those are the classifier's job
    now -- classify_route appends a system note naming the current look
    whenever convo["last_bundle"] is set, and ROUTER_PROMPT's bundle bullet
    tells it to treat a single-piece swap against that look as bundle
    regardless of wording. This override just saves the round trip for the
    obvious case; it is not what makes the mechanism generalise to new
    phrasing.

    "Remove/drop the <item> from this outfit/look" override -- same shape as
    the replace-hint override above, but for a DROP instead of a swap.
    Narrower still, on purpose: fast_parse_drop_hint only fires when the
    message BOTH uses a drop verb (remove/drop/delete/...) AND explicitly
    names the outfit/look, because the verb alone ("remove the sarong") is
    indistinguishable from a genuine cart_action removal by wording -- that
    ambiguity is real, not a gap in this regex, and is resolved by
    ROUTER_PROMPT's bundle case (5) reading the system-noted look's actual
    contents instead of guessing from the verb. This override just saves the
    round trip for the unambiguous explicit-outfit phrasing; a bare "remove
    the sarong" with last_bundle set still falls through to the classifier,
    which is told to check the system note for a name match.

    "The third one" (and nothing else) override -- checked FIRST,
    unconditionally, same priority as the augment override above. The
    classifier can read this phrasing as either cart_action's own documented
    "open the second one" example or a chat-style description ("the third
    one is [SKU] Title..."), and the two aren't equivalent: only
    cart_action's open sets convo["focus"], so a chat misfire here silently
    breaks a same-session "add it" follow-up. A bare ordinal only makes
    sense as a selection, never as an open-ended question, so it's forced
    here rather than left to per-call classifier variance -- but only when
    there's something in view to select (an empty last_shown means there's
    nothing to open, and the classifier's own guess is as good as anything
    here). fast_parse_bare_ordinal is bounded to len(last_shown) here too:
    without a bound, "450" lexically matches the same pattern as "4th" (a
    bare number with an optional ordinal suffix), which used to hijack a
    bare numeric answer to an unrelated question -- most commonly a bundle
    budget reply ("what's your budget?" -> "450") -- into this override
    before route_with_pending ever reaches the bundle_clarify pending check
    below, since this one runs first and unconditionally.

    "Find/put together a NEW outfit/look" override -- once convo["last_bundle"]

    "Find/put together a NEW outfit/look" override -- once convo["last_bundle"]
    is set, classify_route's own system note (_last_bundle_note) frames
    everything around SWAP/DROP/ADD against the CURRENT look, and that
    framing can pull the model's attention away from ROUTER_PROMPT's own
    bundle case (1): an explicit whole-outfit word ALONE is supposed to be
    enough, regardless of last_bundle, but empirically the classifier has
    misread a plain "find an outfit for spring" (no budget, no reference to
    the existing look) as product_search once a PRIOR, already-completed
    look exists in the same session. fast_parse_new_look (bundle.intent)
    fires on the same explicit-word criterion as case (1) and forces the
    route here rather than leaving it to the classifier every time,
    excluding explicit cart wording ("add this outfit to my cart") the same
    way fast_parse_restore_hint does. It does not distinguish a fresh build
    from an edit -- bundle.turn.run_bundle_turn's own edit-specific checks
    (augment/restore/replace/drop, all evaluated first) already fall through
    to a fresh build correctly whenever none of them match, so forcing
    "bundle" here is always safe, never a wrong dead end.

    "Open <full shown item name>" override -- same rationale and shape as
    the bare-ordinal override above, but for a full product name instead of
    an ordinal: a message like "open Cargo Bermuda Shorts" can be read as a
    fresh product_search query instead of a reference to the just-shown
    item, leaving convo["focus"] unset and breaking a same-session "I'll buy
    it" follow-up. Checked unconditionally, same priority tier as the
    bare-ordinal and augment overrides above.

    `trace` (as_trace.TurnTrace, optional) records exactly which branch (if
    any) fired, INCLUDING the "no override, classifier's route stands" case
    -- so the transcript always shows why a route ended up where it did,
    instead of only showing overrides that fired. This is the single place
    that knows the answer; callers should read it from here rather than
    re-deriving the same conditions a second time just to log them.
    """
    last_shown = (convo or {}).get("last_shown") or []
    if last_shown and fast_parse_bare_ordinal(user_message, max_index=len(last_shown)):
        log.info("router: bare-ordinal override -> cart_action (last_shown present, phrasing matched)")
        if trace:
            trace.action("route_with_pending: bare-ordinal override -> cart_action")
        return "cart_action"
    if fast_parse_open_by_name(user_message, (convo or {}).get("last_shown") or []):
        log.info("router: open-by-name override -> cart_action (matched a shown item's title)")
        if trace:
            trace.action("route_with_pending: open-by-name override -> cart_action")
        return "cart_action"
    if convo and convo.get("last_bundle") and fast_parse_augment(user_message):
        log.info("router: augment override -> bundle (last_bundle present, phrasing matched)")
        if trace:
            trace.action("route_with_pending: augment override -> bundle")
        return "bundle"
    if (
        convo
        and convo.get("last_bundle")
        and fast_parse_restore_hint(user_message, convo["last_bundle"].get("dropped_items") or [])
    ):
        log.info("router: restore-hint override -> bundle (last_bundle present, phrasing matched a dropped piece)")
        if trace:
            trace.action("route_with_pending: restore-hint override -> bundle")
        return "bundle"
    if convo and convo.get("last_bundle") and fast_parse_replace_hint(user_message):
        log.info("router: replace-hint override -> bundle (last_bundle present, phrasing matched)")
        if trace:
            trace.action("route_with_pending: replace-hint override -> bundle")
        return "bundle"
    if convo and convo.get("last_bundle") and fast_parse_drop_hint(user_message):
        log.info("router: drop-hint override -> bundle (last_bundle present, phrasing matched)")
        if trace:
            trace.action("route_with_pending: drop-hint override -> bundle")
        return "bundle"
    if convo and convo.get("last_bundle") and fast_parse_new_look(user_message):
        log.info("router: new-look override -> bundle (last_bundle present, explicit outfit/look wording matched)")
        if trace:
            trace.action("route_with_pending: new-look override -> bundle")
        return "bundle"
    pending = (convo or {}).get("pending") if convo else None
    if isinstance(pending, dict) and pending.get("kind") == "search_clarify":
        # A one-word answer to our color question ("black", "no preference")
        # is lexically indistinguishable from an ordinary chat message to the
        # classifier -- without this override it would fall through to the
        # generic pending branch below, which forces ANY non-product_search
        # classification to cart_action (same "router verb collision" bug
        # class already hit once for bundle_clarify -- see this module's
        # docstring). An explicit cart_action classification is still
        # honored as a genuine topic change.
        if route == "cart_action":
            if trace:
                trace.action(
                    "route_with_pending: search_clarify pending present but classifier said "
                    "cart_action -> honored as topic change"
                )
            return "cart_action"
        if trace:
            trace.action(f"route_with_pending: search_clarify override -> product_search (classifier said {route})")
        return "product_search"
    if isinstance(pending, dict) and pending.get("kind") == "bundle_clarify":
        result = "bundle" if route != "cart_action" else route
        if trace:
            if result != route:
                trace.action(f"route_with_pending: bundle_clarify override -> bundle (classifier said {route})")
            else:
                trace.action(
                    "route_with_pending: bundle_clarify pending present but classifier said "
                    "cart_action -> honored as topic change"
                )
        return result
    if convo and convo.get("pending") and route != "product_search":
        if trace:
            pending_kind = pending.get("kind") if isinstance(pending, dict) else None
            trace.action(
                f"route_with_pending: pending override -> cart_action "
                f"(pending.kind={pending_kind}, classifier said {route})"
            )
        return "cart_action"
    if trace:
        trace.action(f"route_with_pending: no override matched -> classifier route stands ({route})")
    return route
