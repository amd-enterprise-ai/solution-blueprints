# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Bundle turn engine for assistant-server: budget-aware, multi-item outfit
assembly ("put together a look for $150").

Once router_node classifies route == "bundle", run_bundle_turn below runs:

  1. parse    -- turn the message (+ recent history) into
                 {budget, profile_key, more_variants, cart_basis} via
                 bundle.intent.parse_bundle_intent, or match it against a
                 SPECIFIC named item (an anchor, or an edit to the existing
                 look) via bundle.matching.
  2. decide what's locked -- what the solver must keep, and what its cost
                 against the stated budget is:
                   * an explicit ANCHOR (one or more named items) is locked
                     NARROWLY -- just those items, not the rest of the cart.
                   * otherwise, if the cart has anything in it AND no anchor
                     was named, the customer is asked ONCE (cart_basis) which
                     they want: build around what's already in the cart
                     (locks the WHOLE cart -- a budget request tops up the
                     cart rather than replacing it) or a fresh look that
                     ignores it (locks nothing). An empty cart never asks --
                     there's nothing to choose between.
                   * Whatever is locked, its cost (cart line total if
                     already in the cart, catalog price if only shown/
                     focused) is what's already committed toward the look --
                     see bundle.matching._locked_cost. Whenever that cost is
                     nonzero, the customer is asked ONCE (budget_scope)
                     whether the stated budget is on top of it or the
                     ceiling for the whole look including it, unless their
                     own wording already answered that.
  3. solve    -- ONE deterministic HTTP call to product-search's
                 POST /bundle/solve, given the whole-look budget ceiling
                 (the stated budget as-is, or stated-budget-plus-locked-cost
                 when budget_scope says the budget was for the new pieces
                 alone). No LLM, no computation happens here or anywhere in
                 assistant-server -- this module only extracts parameters
                 and formats the result.
  4. reply    -- five possible outcomes:
                   - budget/occasion/cart_basis/budget_scope still unclear
                     -> ask a fixed clarifying question (no LLM).
                   - locked item(s) already at/over the whole-look budget,
                     or the solver found nothing that fits what's left -> a
                     fixed "can't help with that" reply (no LLM) -- same
                     phrasing for both dead ends.
                   - success -> return the bundle's NEW, NOT-YET-OWNED items
                     as `products` (an anchor that isn't in the cart yet IS
                     one of these -- it still needs to be added); anything
                     ALREADY in the cart is reported separately as
                     `owned_in_look` so the responder can say "you already
                     have X" instead of silently dropping it with no
                     explanation. The graph's existing responder_node then
                     writes the customer-facing text exactly the way it
                     already does for a product_search hit. This module
                     never generates descriptive text for a found bundle --
                     only for the dead-end cases above, and those are fixed
                     strings, not LLM output.

"any other options?" reuses convo.last_shown (the same field product_search
already maintains) as the exclude set for the next solve. A clarifying
question (missing budget, occasion, cart_basis, and/or budget_scope) sets a
short-lived convo["pending"] (kind="bundle_clarify", see PENDING_KIND below)
-- mirroring cart/ops.py's own pending mechanism -- so a one-word answer
like "office" or "$150" is forced back to this route on the next turn
instead of being misclassified as an ordinary product_search query, and so
it can fill in whichever field the customer already gave without re-asking
for it. An explicit anchor also persists across this same round-trip
(pending["anchor_skus"]), so "with this shirt" mentioned before the budget
is known still applies once it is. Pending is cleared the moment everything
needed is known, whatever the outcome.

Once a look exists (convo["last_bundle"]), every kind of follow-up that
grows or edits it is handled BEFORE any of the above -- in this order:
(1) growing the look by one piece, either a generic unnamed one
(fast_parse_augment's "add another thing") or a specifically-named accessory
(bundle.matching._match_augment_target resolving "add sunglasses" to which
accessory slot to fill), both feeding bundle.edit.run_bundle_augment_turn;
(2) bringing back one specific piece the customer already dropped from THIS
look earlier in the conversation (bundle.matching._match_restore_target
matching the message against convo["last_bundle"]["dropped_items"]), feeding
bundle.edit.run_bundle_restore_turn -- checked BEFORE case (1)'s named-
accessory match, since a name that matches something just dropped is a much
higher-confidence signal than a generic accessory-category guess, and would
otherwise either be silently declined (a dropped CORE item, e.g. a bikini,
has no accessory slot to resolve to) or resolved as an unconstrained NEW
pick that ignores the specific piece being asked for (a dropped ACCESSORY,
e.g. sunglasses, whose exact SKU is still sitting in `dropped_skus`,
permanently excluded, unless this override runs first); (3) a message naming
one specific EXISTING piece, resolved by bundle.matching.
_match_look_edit_target into "replace" (swap that piece for a different one,
bundle.edit.run_bundle_replace_turn) or "drop" (remove it entirely, nothing
put in its place, bundle.edit.run_bundle_drop_turn) -- e.g. "the blouse
isn't my style" vs. "we don't need the sarong, we already have a dress";
(4) a bare budget change with nothing else named ("increase the budget to
350"), which also grows the look via run_bundle_augment_turn rather than
falling through to the fresh-build flow below and silently discarding it --
resuming convo["last_bundle"]["pending_augment_slot"] if case (1) previously
declined a named accessory for not fitting the OLD budget (bundle.edit.
_remember_pending_slot), otherwise unconstrained like case (1)'s generic
phrasing. Case (4) only, unlike (1)-(3), also requires no OPEN
convo["pending"] bundle_clarify (a bare number while one is outstanding is
that clarify's own still-missing budget answer for whatever NEW,
independent look started it, not an instruction to regrow THIS look) and
requires the message to imply the SAME occasion as the stored look --
intent's own profile_key, when it resolves to something other than what's
already stored, means the customer named a DIFFERENT occasion, so a bare
number alone doesn't distinguish "raise the budget of THIS look" from
"here's the budget for the fresh one I just asked for" (see run_bundle_
turn's own comment at that check for the full reasoning). The growing/
restore checks run BEFORE the edit check on purpose:
_match_look_edit_target can misread a message combining a budget change (or
naming a dropped piece) with an unrecognised named item as a "replace" for
something not shown, so growing/restoring gets first refusal. Replace, drop,
and restore all persist into the NEW convo["last_bundle"], so a later budget
change or "any other options?" respects the edit instead of silently
regenerating the dropped/replaced piece back in.
"""

import logging

import as_session_client as session_client
from as_product_client import solve_bundle

from .edit import run_bundle_augment_turn, run_bundle_drop_turn, run_bundle_replace_turn, run_bundle_restore_turn
from .intent import (
    _message_states_a_number,
    fast_parse_augment,
    fast_parse_budget_only,
    fast_parse_drop_verb,
    parse_bundle_intent,
)
from .matching import (
    _anchor_candidates,
    _locked_cost,
    _match_anchor_items,
    _match_augment_target,
    _match_look_edit_target,
    _match_restore_target,
    _resolve_shown_by_name,
    _shown_bundle_items,
    _slim_bundle_items,
)
from .replies import BundleTurn, budget_scope_clarify_text, clarify_text, not_shown_edit_text, over_or_no_match_text

log = logging.getLogger("assistant-server")

# Marks convo["pending"] while a clarifying question (budget and/or occasion)
# is outstanding. graph.router.route_with_pending forces the NEXT turn back to
# the "bundle" route when this is set, because a one-word answer like
# "office" or "$150" is lexically indistinguishable from an ordinary
# product_search query to the router.
PENDING_KIND = "bundle_clarify"


async def run_bundle_turn(
    session_id: str,
    message: str,
    history: list[dict],
    convo: dict,
    trace=None,
    timings=None,
) -> BundleTurn:
    """Handle one bundle-route turn end to end. Shared by the graph's
    bundle_node and (if/when a streaming variant is added) the SSE path --
    mirrors how cart.turn.run_cart_turn is the single implementation for both."""
    from as_trace import NO_TIMINGS  # local import avoids an import cycle

    timings = timings or NO_TIMINGS
    convo = dict(convo or {})
    pending = convo.get("pending")
    prior: dict = pending if isinstance(pending, dict) and pending.get("kind") == PENDING_KIND else {}
    last_bundle = convo.get("last_bundle") if isinstance(convo.get("last_bundle"), dict) else None

    # parse_bundle_intent's own LLM call is deliberately history-aware, so a
    # bare one-word reply ("office", "$150") resolves against OUR OWN
    # clarifying question -- but that's only a sound thing to read while an
    # actual clarify round-trip for THIS request is still open (`prior`
    # non-empty). A prior, already-completed look leaves convo["last_bundle"]
    # set long after its own clarify exchange is over (convo["pending"] is
    # cleared the moment a solve succeeds -- see below), so once one look is
    # done and nothing is currently pending, `history` is a DIFFERENT,
    # already-resolved look's budget/occasion -- recent-history the model
    # can otherwise backfill into what the customer means as an unrelated
    # NEW request (e.g. "find an outfit for spring" silently inheriting an
    # earlier "$200 garden party" from a few turns back instead of asking
    # again). Emptied here in exactly that situation so the next request is
    # judged only on its own words; a genuinely first bundle request this
    # session (last_bundle is None) is unaffected, and a reply still
    # resolving an open clarify (prior non-empty) keeps real history, same
    # as before.
    intent_history = history if (prior or not last_bundle) else []
    with timings.step("bundle_parse"):
        intent = await parse_bundle_intent(message, intent_history)
    if trace:
        trace.action(f"bundle intent: {intent}")

    # Once a look exists (convo["last_bundle"]), every kind of follow-up that
    # grows or edits it is checked before the clarify/anchor logic below --
    # the budget and occasion are already known from the look itself, and
    # re-asking for them (or silently rebuilding from scratch) would be
    # wrong. See each branch below for what it catches.
    if last_bundle:
        # NEW budget for THIS turn, from THIS message only -- shared by
        # every augment branch below. Deliberately NOT just intent["budget"]:
        # parse_bundle_intent is LLM-driven and history-aware, so it
        # backfills a budget from earlier turns even when THIS message
        # restates nothing, which is right for an ordinary fresh build but
        # wrong for "did THIS message actually change the budget" -- gating
        # on _message_states_a_number (bundle.intent) keeps that from
        # silently reusing a stale figure. Once gated, intent["budget"] IS
        # trusted over a hand-written pattern, since it understands "increase
        # to 700" (no "$", no "budget" word even) as correctly as "$700".
        new_budget = intent.get("budget") if _message_states_a_number(message) else None

        # "add another thing" / "add one more item" -- grow the EXISTING
        # look with a generic, unnamed piece. Cheap fixed-vocabulary check,
        # so it's tried before any LLM call; falls through if it doesn't
        # match (e.g. this is actually the first bundle request and just
        # happens to contain the word "another").
        if fast_parse_augment(message):
            return await run_bundle_augment_turn(session_id, convo, new_budget=new_budget, trace=trace, timings=timings)

        # "add the bikini back" / "add a bikini" (right after dropping the
        # only one) -- bring back a SPECIFIC piece the customer already
        # removed from THIS look, as distinct from _match_augment_target's
        # job just below (a genuinely NEW accessory the look never had).
        # Checked BEFORE augment-match for the same "more specific case gets
        # first refusal" reason augment-match itself is checked before
        # edit-match below: naming something that was JUST dropped is a much
        # higher-confidence signal than a generic accessory-category guess,
        # and augment-match would otherwise treat a dropped ACCESSORY's name
        # ("add sunglasses") as a request for an unconstrained NEW pick --
        # convo["last_bundle"]["dropped_skus"] still excludes the exact pair
        # that was dropped, so the customer could get back a different pair
        # instead of what they actually asked to restore. A dropped CORE
        # item (a bikini, a dress) has no path back at all without this
        # step: _match_augment_target only resolves accessory-slot
        # vocabulary, so it leaves a core item's slot null and the message
        # would otherwise fall through to edit-match below, which only knows
        # about items currently SHOWN and misreads "add a bikini" as a
        # "replace" request for something it can't find.
        dropped_items = last_bundle.get("dropped_items") or []
        if dropped_items:
            with timings.step("bundle_restore_match"):
                restore_sku = await _match_restore_target(message, dropped_items, history)
            if restore_sku:
                if trace:
                    trace.action(f"bundle: restore-match -> {restore_sku}")
                return await run_bundle_restore_turn(
                    session_id, restore_sku, convo, new_budget=new_budget, trace=trace, timings=timings
                )

        # "add sunglasses" / "throw in a necklace" -- growing the look with a
        # SPECIFIC, named accessory. fast_parse_augment above only catches
        # the generic-placeholder phrasing, by design (see its docstring) --
        # a real product name has no fixed vocabulary to match, and also
        # needs resolving to WHICH accessory slot the solver should fill, so
        # this is an LLM call against the message itself
        # (bundle.matching._match_augment_target).
        #
        # Checked BEFORE the swap/drop match below (an earlier version of
        # this code had it after): _match_look_edit_target's own prompt can
        # misread a message that combines a budget change with a named item
        # it doesn't recognise ("increase the budget to 300 and add
        # sunglasses") as a REPLACE request for something not currently
        # shown, and short-circuits with a decline before augment-match ever
        # got a chance to run. Giving augment-match first refusal avoids that
        # collision; its own negative examples already correctly reject
        # genuine swap/drop wording, so it doesn't need edit-match's help to
        # defer when it isn't the right match.
        augment_slot = None
        if not fast_parse_budget_only(message):
            with timings.step("bundle_augment_match"):
                augment_slot = await _match_augment_target(message, history)
        if augment_slot:
            if trace:
                trace.action(f"bundle: augment-match -> slot={augment_slot}")
            return await run_bundle_augment_turn(
                session_id, convo, new_budget=new_budget, required_slot=augment_slot, trace=trace, timings=timings
            )

        # "Change the shoes for something else" / "the blouse isn't my style"
        # -- swap ONE existing piece of the look, not a fresh budget/occasion
        # request. OR "we don't need the sarong, we already have a dress" --
        # DROP one existing piece entirely, nothing put in its place.
        # Resolving WHICH piece, and whether it's a swap or a drop, isn't a
        # fixed phrasing/vocabulary question the way augment's checks above
        # are, so it goes through ONE LLM call against the look's own
        # contents (bundle.matching._match_look_edit_target) rather than a
        # word list.
        #
        # Deliberately NOT gated on intent.get("more_variants"): that flag
        # comes from parse_bundle_intent's own LLM call, whose prompt has no
        # concept of "swap/drop one specific piece" -- it only knows "a
        # DIFFERENT set of options than whatever was shown".
        # _match_look_edit_target has the look's actual contents in front of
        # it and a prompt written specifically for this distinction, so it --
        # not more_variants -- is what decides swap vs. drop vs. "show me
        # something else entirely".
        #
        # A drop is NOT just "replace with nothing": run_bundle_drop_turn
        # passes core_delta=0 explicitly so the solver never backfills the
        # freed slot (replace's core_delta=1-for-core-items is the opposite
        # intent -- it WANTS a substitute).
        #
        # Matched against _shown_bundle_items (what's actually in view right
        # now), not the full look: a piece the responder didn't cite last
        # turn never got a card either (graph.responder.select_cited_
        # products), so the customer couldn't have seen it to ask for it.
        # Empty shown-list (e.g. an unrelated search happened since the look
        # was built and last_shown no longer overlaps with it) skips the
        # check entirely -- same "nothing to match against" shape as the
        # augment checks above.
        shown_items = _shown_bundle_items(convo, last_bundle)
        if shown_items:
            with timings.step("bundle_edit_match"):
                edit_action, edit_sku = await _match_look_edit_target(message, shown_items, history)
            if edit_action == "replace":
                if edit_sku:
                    if trace:
                        trace.action(f"bundle: replace-match -> {edit_sku}")
                    return await run_bundle_replace_turn(session_id, edit_sku, convo, trace=trace, timings=timings)
                if trace:
                    trace.action("bundle: replace-match -> not among shown items")
                return BundleTurn(response=not_shown_edit_text("swap", shown_items), products=[], convo=convo)
            if edit_action == "drop":
                if edit_sku:
                    if trace:
                        trace.action(f"bundle: drop-match -> {edit_sku}")
                    return await run_bundle_drop_turn(session_id, edit_sku, convo, trace=trace, timings=timings)
                if trace:
                    trace.action("bundle: drop-match -> not among shown items")
                return BundleTurn(response=not_shown_edit_text("remove", shown_items), products=[], convo=convo)

            # A drop verb ("remove the trench coat") must never fall through to
            # the fresh-build clarify below: edit-match returning "none" (or
            # unparseable output) for it is an LLM miss, not "this isn't an
            # edit". Resolved deterministically against the shown items'
            # title/category instead. Skipped when the message also states a
            # number -- "remove X and raise the budget to 300" is a combined
            # request the budget branch below owns.
            if fast_parse_drop_verb(message) and not _message_states_a_number(message):
                named = _resolve_shown_by_name(message, shown_items)
                if len(named) == 1:
                    if trace:
                        trace.action(f"bundle: drop-verb fallback -> {named[0]['id']}")
                    return await run_bundle_drop_turn(session_id, named[0]["id"], convo, trace=trace, timings=timings)
                if trace:
                    trace.action("bundle: drop-verb fallback -> not among shown items")
                return BundleTurn(response=not_shown_edit_text("remove", shown_items), products=[], convo=convo)

        # A bare budget change with nothing else named ("increase the budget
        # to 350") -- grow the SAME existing look at the new budget instead
        # of falling through to the clarify/anchor/cart_basis flow below,
        # which never looks at convo["last_bundle"] at all (bundle never
        # mutates the cart -- see this module's docstring -- so cart_basis is
        # never "cart" here) and would otherwise silently discard the look
        # for an unrelated fresh rebuild at the new number. Only fires when
        # this message states an actual NEW figure different from what's
        # already stored; an unrelated follow-up ("any other options?", a
        # plain question) states no number and correctly falls through
        # instead.
        #
        # Also requires no OPEN bundle_clarify (`prior` empty): a currently
        # pending clarify can only have been raised by the fresh-build flow
        # further down (the only two places that set it), so a bare number
        # while one is open is that flow's OWN still-missing budget answer,
        # for whatever NEW request started it -- not an instruction to grow
        # THIS (possibly different, older) look. Without this, a bare "$150"
        # meant to finish an in-progress NEW look's clarify would instead
        # silently regrow the OLD look to $150, leaving the new request's
        # own clarify dangling and never actually answered.
        #
        # And requires the message to actually BE bare, which the number
        # check alone does not verify: "find outfit for party, budget 320"
        # states a number too, but also names a DIFFERENT occasion --
        # growing the OLD look (say, the office one) to that number is wrong
        # even though it differs from its stored budget, and can fail
        # outright when the old look already costs more than the new
        # figure, which has nothing to do with whether a fresh garden_party
        # look fits it. Compared via profile_key rather than a new-look
        # keyword check on purpose: a keyword check ("outfit"/"look") would
        # also misfire on an ordinary same-look budget bump that happens to
        # NAME the look ("raise the budget for this office look to 600"),
        # which is exactly case (4)'s own intended use. profile_key isn't
        # fooled by that -- it only differs when the occasion itself does,
        # via parse_bundle_intent's own semantic judgement (see its
        # docstring), and intent.get("profile_key") is None (unstated) far
        # more often than it's wrong, so unstated is treated as "same" and
        # only an EXPLICIT different occasion excludes this branch.
        #
        # required_slot resumes convo["last_bundle"]["pending_augment_slot"]
        # -- set by bundle.edit._remember_pending_slot the last time an
        # augment for a specifically-named accessory didn't fit the OLD
        # budget (e.g. "add sunglasses" declined for $200) -- so raising the
        # budget with no item named still finishes that same request instead
        # of falling back to "add whatever fits", which could pick a
        # different accessory and silently drop what the customer actually
        # asked for. None when nothing was ever pending, same unconstrained
        # behavior as the generic fast_parse_augment case above.
        same_occasion = intent.get("profile_key") in (None, last_bundle.get("profile_key"))
        if new_budget is not None and new_budget != last_bundle.get("budget") and not prior and same_occasion:
            pending_slot = last_bundle.get("pending_augment_slot")
            if trace:
                trace.action(
                    f"bundle: budget-only continuation -> augment at new budget={new_budget:.2f}"
                    + (f" (resuming pending slot={pending_slot})" if pending_slot else "")
                )
            return await run_bundle_augment_turn(
                session_id, convo, new_budget=new_budget, required_slot=pending_slot, trace=trace, timings=timings
            )

    # Cart fetched here (once, reused below), since anchor detection and the
    # needs_cart_basis check both need it and either can apply even on a
    # turn that's still missing budget/occasion (e.g. the very first "create
    # an outfit with this linen shirt", before any budget is known).
    with timings.step("bundle_cart"):
        cart = await session_client.get_cart(session_id)
    cart_items = cart.get("items") or []
    cart_sku_set = {it["sku"] for it in cart_items if it.get("sku")}
    candidates = _anchor_candidates(convo, cart_items)

    # "Create an outfit with this linen shirt" -- a SPECIFIC named item to
    # build the look around, as distinct from the generic cart_basis
    # cart-vs-fresh choice below (naming one piece IS the answer to that
    # question, just narrower: base it on THIS, not "my whole cart"). Runs
    # on every non-augment/replace bundle turn while there's anything to
    # match against, so a late mention ("$300, using the shirt I added")
    # still resolves; carries forward across a clarify round-trip via
    # prior.get("anchor_skus"), same pattern as budget/profile_key above.
    anchor_skus: list[str] = list(prior.get("anchor_skus") or [])
    if candidates:
        with timings.step("bundle_anchor_match"):
            newly_matched = await _match_anchor_items(message, list(candidates.values()), cart_sku_set, history)
        if newly_matched:
            anchor_skus = sorted(set(anchor_skus) | set(newly_matched))
            if trace:
                trace.action(f"bundle: anchor match -> {anchor_skus}")

    # A one-word reply to "what's your budget?" ("office", "$150") often
    # carries only ONE of the two fields -- fall back to whatever was already
    # captured earlier in this same clarification exchange (see PENDING_KIND)
    # rather than re-asking for something the customer already told us.
    budget = intent.get("budget")
    if budget is None:
        budget = prior.get("budget")
    profile_key = intent.get("profile_key")
    if profile_key is None:
        profile_key = prior.get("profile_key")

    # cart_basis is the customer's explicit choice for a NON-anchored build:
    # base the look on what's already in the cart, or ignore the cart
    # entirely. Only relevant (and only asked about) when the cart actually
    # has something in it AND the customer hasn't already narrowed this via
    # an explicit anchor -- naming "this shirt" already answers a more
    # specific version of the same question, so asking the generic one too
    # would be redundant. An EMPTY cart never asks anything here (nothing to
    # choose between).
    cart_basis = intent.get("cart_basis") if intent.get("cart_basis") in ("cart", "fresh") else prior.get("cart_basis")
    needs_cart_basis = bool(cart_items) and not anchor_skus and cart_basis not in ("cart", "fresh")

    # Whether a stated budget covers the new pieces alone or the whole look
    # including whatever's already owned -- see the module docstring's
    # budget_scope paragraph. Carried across a clarify round-trip the same
    # way budget/profile_key/cart_basis are.
    budget_scope = intent.get("budget_scope") if intent.get("budget_scope") in ("additional", "total") else None
    if budget_scope is None:
        budget_scope = prior.get("budget_scope")

    if budget is None or profile_key is None or needs_cart_basis:
        text = clarify_text(budget is None, profile_key is None, needs_cart_basis)
        if trace:
            trace.action(
                f"bundle: clarify (budget={budget}, profile_key={profile_key}, "
                f"cart_basis={cart_basis}, needs_cart_basis={needs_cart_basis}, anchor_skus={anchor_skus})"
            )
        convo["pending"] = {
            "kind": PENDING_KIND,
            "budget": budget,
            "profile_key": profile_key,
            "cart_basis": cart_basis,
            "anchor_skus": anchor_skus,
            "budget_scope": budget_scope,
        }
        return BundleTurn(response=text, products=[], convo=convo)

    # What's forced into the solve: an explicit anchor is taken literally and
    # NARROWLY -- naming "this shirt" means base it on THAT shirt, not
    # silently drag in everything else sitting in the cart too. cart_basis=
    # "cart" locks the whole cart for when nothing specific was named.
    # Otherwise (cart_basis="fresh", or the cart was empty from the start)
    # nothing is locked at all.
    if anchor_skus:
        locked = sorted(set(anchor_skus))
    elif cart_basis == "cart":
        locked = sorted(cart_sku_set)
    else:
        locked = []
    subtotal = _locked_cost(locked, candidates, cart_sku_set)

    # A nonzero locked cost means "$300" could mean $300 for the new pieces
    # on top of what's already owned, or $300 for the whole look including
    # it -- ask once, unless the customer's own wording already resolved it.
    # Nothing to ask when nothing is locked (a fresh look, or an empty
    # cart): either scope means the same number there.
    if subtotal > 0 and budget_scope not in ("additional", "total"):
        if trace:
            trace.action(f"bundle: budget_scope unclear (locked cost {subtotal:.2f} against budget {budget:.2f})")
        convo["pending"] = {
            "kind": PENDING_KIND,
            "budget": budget,
            "profile_key": profile_key,
            "cart_basis": cart_basis,
            "anchor_skus": anchor_skus,
            "budget_scope": None,
        }
        return BundleTurn(response=budget_scope_clarify_text(budget, subtotal), products=[], convo=convo)

    # Everything resolved (possibly across turns) -- the clarification
    # exchange, if any, is over; don't leave a stale pending behind.
    convo["pending"] = None

    # The solver's `budget`/`total` ceiling (see ps_bundle_solver.solve()'s
    # docstring) always covers the WHOLE look, locked items included. When
    # the customer's budget was for the new pieces alone, the equivalent
    # whole-look ceiling is what's already committed (`subtotal`) plus that
    # budget.
    total_budget = budget + subtotal if budget_scope == "additional" else budget
    if subtotal >= total_budget:
        log.info("bundle: locked item(s) cost %.2f already >= budget %.2f -- nothing to add", subtotal, total_budget)
        if trace:
            trace.action(f"bundle: locked cost {subtotal:.2f} already >= budget {total_budget:.2f}")
        return BundleTurn(response=over_or_no_match_text(), products=[], convo=convo)

    # "Any other options?" -- exclude everything the previous bundle turn
    # showed, so the customer doesn't see the same set twice. Reuses
    # convo.last_shown, the same field product_search already maintains.
    excluded = [p["id"] for p in (convo.get("last_shown") or []) if p.get("id")] if intent.get("more_variants") else []

    with timings.step("bundle_solve"):
        bundles = await solve_bundle(
            profile_key=profile_key,
            budget=total_budget,
            locked=locked,
            excluded=excluded,
        )

    new_items = []
    owned_items = []
    if bundles:
        top = bundles[0]
        locked_set = set(locked)
        # Owned (already paid for, in the cart) is a NARROWER set than
        # locked now that an anchor can be locked without being owned --
        # only owned items get hidden from what's presented as "to add";
        # a locked-but-not-owned anchor is shown like any other new piece,
        # since the customer hasn't actually added it yet (see BundleTurn
        # .owned_in_look's docstring for how the responder uses the split).
        owned_set = locked_set & cart_sku_set
        new_items = [item for item in top["items"] if item.get("id") not in owned_set]
        owned_items = [item for item in top["items"] if item.get("id") in owned_set]

    if not new_items:
        log.info(
            "bundle: no usable result profile=%s budget=%.2f locked=%d excluded=%d",
            profile_key,
            total_budget,
            len(locked),
            len(excluded),
        )
        if trace:
            trace.action(f"bundle: no solution profile={profile_key} budget={total_budget:.2f}")
        return BundleTurn(response=over_or_no_match_text(), products=[], convo=convo)

    log.info(
        "bundle: profile=%s budget=%.2f locked=%d(owned=%d) excluded=%d -> %d new item(s), bundle_total=%.2f",
        profile_key,
        total_budget,
        len(locked),
        len(owned_items),
        len(excluded),
        len(new_items),
        bundles[0]["total"],
    )
    if trace:
        trace.action(f"bundle: {len(new_items)} new item(s) added to the {profile_key} look")
    # top["items"] is the FULL look the solver returned (locked items
    # included, not just the new ones) -- read by run_bundle_replace_turn
    # (via "skus") and by _match_look_edit_target (via "items", the same list
    # slimmed to id/title/category). Stores the resolved whole-look ceiling
    # (`total_budget`), since a later replace/augment/drop re-solves against
    # this as a whole-look ceiling too.
    convo["last_bundle"] = {
        "profile_key": profile_key,
        "budget": total_budget,
        "skus": [item["id"] for item in bundles[0]["items"] if item.get("id")],
        "items": _slim_bundle_items(bundles[0]["items"]),
        # SKUs the customer has explicitly dropped from THIS look -- empty
        # on a fresh build; bundle.edit's replace/drop/augment/restore turns
        # carry this forward and fold it into every subsequent solve's
        # `excluded`. dropped_items is the matching id/title/category detail
        # (see bundle.edit's module docstring) that lets a later "add it
        # back" (bundle.matching._match_restore_target) find what to undo.
        "dropped_skus": [],
        "dropped_items": [],
    }
    return BundleTurn(
        response="",
        products=new_items,
        convo=convo,
        total=bundles[0]["total"],
        owned_in_look=_slim_bundle_items(owned_items),
    )
