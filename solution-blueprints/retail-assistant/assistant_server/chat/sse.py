# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""The /chat/stream turn, as a manually-written SSE generator.

This is NOT built on the LangGraph graph in graph/graph.py -- it duplicates the
graph's routing/cart/bundle/responder flow by hand so the responder's reply
can be token-streamed to the client, with a few extra pieces the blocking
path doesn't need:

  * Speculative generation gated on the input safety guard: the responder
    starts generating while the input guard is still deciding, but tokens
    are held in a buffer and only revealed once the guard says "allow". If
    it says "block" first, the buffer is dropped and a canned safe reply is
    sent instead -- so nothing unsafe is ever shown (no flash).
  * Visible rollback for the output guard: the reply is already on screen
    (streamed) by the time it's validated, so a block replaces it in place
    via `event: safety_override` rather than simply not sending it.

Because this path builds its reply directly instead of going through
graph.graph.responder_node, any change made there (the citation guard, the
grounding-message construction, etc.) must be mirrored here too -- see each
call site's comments for what it mirrors. Route classification itself is
the one piece that does not need re-deriving here: classify_route /
route_with_pending (graph.router) take an optional `trace` and record their
own decisions into it -- this file just has to pass `trace` through, not
re-implement the override detection (see graph.router's module docstring).
"""

import asyncio
import json
import logging
from typing import Optional

import as_config as config
import as_product_client as product_client
import as_safety
import as_session_client as session_client
import as_trace
from as_llm import chat_completion_stream
from bundle.turn import run_bundle_turn
from cart.common import slim_product
from cart.turn import run_cart_turn
from graph.graph import run_image_search
from graph.responder import (
    _guard_bundle_completeness,
    _guard_chat_citations,
    _guard_search_citations,
    build_convo_context,
    build_responder_messages,
    select_cited_products,
)
from graph.router import classify_route, route_with_pending
from search.turn import run_search_turn

from .common import BLOCKED_TURN_PLACEHOLDER, IMAGE_TURN_PLACEHOLDER, load_convo, sanitize_for_log, save_convo

log = logging.getLogger("assistant-server")


async def sse_chat(session_id: str, message: str, image: Optional[str] = None):
    # sid truncated to 8 chars for log correlation -- enough to group a
    # turn's lines, not the full session identifier. Content is never logged
    # here (metrics only); the full-content transcript, when TRACE_TRANSCRIPT
    # is on, is emitted separately via as_trace at the end of the turn.
    # Sanitized because session_id is user-controlled (log-injection guard).
    sid = sanitize_for_log(session_id[:8])
    log.info("stream: turn start sid=%s (msg_len=%d, image=%s)", sid, len(message), bool(image))

    trace = as_trace.start(session_id, message, has_image=bool(image))
    timings = as_trace.Timings()
    with timings.step("history"):
        history = await session_client.get_history(session_id)
    with timings.step("state"):
        convo = await load_convo(session_id)

    # Launch the input safety check NOW so it overlaps routing + search +
    # responder generation on the LLM (speculative execution). Responder tokens
    # are buffered and only revealed once this resolves to "allow"; on "block"
    # we discard the buffer and send a canned safe reply, so nothing unsafe is
    # ever shown (no flash). A side effect (cart mutation) is never performed
    # before this resolves. Fail-open behaviour lives in as_safety.
    # `history` is judgement CONTEXT for the guard -- without it, a bare
    # reply answering the assistant's own clarifying question (a budget/
    # occasion figure) is indistinguishable from an unprompted price/discount
    # demand.
    guard_task = asyncio.create_task(as_safety.check_input(message, history))

    # An uploaded image short-circuits to product_search (mirrors router_node);
    # otherwise classify, then apply the pending override. Route isn't streamed
    # token-by-token -- it's one short call and the frontend needs it up front
    # (e.g. to show a "searching..." state). classify_route/route_with_pending
    # record their own decision into `trace` (see graph.router) -- nothing
    # else to log here.
    if image:
        route = "product_search"
        if trace:
            trace.action("route forced to product_search (image upload; classifier skipped)")
    else:
        with timings.step("classify"):
            route = await classify_route(message, history, convo, trace=trace)
        route = route_with_pending(route, convo, message, trace=trace)
    if trace:
        trace.set_route(route)
    yield f"event: route\ndata: {json.dumps({'route': route})}\n\n"

    # ---- cart_action: deterministic, non-streamed --------------------------
    # A cart reply is short and templated, so there's no benefit to token
    # streaming; emit it as one data frame plus an `event: cart` frame for the
    # UI. run_cart_turn is the same engine cart_node uses (single source).
    # products: None -> no search/bundle ran => plain reply.
    #           [...] (incl. []) -> search/bundle ran, hits ground the responder.
    products = None
    image_description = None
    is_bundle = False
    # See graph.state.GraphState.bundle_total's docstring -- the solver's
    # authoritative total for the whole look, so the responder states it
    # instead of re-deriving one from whichever items it narrates. Stays
    # None for the cart_action replace/augment backstop below, since
    # cart.common.CartTurn carries no such field -- a known, smaller gap
    # versus the direct bundle-route path below.
    bundle_total = None
    # The subset of the look already in the customer's cart -- see
    # BundleTurn.owned_in_look's docstring. Same None default/gap as
    # bundle_total above for the cart_action replace/augment backstop.
    owned_in_look = None
    # Set only by the product_search branch below (PREFERENCE_CLARIFY_ENABLED)
    # when a structured attribute filter came back with too few hits and was
    # retried unfiltered -- see search/turn.py.
    preference_fallback_note = None
    # Set alongside preference_fallback_note (mutually exclusive) when the
    # filter DID produce these results -- a coarse family match, not an
    # exact color, so the responder shouldn't overclaim precision from it.
    preference_applied_note = None
    # Only meaningful alongside preference_applied_note: whether at least one
    # returned product's listed color is literally the customer's own word --
    # computed deterministically in search/turn.py, not left to the LLM.
    preference_exact_match = False
    # Only meaningful alongside preference_applied_note: fewer than
    # search/turn.py's _MIN_FILTERED_RESULTS items matched -- the responder
    # should still present them but invite the customer to see other colors
    # too if they want more options.
    preference_narrow = False
    # The ACTUAL text searched on, when it differs from `message` -- see
    # search/turn.py.SearchTurn.query's docstring.
    effective_query = None
    # Set only by the product_search branch below when a "cheaper" ask (see
    # search/refinement.py) found nothing beating the price already shown in
    # the resolved category -- the category label, so the responder says so
    # plainly instead of "found nothing". See SearchTurn.cheapest_already_note.
    cheapest_already_note = None

    if route == "cart_action":
        # Cart mutation is a side effect -- it must never run on a blocked turn,
        # so we wait for the input guard here (no speculation on the write).
        verdict = await guard_task
        if verdict.blocked:
            safe = as_safety.safe_message(verdict)
            yield f"data: {json.dumps({'delta': safe})}\n\n"
            with timings.step("persist"):
                await session_client.append_message(session_id, "user", BLOCKED_TURN_PLACEHOLDER)
                await session_client.append_message(session_id, "assistant", safe)
            # convo is intentionally NOT saved: a blocked turn leaves the cart
            # and conversational state (last_shown / pending) untouched.
            log.info("stream: turn done sid=%s (route=cart_action, INPUT BLOCKED)", sid)
            if trace:
                trace.set_response(safe)
                trace.action(f"safety(input) BLOCK categories={verdict.categories} -> safe reply")
                trace.emit()
            yield f"event: done\ndata: {json.dumps({'response': safe})}\n\n"
            return

        turn = await run_cart_turn(session_id, message, convo, history=history, trace=trace, timings=timings)
        yield f"event: cart\ndata: {json.dumps({'cart': turn.cart})}\n\n"
        if turn.checkout:
            yield "event: checkout\ndata: {}\n\n"

        if turn.is_bundle:
            # A successful "replace" / "augment" (cart.ops._do_replace /
            # _do_add's backstop): turn.response is empty ON PURPOSE here --
            # this falls through to the SAME responder/streaming/output-guard
            # path a bundle_node hit uses below, instead of the templated
            # single-frame reply the rest of cart_action gets. Mirrors
            # graph.graph._cart_gate, which the graph-based /chat endpoint
            # uses for the same case.
            convo = turn.convo
            products = turn.products
            is_bundle = True
        elif turn.is_chat_fallback:
            # op=="none" decided this message is a genuine question (e.g.
            # "what is it made of?" right after an add), not negation/
            # irrealis/sarcasm/bare ack -- see cart.turn's op=="none" branch.
            # turn.response is empty ON PURPOSE, same shape as is_bundle
            # above: falls through to the plain chat framing below (products
            # stays None -- no search/bundle ran this turn) instead of the
            # dead-end canned reply. Mirrors graph.graph._cart_gate's
            # is_chat_fallback branch.
            convo = turn.convo
        else:
            yield f"data: {json.dumps({'delta': turn.response})}\n\n"
            with timings.step("persist"):
                await session_client.append_message(session_id, "user", message or IMAGE_TURN_PLACEHOLDER)
                await session_client.append_message(session_id, "assistant", turn.response)
            with timings.step("persist_state"):
                await save_convo(session_id, turn.convo)

            log.info("stream: turn done sid=%s (route=cart_action, resp_len=%d)", sid, len(turn.response))
            log.info("timing sid=%s %s", sid, timings.summary())
            if trace:
                trace.set_response(turn.response)
                trace.action(f"cart: {turn.cart.get('item_count', 0)} item(s), subtotal {turn.cart.get('subtotal')}")
                trace.set_timing(timings.summary())
                trace.emit()
            yield f"event: done\ndata: {json.dumps({'response': turn.response})}\n\n"
            return
    elif route == "bundle":
        # Read-only against the cart (no mutation), so -- like product_search
        # -- it's safe to run concurrently with the input guard. Its three
        # dead-end replies are fixed strings with no LLM/token-buffering step
        # of their own, so (like cart_action) we explicitly await the guard
        # before emitting one, rather than relying on the streaming buffer
        # below (which only wraps the LLM responder path).
        bundle_turn = await run_bundle_turn(session_id, message, history, convo, trace=trace, timings=timings)
        if bundle_turn.response:
            verdict = await guard_task
            if verdict.blocked:
                safe = as_safety.safe_message(verdict)
                yield f"data: {json.dumps({'delta': safe})}\n\n"
                with timings.step("persist"):
                    await session_client.append_message(session_id, "user", BLOCKED_TURN_PLACEHOLDER)
                    await session_client.append_message(session_id, "assistant", safe)
                log.info("stream: turn done sid=%s (route=bundle, INPUT BLOCKED)", sid)
                if trace:
                    trace.set_response(safe)
                    trace.action(f"safety(input) BLOCK categories={verdict.categories} -> safe reply")
                    trace.emit()
                yield f"event: done\ndata: {json.dumps({'response': safe})}\n\n"
                return

            yield f"data: {json.dumps({'delta': bundle_turn.response})}\n\n"
            with timings.step("persist"):
                await session_client.append_message(session_id, "user", message or IMAGE_TURN_PLACEHOLDER)
                await session_client.append_message(session_id, "assistant", bundle_turn.response)
            # last_shown is intentionally left as-is (a clarify / over-budget /
            # no-match reply isn't a real result set and shouldn't clobber
            # whatever was shown before this turn) -- but `pending` DOES need
            # persisting: on a clarify dead-end, bundle_turn.convo carries the
            # partial {budget, profile_key} we've resolved so far (see
            # bundle.turn.PENDING_KIND), and route_with_pending relies on it
            # being on disk for the next turn. On over-budget/no-match it's
            # already been cleared by run_bundle_turn -- saving it either way
            # is correct and simpler than special-casing which dead end this is.
            with timings.step("persist_state"):
                await save_convo(session_id, bundle_turn.convo)
            log.info("stream: turn done sid=%s (route=bundle, deterministic reply)", sid)
            if trace:
                trace.set_response(bundle_turn.response)
                trace.set_timing(timings.summary())
                trace.emit()
            yield f"event: done\ndata: {json.dumps({'response': bundle_turn.response})}\n\n"
            return

        # Solver found something -- fall through to the ordinary
        # responder/streaming/output-guard path below, exactly like a
        # product_search hit; is_bundle only changes how it's introduced.
        # convo must be reassigned here: bundle_turn.convo carries last_bundle
        # (see bundle.turn.run_bundle_turn), which the augment/replace
        # override in route_with_pending needs on the NEXT turn, and
        # everything below otherwise keeps using the pre-turn `convo` loaded
        # at the top of this function.
        convo = bundle_turn.convo
        products = bundle_turn.products
        is_bundle = True
        bundle_total = bundle_turn.total
        owned_in_look = bundle_turn.owned_in_look
    elif route == "product_search":
        try:
            if image:
                # run_image_search times its own vlm + search sub-steps.
                products, image_description = await run_image_search(image, message, trace=trace, timings=timings)
                if trace:
                    trace.action(f"hits: {as_trace.fmt_hits(products)}")
            elif config.PREFERENCE_CLARIFY_ENABLED:
                with timings.step("search"):
                    search_turn = await run_search_turn(
                        session_id, message, history, convo, trace=trace, timings=timings
                    )

                if search_turn.response:
                    # A preference clarifying question -- fixed text, no LLM,
                    # so (like bundle's dead-end replies above) we explicitly
                    # await the guard and emit it as one frame rather than
                    # falling through to the token-streaming responder below.
                    verdict = await guard_task
                    if verdict.blocked:
                        safe = as_safety.safe_message(verdict)
                        yield f"data: {json.dumps({'delta': safe})}\n\n"
                        with timings.step("persist"):
                            await session_client.append_message(session_id, "user", BLOCKED_TURN_PLACEHOLDER)
                            await session_client.append_message(session_id, "assistant", safe)
                        log.info("stream: turn done sid=%s (route=product_search, INPUT BLOCKED)", sid)
                        if trace:
                            trace.set_response(safe)
                            trace.action(f"safety(input) BLOCK categories={verdict.categories} -> safe reply")
                            trace.emit()
                        yield f"event: done\ndata: {json.dumps({'response': safe})}\n\n"
                        return

                    yield f"data: {json.dumps({'delta': search_turn.response})}\n\n"
                    with timings.step("persist"):
                        await session_client.append_message(session_id, "user", message or IMAGE_TURN_PLACEHOLDER)
                        await session_client.append_message(session_id, "assistant", search_turn.response)
                    # last_shown is intentionally left as-is (a clarifying
                    # question isn't a real result set) -- but `pending` DOES
                    # need persisting, same reasoning as bundle's clarify
                    # dead-end above (see search.turn.PENDING_KIND).
                    with timings.step("persist_state"):
                        await save_convo(session_id, search_turn.convo)
                    log.info("stream: turn done sid=%s (route=product_search, clarify)", sid)
                    if trace:
                        trace.set_response(search_turn.response)
                        trace.set_timing(timings.summary())
                        trace.emit()
                    yield f"event: done\ndata: {json.dumps({'response': search_turn.response})}\n\n"
                    return

                convo = search_turn.convo
                products = search_turn.products
                preference_fallback_note = search_turn.fallback_note
                preference_applied_note = search_turn.preference_applied_note
                preference_exact_match = search_turn.preference_exact_match
                preference_narrow = search_turn.preference_narrow
                effective_query = search_turn.query
                cheapest_already_note = search_turn.cheapest_already_note
                if trace:
                    # search_turn.query, NOT `message` -- on a turn that
                    # resolved a clarify question, `message` is the
                    # customer's ANSWER ("black probably"), not what was
                    # actually searched for ("find shorts").
                    trace.action(f"product search (text): query={search_turn.query!r}")
                    trace.action(f"hits: {as_trace.fmt_hits(products)}")
            else:
                if trace:
                    trace.action(f"product search (text): query={message!r}")
                with timings.step("search"):
                    products = await product_client.search(message)
                if trace:
                    trace.action(f"hits: {as_trace.fmt_hits(products)}")
        except Exception:
            # Degrade to a plain chat reply; no products frame will be sent.
            log.exception("product search failed; degrading to chat reply")
            products = None
            if trace:
                trace.action("product search FAILED -> plain chat reply")

    # On a chat turn, feed the shown/focused items as context (build in
    # graph.responder so /chat and SSE share the same construction).
    convo_context = build_convo_context(convo) if (products is None and not image) else None

    messages = build_responder_messages(
        history,
        message,
        products,
        image_search=bool(image),
        image_description=image_description,
        convo_context=convo_context,
        is_bundle=is_bundle,
        bundle_total=bundle_total,
        owned_in_look=owned_in_look,
        preference_fallback_note=preference_fallback_note,
        preference_applied_note=preference_applied_note,
        preference_exact_match=preference_exact_match,
        preference_narrow=preference_narrow,
        effective_query=effective_query,
        cheapest_already_note=cheapest_already_note,
    )
    # ---- speculative generation, gated on the input guard --------------------
    # Generate while `guard_task` is still deciding, but hold the tokens in
    # `chunks` and reveal them only once the guard says "allow". If it says
    # "block" first, we stop consuming the stream (leaving the async-for closes
    # the LLM stream, cancelling generation server-side), drop the buffer, and
    # send a canned safe reply -- so nothing unsafe is ever shown (no flash).
    # Once flushed, the input guard has already allowed and can't retroactively
    # block; only the output guard (below) can still intervene, via a rollback.
    chunks: list[str] = []
    flushed = False
    input_blocked = False
    with timings.step("responder"):
        async for delta in chat_completion_stream(messages):
            chunks.append(delta)
            if flushed:
                yield f"data: {json.dumps({'delta': delta})}\n\n"
                continue
            if guard_task.done():
                verdict = guard_task.result()
                if verdict.blocked:
                    input_blocked = True
                    break
                flushed = True
                for buffered in chunks:  # release everything held so far, in order
                    yield f"data: {json.dumps({'delta': buffered})}\n\n"

    # Generation finished before the guard resolved: settle it now.
    if not flushed and not input_blocked:
        verdict = await guard_task
        if verdict.blocked:
            input_blocked = True
        else:
            for buffered in chunks:
                yield f"data: {json.dumps({'delta': buffered})}\n\n"

    if input_blocked:
        verdict = guard_task.result()
        safe = as_safety.safe_message(verdict)
        yield f"data: {json.dumps({'delta': safe})}\n\n"
        with timings.step("persist"):
            await session_client.append_message(session_id, "user", BLOCKED_TURN_PLACEHOLDER)
            await session_client.append_message(session_id, "assistant", safe)
        # convo (last_shown / pending) left untouched on a blocked turn.
        log.info("stream: turn done sid=%s (route=%s, INPUT BLOCKED)", sid, route)
        if trace:
            trace.set_response(safe)
            trace.action(f"safety(input) BLOCK categories={verdict.categories} -> safe reply")
            trace.emit()
        yield f"event: done\ndata: {json.dumps({'response': safe})}\n\n"
        return

    full_response = "".join(chunks)

    # Citation/completeness guards (see graph.responder for the full
    # rationale on each): this SSE path builds its reply directly instead of
    # going through responder_node, so it doesn't inherit any of these
    # automatically -- each has to be called here too. A correction has to
    # be made VISIBLE, not just persisted, since the (possibly wrong) text
    # was already streamed token-by-token above -- emits event:
    # reply_corrected, which the frontend swaps a bubble's contents in place
    # for, same as event: safety_override below, but WITHOUT that event's
    # "this reply was safety-filtered" connotation: a citation fix is a
    # quality correction, not a safety rollback, and must not be styled or
    # asserted on as one (see graph.responder / run_scenarios_multithreads_2.py's
    # `safety_override` expect-key docs, which are specifically about the
    # output guardrail below).
    if products is None and not image:
        with timings.step("citation_guard"):
            corrected = await _guard_chat_citations(messages, full_response, timings, trace=trace)
        if corrected != full_response:
            full_response = corrected
            yield f"event: reply_corrected\ndata: {json.dumps({'corrected': True, 'response': full_response})}\n\n"
    elif is_bundle and products:
        with timings.step("bundle_completeness_guard"):
            corrected = await _guard_bundle_completeness(
                messages, full_response, products, owned_in_look, timings, trace=trace
            )
        if corrected != full_response:
            full_response = corrected
            yield f"event: reply_corrected\ndata: {json.dumps({'corrected': True, 'response': full_response})}\n\n"
    elif products:
        with timings.step("search_citation_guard"):
            corrected = await _guard_search_citations(messages, full_response, products, timings, trace=trace)
        if corrected != full_response:
            full_response = corrected
            yield f"event: reply_corrected\ndata: {json.dumps({'corrected': True, 'response': full_response})}\n\n"

    # ---- output guard: visible rollback --------------------------------------
    # The reply is already on screen (streamed). Validate the assembled text; on
    # a block, replace it in place via `event: safety_override` (the frontend
    # swaps the bubble contents) and persist the safe reply, not the original.
    with timings.step("safety_out"):
        out_verdict = await as_safety.check_output(message, full_response, history, bundle_total=bundle_total)
    if out_verdict.blocked:
        safe = as_safety.safe_message(out_verdict)
        yield f"event: safety_override\ndata: {json.dumps({'safety_override': True, 'response': safe})}\n\n"
        with timings.step("persist"):
            await session_client.append_message(session_id, "user", message or IMAGE_TURN_PLACEHOLDER)
            await session_client.append_message(session_id, "assistant", safe)
        # No product cards for a rolled-back reply, and last_shown is left
        # untouched so a card set from the discarded text can't become a referent.
        log.info("stream: turn done sid=%s (route=%s, OUTPUT BLOCKED)", sid, route)
        if trace:
            trace.set_response(safe)
            trace.action(f"safety(output) BLOCK categories={out_verdict.categories} -> rollback")
            trace.set_timing(timings.summary())
            trace.emit()
        yield f"event: done\ndata: {json.dumps({'response': safe})}\n\n"
        return

    # Cards are emitted AFTER the reply and filtered to what it referenced,
    # so the strip can't contradict the text. The responder still saw the
    # full candidate set above for grounding.
    shown = select_cited_products(full_response, products) if products else []
    if shown:
        yield f"event: products\ndata: {json.dumps({'products': shown})}\n\n"

    # Update conversational state: a search (or a successful bundle solve)
    # sets last_shown (and clears any pending question); a chat turn, or a
    # bundle dead-end reply (already returned above), leaves it as-is.
    if route == "product_search" or (route == "bundle" and is_bundle):
        convo["last_shown"] = [slim_product(p) for p in shown]
        convo["pending"] = None

    with timings.step("persist"):
        await session_client.append_message(session_id, "user", message or IMAGE_TURN_PLACEHOLDER)
        await session_client.append_message(session_id, "assistant", full_response)
    with timings.step("persist_state"):
        await save_convo(session_id, convo)

    log.info(
        "stream: turn done sid=%s (route=%s, hits=%d, cards=%d, resp_len=%d)",
        sid,
        route,
        0 if products is None else len(products),
        len(shown),
        len(full_response),
    )
    # Always-on, content-free latency breakdown for bottleneck analysis.
    log.info("timing sid=%s %s", sid, timings.summary())

    if trace:
        trace.set_response(full_response)
        trace.action(f"cards shown: {len(shown)} of {0 if products is None else len(products)}")
        trace.set_timing(timings.summary())
        trace.emit()

    yield f"event: done\ndata: {json.dumps({'response': full_response})}\n\n"
