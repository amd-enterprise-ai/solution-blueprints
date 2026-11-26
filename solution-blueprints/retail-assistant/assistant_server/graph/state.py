# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""The LangGraph state schema shared by every node in graph/graph.py's graph."""

from typing import Optional, TypedDict

from as_trace import Timings, TurnTrace

KNOWN_ROUTES = {"chat", "product_search", "cart_action", "bundle"}


class GraphState(TypedDict):
    session_id: str
    history: list[dict]  # prior turns from session-store: [{role, content}, ...]
    user_message: str
    # Optional uploaded image as a base64 data URI. When set, the turn is an
    # image (visual) search and router_node routes straight to search_node.
    image: Optional[str]
    # VLM's description of the uploaded image (from run_image_search), passed
    # to the responder so it can talk about the match; None on text turns.
    image_description: Optional[str]
    # Conversational state loaded at turn start (last_shown / focus / pending /
    # last_mutation). cart_node mutates and returns it; other nodes pass it
    # through unchanged. Persisted by main.py at the end of the turn.
    convo: Optional[dict]
    # Full cart snapshot set by cart_node (session-store CartOut). None on
    # non-cart turns.
    cart: Optional[dict]
    # Debug-only per-turn transcript accumulator; None unless TRACE_TRANSCRIPT.
    trace: Optional[TurnTrace]
    # Per-turn step timer (metrics only, always on); NO_TIMINGS if absent.
    timings: Optional[Timings]
    route: str
    # None  -> no search ran (chat route, or search failed) => plain reply
    # []    -> search ran, nothing matched => "couldn't find" reply
    # [...] -> catalog hits to ground the responder + render as cards
    products: Optional[list[dict]]
    response: str
    # Set by safety_input_node / safety_output_node when a guard replaced the
    # turn with a canned safe reply. Lets main.py skip card selection / state
    # updates on a blocked turn (the SSE path enforces the same via as_safety).
    safety_blocked: bool
    # Set by bundle_node when it hands products to responder_node, so the
    # responder can frame them as a curated budget outfit rather than generic
    # search results. Also set by cart_node for a successful "replace" or
    # "augment" (one piece of the last bundle swapped, or one more piece
    # added to it -- see cart.ops._do_replace / _do_add's backstop and
    # bundle.edit.run_bundle_replace_turn / run_bundle_augment_turn) --
    # same framing applies, it's still a bundle-solver-produced look, just
    # reached via cart_action instead of the bundle route. False/absent
    # otherwise.
    is_bundle: bool
    # Set by cart_node when cart.turn.run_cart_turn's op=="none" dead end
    # decided the message is a genuine informational question (e.g. "what is
    # it made of?") rather than negation/irrealis/sarcasm/bare ack -- see
    # cart.turn's op=="none" branch and cart.common.CartTurn.is_chat_fallback.
    # Same "continue to responder_node instead of ending the turn" shape as
    # is_bundle (see _cart_gate), but products is None here (no search/
    # bundle ran this turn) rather than a real product list, so
    # responder_node treats it exactly like a plain chat-route hit --
    # grounded on convo's focus/last_shown via build_convo_context. False on
    # every other route/outcome.
    is_chat_fallback: bool
    # The solver's authoritative total for the WHOLE look (see
    # bundle.replies.BundleTurn.total's docstring) -- set alongside
    # is_bundle by bundle_node. None when is_bundle is False, OR when it's
    # True via cart_node's replace/augment backstop (cart.common.CartTurn
    # has no such field -- a known, smaller gap than the bundle-route path;
    # the responder falls back to its own best-effort total there).
    bundle_total: Optional[float]
    # Items in the look that are already in the customer's cart -- see
    # bundle.replies.BundleTurn.owned_in_look's docstring. Set alongside
    # is_bundle/bundle_total by bundle_node; empty list when is_bundle is
    # False, OR when it's True via cart_node's replace/augment backstop --
    # same known, smaller gap as bundle_total above (cart.common.CartTurn
    # doesn't carry this either).
    owned_in_look: list[dict]
    # Set by search_node (only when PREFERENCE_CLARIFY_ENABLED) when a
    # structured attribute filter built from the customer's stated
    # preference (see search/turn.py) came back with too few hits and was
    # retried unfiltered -- a short human-readable description (e.g. "color:
    # warm") of the preference that couldn't be matched exactly, passed to
    # the responder so it says so plainly instead of presenting the
    # unfiltered fallback results as an exact match. None otherwise.
    preference_fallback_note: Optional[str]
    # Set alongside preference_fallback_note (mutually exclusive with it) by
    # search_node when a structured attribute filter DID produce these
    # results -- a short description (e.g. "color: warm") of the coarse
    # family match applied, so the responder doesn't overclaim exact-color
    # precision from it (see search/turn.py.SearchTurn's docstring).
    preference_applied_note: Optional[str]
    # Only meaningful when preference_applied_note is set: whether at least
    # one shown product's listed color is literally (or very closely) what
    # the customer asked for -- computed deterministically in search/turn.py
    # rather than left for the responder LLM to judge, so the "we don't
    # actually have that exact color" disclosure is reliable.
    preference_exact_match: bool
    # Only meaningful when preference_applied_note is set: fewer than
    # search/turn.py's _MIN_FILTERED_RESULTS items matched the filter -- the
    # responder should present them (never discard a real match just because
    # there are few) but invite the customer to see other colors too if they
    # want more options.
    preference_narrow: bool
    # The ACTUAL text searched on, set by search_node whenever it differs
    # from user_message -- i.e. a turn that resolved a preference clarifying
    # question, where user_message is the customer's answer ("black
    # probably") rather than the original request ("find shorts"). Passed to
    # the responder as the effective "current ask" instead of user_message.
    # None on every other turn (responder falls back to user_message).
    effective_query: Optional[str]
    # Set by search_node when the customer asked for a cheaper alternative
    # (see search/refinement.py) and nothing in the resolved category beats
    # the cheapest price already shown this session -- the category label,
    # so the responder says plainly that it's already the cheapest available
    # instead of presenting `products` (the confirmed-cheapest item(s)) as a
    # fresh find. None otherwise.
    cheapest_already_note: Optional[str]
