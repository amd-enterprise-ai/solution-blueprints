# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Wires together the assistant's LangGraph: every node function plus
build_graph()/assistant_graph, the compiled graph main.py invokes per turn.

Turn flow: safety_input_node gates the turn first -- a block short-circuits
straight to END with a canned safe reply before the router or any side
effect runs. Otherwise router_node classifies and a conditional edge
dispatches: product_search -> search_node -> responder_node, cart_action ->
cart_node, bundle -> bundle_node, chat -> responder_node directly. An
uploaded image short-circuits the classifier straight to product_search (an
image is unambiguous search intent). cart_node and bundle_node are
deterministic-first and terminal for most outcomes (a templated reply, no
LLM, no output guard needed); only a successful cart replace/augment or
bundle solve continues on to responder_node for an LLM-phrased reply, which
then passes through safety_output_node before END.

The actual routing/parsing/business logic lives in graph.router
(classification + overrides, including its own trace.action() calls -- see
that module's docstring), cart.turn (cart turns), bundle.turn (bundle
turns), and graph.responder (message building + citation guards) -- this
module is just the graph's plumbing and the thin node wrappers that call
into them.
"""

import logging
import time
from typing import Optional

import as_product_client as product_client
import as_safety
import as_vlm as vlm
from as_config import PREFERENCE_CLARIFY_ENABLED, SEARCH_TOP_K
from as_llm import chat_completion
from as_trace import NO_TIMINGS, TurnTrace, fmt_hits, fmt_image_fingerprint
from bundle.turn import run_bundle_turn
from cart.turn import run_cart_turn
from langgraph.graph import END, StateGraph
from search.turn import run_search_turn

from .responder import (
    _guard_bundle_completeness,
    _guard_chat_citations,
    _guard_search_citations,
    build_convo_context,
    build_responder_messages,
)
from .router import classify_route, route_with_pending
from .state import GraphState

log = logging.getLogger("assistant-server")


async def run_image_search(
    image_data_uri: str,
    user_message: str,
    top_k: int = SEARCH_TOP_K,
    trace: Optional[TurnTrace] = None,
    timings=None,
) -> tuple[list[dict], str]:
    """Image (visual) product search, shared by the graph's search_node and
    the SSE path in main.py.

    Approach: the VLM describes the item into a search query, which is combined
    with the customer's own text (if any) and sent -- alongside the raw image
    bytes -- to product-search's /search/image. product-search then does CLIP
    image-to-image similarity on the photo AND e5 / CLIP-text retrieval on the
    combined query, fused by RRF. The text query is what compensates for
    vanilla CLIP's weak garment-type discrimination.

    Best-effort VLM: if the description call fails we still run a CLIP-only
    visual search (with just the customer's text, if any) rather than losing
    the turn.
    """
    timings = timings or NO_TIMINGS
    if trace:
        trace.action(f"image: {fmt_image_fingerprint(image_data_uri)}")
    description = ""
    try:
        with timings.step("vlm"):
            description = await vlm.describe_image(image_data_uri, focus_hint=(user_message or None))
        if trace:
            trace.action(f"VLM described image as: {description!r}")
    except Exception:
        log.exception("image search: VLM describe failed; falling back to CLIP-only visual search")
        if trace:
            trace.action("VLM describe FAILED -> CLIP-only visual search")

    parts = [p for p in ((user_message or "").strip(), description.strip()) if p]
    combined_query = ". ".join(parts) or None
    if trace:
        trace.action(f"product search (image + text): query={combined_query!r}")

    mime, image_bytes = product_client.split_data_uri(image_data_uri)
    with timings.step("search"):
        products = await product_client.search_by_image(
            image_bytes, query=combined_query, top_k=top_k, content_type=mime
        )
    return products, description


async def router_node(state: GraphState) -> dict:
    trace = state.get("trace")
    timings = state.get("timings") or NO_TIMINGS
    # An uploaded image is unambiguous product-search intent -- skip the
    # classifier call (one fewer LLM round-trip) and route straight to search.
    if state.get("image"):
        log.info("router: route=product_search (image upload)")
        if trace:
            trace.set_route("product_search")
            trace.action("route forced to product_search (image upload; classifier skipped)")
        return {"route": "product_search"}
    with timings.step("classify"):
        route = await classify_route(state["user_message"], state.get("history"), state.get("convo"), trace=trace)
    route = route_with_pending(route, state.get("convo"), state["user_message"], trace=trace)
    if trace:
        trace.set_route(route)
    return {"route": route}


async def search_node(state: GraphState) -> dict:
    # Success metrics (hit count + latency) are logged inside the product
    # client so the graph and the streaming path share one source of truth;
    # here we only log the degrade-to-chat fallback.
    trace = state.get("trace")
    timings = state.get("timings") or NO_TIMINGS
    image = state.get("image")
    image_description = None
    convo = state.get("convo") or {}
    preference_fallback_note = None
    preference_applied_note = None
    preference_exact_match = False
    preference_narrow = False
    effective_query = None
    cheapest_already_note = None
    try:
        if image:
            products, image_description = await run_image_search(
                image, state["user_message"], top_k=SEARCH_TOP_K, trace=trace, timings=timings
            )
        elif PREFERENCE_CLARIFY_ENABLED:
            with timings.step("search"):
                turn = await run_search_turn(
                    state["session_id"], state["user_message"], state["history"], convo, trace=trace, timings=timings
                )
            if turn.response:
                # A preference clarifying question -- no search ran this turn.
                # _search_gate routes this straight to END (fixed text, no
                # responder LLM call, mirrors bundle_node's dead-end shape).
                return {"response": turn.response, "products": None, "convo": turn.convo}
            if trace:
                # turn.query, NOT state["user_message"] -- on a turn that
                # resolved a clarify question, user_message is the
                # customer's ANSWER ("black probably"), not what was
                # actually searched for ("find shorts").
                trace.action(f"product search (text): query={turn.query!r}")
            products = turn.products
            convo = turn.convo
            preference_fallback_note = turn.fallback_note
            preference_applied_note = turn.preference_applied_note
            preference_exact_match = turn.preference_exact_match
            preference_narrow = turn.preference_narrow
            effective_query = turn.query
            cheapest_already_note = turn.cheapest_already_note
        else:
            if trace:
                trace.action(f"product search (text): query={state['user_message']!r}")
            with timings.step("search"):
                products = await product_client.search(state["user_message"], top_k=SEARCH_TOP_K)
    except Exception:
        log.exception("search_node: product-search failed; degrading to chat reply")
        if trace:
            trace.action("product search FAILED -> plain chat reply")
        return {"products": None}
    if trace:
        trace.action(f"hits: {fmt_hits(products)}")
    return {
        "products": products,
        "image_description": image_description,
        "convo": convo,
        "preference_fallback_note": preference_fallback_note,
        "preference_applied_note": preference_applied_note,
        "preference_exact_match": preference_exact_match,
        "preference_narrow": preference_narrow,
        "effective_query": effective_query,
        "cheapest_already_note": cheapest_already_note,
    }


def _search_gate(state: GraphState) -> str:
    # search_node sets `response` only for its one deterministic dead end (a
    # preference clarifying question) -- mirrors _bundle_gate/_cart_gate.
    return "reply" if state.get("response") else "continue"


async def cart_node(state: GraphState) -> dict:
    """Deterministic cart turn. Delegates to cart.turn.run_cart_turn (shared with
    the SSE path) which parses intent, resolves the referenced product against
    the shown cards, calls session-store's cart API, and templates the reply.
    No responder LLM runs here -- prices come from the cart snapshot, so a cart
    turn can't misquote them."""
    trace = state.get("trace")
    timings = state.get("timings") or NO_TIMINGS
    turn = await run_cart_turn(
        state["session_id"],
        state["user_message"],
        state.get("convo") or {},
        history=state.get("history"),
        trace=trace,
        timings=timings,
    )
    if trace:
        trace.action(f"cart: {turn.cart.get('item_count', 0)} item(s), subtotal {turn.cart.get('subtotal')}")
    return {
        "response": turn.response,
        "cart": turn.cart,
        "convo": turn.convo,
        # None, not turn.products (which defaults to []), for the
        # is_chat_fallback dead end: products=None is what tells
        # responder_node "no search/bundle ran this turn" so it builds
        # convo_context and uses the plain chat framing, same as a direct
        # chat-route hit -- products=[] would instead read as "a search ran
        # and found nothing" (see build_responder_messages).
        "products": None if turn.is_chat_fallback else turn.products,
        "is_bundle": turn.is_bundle,
        "is_chat_fallback": turn.is_chat_fallback,
        # cart.common.CartTurn carries no authoritative total (see
        # GraphState.bundle_total's docstring); the replace/augment backstop
        # reached via cart_action degrades to the responder's own
        # best-effort total instead.
        "bundle_total": None,
        # Same known gap as bundle_total above -- cart.common.CartTurn has
        # no owned_in_look equivalent either.
        "owned_in_look": [],
    }


def _cart_gate(state: GraphState) -> str:
    # Mirrors _bundle_gate: cart_node is deterministic-first and terminal for
    # every op EXCEPT a successful "replace" (turn.is_bundle=True, hands a
    # solver-produced look to responder_node exactly like a bundle hit -- see
    # cart.ops._do_replace) OR an op=="none" question dead end
    # (turn.is_chat_fallback=True, hands off for a real convo-grounded
    # answer instead of the canned reply -- see cart.turn's op=="none"
    # branch). Both leave turn.response empty on purpose.
    return "continue" if (state.get("is_bundle") or state.get("is_chat_fallback")) else "reply"


async def bundle_node(state: GraphState) -> dict:
    """Deterministic-first bundle turn. Delegates to bundle.turn.run_bundle_turn
    (parse budget/occasion, merge with the cart, call product-search's
    /bundle/solve) -- no LLM runs for the actual computation, only (when
    needed) to extract budget/occasion from free text. Three of the four
    outcomes are fixed replies with no responder LLM call at all; only a
    successful solve flows on to responder_node, exactly like search_node."""
    trace = state.get("trace")
    timings = state.get("timings") or NO_TIMINGS
    turn = await run_bundle_turn(
        state["session_id"],
        state["user_message"],
        state["history"],
        state.get("convo") or {},
        trace=trace,
        timings=timings,
    )
    if turn.response:
        # Clarify / over-budget / no-match -- fixed string, no LLM, no output
        # guard (there's nothing free-text to fabricate). Short-circuits to
        # END via _bundle_gate below, same shape as a blocked safety turn.
        return {
            "response": turn.response,
            "products": [],
            "convo": turn.convo,
            "is_bundle": False,
            "bundle_total": None,
            "owned_in_look": [],
        }
    # Solver found something -- hand the items to responder_node exactly like
    # a product_search hit; is_bundle only changes how it's introduced.
    return {
        "products": turn.products,
        "convo": turn.convo,
        "is_bundle": True,
        "bundle_total": turn.total,
        "owned_in_look": turn.owned_in_look,
    }


def _bundle_gate(state: GraphState) -> str:
    # bundle_node sets `response` only for its three deterministic dead ends.
    return "reply" if state.get("response") else "continue"


async def responder_node(state: GraphState) -> dict:
    products = state.get("products")
    timings = state.get("timings") or NO_TIMINGS
    trace = state.get("trace")
    # On a chat turn (no search this turn, no image, no bundle) feed the
    # shown/focused items as context so pronoun / attribute / styling
    # questions resolve.
    convo_context = None
    if products is None and not state.get("image"):
        convo_context = build_convo_context(state.get("convo"))
    messages = build_responder_messages(
        state["history"],
        state["user_message"],
        products,
        image_search=bool(state.get("image")),
        image_description=state.get("image_description"),
        convo_context=convo_context,
        is_bundle=bool(state.get("is_bundle")),
        bundle_total=state.get("bundle_total"),
        owned_in_look=state.get("owned_in_look"),
        preference_fallback_note=state.get("preference_fallback_note"),
        preference_applied_note=state.get("preference_applied_note"),
        preference_exact_match=bool(state.get("preference_exact_match")),
        preference_narrow=bool(state.get("preference_narrow")),
        effective_query=state.get("effective_query"),
        cheapest_already_note=state.get("cheapest_already_note"),
    )

    t0 = time.perf_counter()
    response = await chat_completion(messages, temperature=0.4)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    timings.mark("responder", elapsed_ms)

    # Citation guards (see graph.responder for the full rationale on each):
    # the chat route has no product grounding (only build_convo_context's
    # text summary), so it's checked against the live catalog
    # (_guard_chat_citations). A bundle turn gets the completeness guard
    # (_guard_bundle_completeness) -- its `products` are real, but the model
    # can still narrate only some of them, or invent an extra one. A plain
    # product_search/image_search turn's `products` came from a real search
    # too, and can be invented from just as easily on a thin result set --
    # _guard_search_citations checks those against `products` directly, no
    # catalog lookup needed.
    if products is None and not state.get("image"):
        response = await _guard_chat_citations(messages, response, timings, trace=trace)
    elif state.get("is_bundle") and products:
        response = await _guard_bundle_completeness(
            messages, response, products, state.get("owned_in_look"), timings, trace=trace
        )
    elif products:
        response = await _guard_search_citations(messages, response, products, timings, trace=trace)

    grounding = "no-search" if products is None else f"{len(products)} product(s)"
    log.info(
        "responder: grounding=%s, history=%d turn(s), resp_len=%d, %.0f ms",
        grounding,
        len(state["history"]),
        len(response),
        elapsed_ms,
    )
    return {"response": response}


async def safety_input_node(state: GraphState) -> dict:
    """Guard the customer's message before routing / any mutation. On a block,
    replace the turn with a canned safe reply and short-circuit to END -- the
    router, search, responder and cart mutation never run. Fail-open behaviour
    lives in as_safety (a guard outage allows the turn)."""
    trace = state.get("trace")
    verdict = await as_safety.check_input(state["user_message"], state.get("history"))
    if not verdict.blocked:
        return {}
    safe = as_safety.safe_message(verdict)
    if trace:
        trace.action(f"safety(input) BLOCK categories={verdict.categories} -> safe reply")
    # route="safety" tells _input_gate to send this straight to END and lets
    # main.py's /chat post-processing treat it as a non-search, non-cart turn.
    return {"route": "safety", "response": safe, "products": None, "safety_blocked": True}


async def safety_output_node(state: GraphState) -> dict:
    """Guard the responder's reply. On a block, swap in a canned safe reply.
    (This is the /chat path; the SSE path in main.py performs the equivalent
    check and does a visible rollback via `event: safety_override`.)"""
    trace = state.get("trace")
    response = state.get("response") or ""
    verdict = await as_safety.check_output(
        state["user_message"], response, state.get("history"), bundle_total=state.get("bundle_total")
    )
    if not verdict.blocked:
        return {}
    safe = as_safety.safe_message(verdict)
    if trace:
        trace.action(f"safety(output) BLOCK categories={verdict.categories} -> safe reply")
    return {"response": safe, "products": None, "safety_blocked": True}


def _input_gate(state: GraphState) -> str:
    # safety_input_node sets route="safety" only when it blocked the turn.
    return "block" if state.get("route") == "safety" else "allow"


def _select_route(state: GraphState) -> str:
    # route is guaranteed to be in KNOWN_ROUTES by classify_route / router_node.
    return state["route"]


def build_graph():
    graph = StateGraph(GraphState)
    graph.add_node("safety_input_node", safety_input_node)
    graph.add_node("router_node", router_node)
    graph.add_node("search_node", search_node)
    graph.add_node("cart_node", cart_node)
    graph.add_node("bundle_node", bundle_node)
    graph.add_node("responder_node", responder_node)
    graph.add_node("safety_output_node", safety_output_node)
    # Every turn is gated on input first; a block short-circuits to END with a
    # canned safe reply before the router / any side effect runs.
    graph.set_entry_point("safety_input_node")
    graph.add_conditional_edges(
        "safety_input_node",
        _input_gate,
        {"allow": "router_node", "block": END},
    )
    graph.add_conditional_edges(
        "router_node",
        _select_route,
        {
            "product_search": "search_node",
            "cart_action": "cart_node",
            "bundle": "bundle_node",
            "chat": "responder_node",
        },
    )
    # search_node is deterministic-first only for its one dead end (a
    # preference clarifying question, fixed text, no LLM) -- mirrors
    # _bundle_gate/_cart_gate; a completed search (or a degrade-to-chat
    # failure) continues to responder_node as before.
    graph.add_conditional_edges(
        "search_node",
        _search_gate,
        {"reply": END, "continue": "responder_node"},
    )
    # cart_node templates its own reply (no responder LLM) and is terminal for
    # every op except a successful "replace" -- prices come from the cart
    # snapshot for the templated cases, so there's nothing to fabricate there
    # and the output guard is skipped for them. A replace hands a fresh
    # bundle-solver look to responder_node instead, exactly like bundle_node's
    # "continue" branch, so ITS text does go through the output guard.
    graph.add_conditional_edges(
        "cart_node",
        _cart_gate,
        {"reply": END, "continue": "responder_node"},
    )
    # bundle_node is deterministic-first: a dead-end (clarify / over-budget /
    # no-match) short-circuits to END exactly like cart_node (fixed string,
    # no LLM, output guard skipped); a successful solve continues to
    # responder_node, exactly like search_node, so its LLM text IS guarded.
    graph.add_conditional_edges(
        "bundle_node",
        _bundle_gate,
        {"reply": END, "continue": "responder_node"},
    )
    graph.add_edge("responder_node", "safety_output_node")
    graph.add_edge("safety_output_node", END)
    return graph.compile()


assistant_graph = build_graph()
