# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Follow-up operations on an already-built look (convo["last_bundle"]):

  * run_bundle_replace_turn  -- swap ONE piece for a different one.
  * run_bundle_drop_turn     -- remove ONE piece entirely, nothing put back.
  * run_bundle_augment_turn  -- add ONE more piece on top of the look.
  * run_bundle_restore_turn  -- bring ONE previously-dropped piece back.

Each calls the solver directly with the right `locked`/`excluded`/
`core_delta` parameters for the piece already identified by the caller; none
of these re-run bundle.intent.parse_bundle_intent or the anchor/edit-match
steps. /bundle/solve's `locked` ("must include these") and `excluded`
("never offer these") params express "keep the rest of the look, don't
re-offer the item being touched" -- the same mechanism
bundle.turn.run_bundle_turn uses for "add a look on top of what's in the
cart", just with different `locked` sets.

`dropped_skus` (persisted on convo["last_bundle"]) is a permanent exclusion
list folded into every solve call here -- once something is dropped, it
never comes back UNINVITED. `dropped_items` (id/title/category, the same
slim shape as `items`) is the detail run_bundle_drop_turn records alongside
it so a LATER, EXPLICIT request naming that same piece again
(bundle.matching._match_restore_target) can still find it and override the
exclusion on purpose -- see run_bundle_restore_turn below. Only
run_bundle_drop_turn adds to `dropped_items`; run_bundle_replace_turn's
old_sku is deliberately NOT added to it (a replace's outgoing piece isn't
what this module's callers currently let the customer ask back for), so
`dropped_items` only ever grows on an explicit drop.
"""

import logging
from typing import Optional

import as_product_client as product_client
import as_session_client as session_client

from .intent import _profiles
from .matching import _slim_bundle_items
from .replies import (
    BundleTurn,
    augment_budget_ceiling_text,
    augment_slot_unavailable_text,
    cant_drop_text,
    cant_restore_text,
    ordinal,
    over_or_no_match_text,
)

log = logging.getLogger("assistant-server")


async def run_bundle_replace_turn(
    session_id: str,
    old_sku: str,
    convo: dict,
    trace=None,
    timings=None,
) -> BundleTurn:
    """Swap one piece of the current look for a different one, keeping
    everything else. Assumes `old_sku` is already part of
    convo["last_bundle"].

    `max_additions=1` paired with `open_slots_from=[old_sku]` on the solve
    call below is what makes this a single-slot swap rather than either a
    no-op removal or an unrelated pickup: when old_sku is a CORE item, the
    core enumeration (via `exact_core`/`core_delta`) already picks its
    replacement, and old_sku's own slot never matches an accessory anyway,
    so nothing further gets added. When old_sku is an ACCESSORY, this is
    what lets the greedy step put a genuine replacement into that one
    now-open slot -- capped to exactly that slot, so it can't also reach
    into a different slot some earlier, unrelated drop left open."""
    from as_trace import NO_TIMINGS  # local import avoids an import cycle, mirrors bundle/turn.py

    timings = timings or NO_TIMINGS
    convo = dict(convo or {})
    last_bundle = convo.get("last_bundle") if isinstance(convo.get("last_bundle"), dict) else None

    # old_sku must be part of last_bundle; convo state could be stale.
    if not last_bundle or old_sku not in (last_bundle.get("skus") or []):
        log.warning("bundle: replace called for sku=%s not in last_bundle; nothing to regenerate", old_sku)
        return BundleTurn(response=over_or_no_match_text(), products=[], convo=convo)

    profile_key = last_bundle["profile_key"]
    budget = last_bundle["budget"]
    kept_skus = [s for s in last_bundle["skus"] if s != old_sku]
    dropped_skus = list(last_bundle.get("dropped_skus") or [])
    dropped_items = list(last_bundle.get("dropped_items") or [])

    with timings.step("bundle_cart"):
        cart = await session_client.get_cart(session_id)
    cart_skus = [it["sku"] for it in (cart.get("items") or [])]
    # Union of kept look items and cart items -- everything the solver must keep.
    locked = sorted(set(kept_skus) | set(cart_skus))

    with timings.step("bundle_solve"):
        # core_delta omitted: ps_bundle_solver.solve() derives it from
        # `excluded`'s slot composition (1 if old_sku was a core item, 0 if
        # it was an accessory) -- see its docstring for details. dropped_skus
        # is folded in here too, so a piece the customer already dropped
        # earlier in this same look can't come back as ITS replacement.
        bundles = await product_client.solve_bundle(
            profile_key=profile_key,
            budget=budget,
            locked=locked,
            excluded=sorted({old_sku, *dropped_skus}),
            exact_core=True,
            max_additions=1,
            open_slots_from=[old_sku],
        )

    if not bundles:
        log.info(
            "bundle: replace found nothing profile=%s budget=%.2f old_sku=%s locked=%d",
            profile_key,
            budget,
            old_sku,
            len(locked),
        )
        if trace:
            trace.action(f"bundle: replace failed for {old_sku} -- no fit within budget={budget:.2f}")
        return BundleTurn(response=over_or_no_match_text(), products=[], convo=convo)

    top = bundles[0]
    new_skus = [item["id"] for item in top["items"] if item.get("id")]
    convo["last_bundle"] = {
        "profile_key": profile_key,
        "budget": budget,
        "skus": new_skus,
        "items": _slim_bundle_items(top["items"]),
        "dropped_skus": dropped_skus,
        "dropped_items": dropped_items,
    }

    # Don't repeat items already in the cart.
    owned = set(cart_skus)
    shown_items = [item for item in top["items"] if item.get("id") not in owned]

    log.info(
        "bundle: replace profile=%s budget=%.2f old_sku=%s -> look now %d piece(s), total=%.2f",
        profile_key,
        budget,
        old_sku,
        len(new_skus),
        top["total"],
    )
    if trace:
        trace.action(f"bundle: replaced {old_sku} -- look now {len(new_skus)} piece(s), total {top['total']:.2f}")
    return BundleTurn(response="", products=shown_items, convo=convo, total=top["total"])


async def run_bundle_drop_turn(
    session_id: str,
    drop_sku: str,
    convo: dict,
    trace=None,
    timings=None,
) -> BundleTurn:
    """Remove ONE piece of the current look entirely, without a
    replacement.

    Every other current piece of the look (core and accessory alike) is
    passed as `locked`, together with `core_delta=0` (a dropped CORE item's
    slot stays empty rather than being backfilled by a different core -- see
    ps_bundle_solver.solve()'s docstring, even for a profile whose core is
    normally a fixed shape like city_office: top+bottom+shoes) and
    `max_additions=0` (a dropped ACCESSORY item's slot stays empty too,
    instead of the solver's greedy step picking a different item for the
    now-open slot). `bypass_quality_floor=True` because `locked` plus
    `max_additions=0` already pins the result down to one specific answer --
    an explicit removal request should always succeed. bundle.replies.
    cant_drop_text is kept as a fallback for a genuinely unsolvable state
    (e.g. stale convo data referencing a SKU no longer in the catalog)."""
    from as_trace import NO_TIMINGS  # local import avoids an import cycle, mirrors bundle/turn.py

    timings = timings or NO_TIMINGS
    convo = dict(convo or {})
    last_bundle = convo.get("last_bundle") if isinstance(convo.get("last_bundle"), dict) else None

    # drop_sku must be part of last_bundle; convo state could be stale.
    if not last_bundle or drop_sku not in (last_bundle.get("skus") or []):
        log.warning("bundle: drop called for sku=%s not in last_bundle; nothing to regenerate", drop_sku)
        return BundleTurn(response=over_or_no_match_text(), products=[], convo=convo)

    profile_key = last_bundle["profile_key"]
    budget = last_bundle["budget"]
    kept_skus = [s for s in last_bundle["skus"] if s != drop_sku]
    dropped_skus = sorted({*(last_bundle.get("dropped_skus") or []), drop_sku})
    dropped_item = next((it for it in (last_bundle.get("items") or []) if it.get("id") == drop_sku), None)
    dropped_title = dropped_item.get("title") if dropped_item else None
    # Record enough detail (id/title/category) to match a LATER, explicit
    # "add it back" against this exact piece -- see bundle.matching.
    # _match_restore_target and run_bundle_restore_turn below. Dedupe by id
    # in case the same piece is somehow dropped twice across two turns.
    dropped_items = [it for it in (last_bundle.get("dropped_items") or []) if it.get("id") != drop_sku]
    if dropped_item is not None:
        dropped_items.append(dropped_item)

    with timings.step("bundle_cart"):
        cart = await session_client.get_cart(session_id)
    cart_skus = [it["sku"] for it in (cart.get("items") or [])]
    locked = sorted(set(kept_skus) | set(cart_skus))

    with timings.step("bundle_solve"):
        # max_additions=0 keeps the greedy accessory step from adding
        # anything into the slot the dropped item occupied. bypass_quality_
        # floor=True: `locked` (every OTHER piece of the look, core and
        # accessory alike) plus max_additions=0 already pins the result down
        # to exactly one possible answer, so there is nothing left for the
        # style-coherence floor to accept-or-reject between.
        bundles = await product_client.solve_bundle(
            profile_key=profile_key,
            budget=budget,
            locked=locked,
            excluded=dropped_skus,
            exact_core=True,
            core_delta=0,
            max_additions=0,
            bypass_quality_floor=True,
        )

    if not bundles:
        log.info(
            "bundle: drop found nothing profile=%s budget=%.2f drop_sku=%s locked=%d",
            profile_key,
            budget,
            drop_sku,
            len(locked),
        )
        if trace:
            trace.action(f"bundle: drop failed for {drop_sku} -- no valid solution")
        return BundleTurn(response=cant_drop_text(dropped_title), products=[], convo=convo)

    top = bundles[0]
    new_skus = [item["id"] for item in top["items"] if item.get("id")]
    convo["last_bundle"] = {
        "profile_key": profile_key,
        "budget": budget,
        "skus": new_skus,
        "items": _slim_bundle_items(top["items"]),
        "dropped_skus": dropped_skus,
        "dropped_items": dropped_items,
    }

    # Don't repeat items already in the cart.
    owned = set(cart_skus)
    shown_items = [item for item in top["items"] if item.get("id") not in owned]

    log.info(
        "bundle: drop profile=%s budget=%.2f drop_sku=%s -> look now %d piece(s), total=%.2f",
        profile_key,
        budget,
        drop_sku,
        len(new_skus),
        top["total"],
    )
    if trace:
        trace.action(f"bundle: dropped {drop_sku} -- look now {len(new_skus)} piece(s), total {top['total']:.2f}")
    return BundleTurn(response="", products=shown_items, convo=convo, total=top["total"])


# A named accessory (bundle.matching._match_augment_target resolved a slot)
# that didn't fit THIS turn's budget -- remembered on convo["last_bundle"] so
# a later bare budget change ("ok increase the budget to 350"), which names
# no item at all, still tries to fill that same slot instead of falling back
# to bundle.turn.run_bundle_turn's unconstrained "add whatever fits" (which
# could pick a completely different accessory and silently drop the
# customer's actual request). Cleared implicitly whenever a rebuild
# succeeds: every success path below replaces convo["last_bundle"] with a
# brand-new dict that only carries this key forward via this same helper, so
# a fulfilled or superseded request doesn't linger.
def _remember_pending_slot(convo: dict, last_bundle: dict, required_slot: Optional[str]) -> dict:
    if required_slot is None:
        return convo
    convo = dict(convo)
    convo["last_bundle"] = {**last_bundle, "pending_augment_slot": required_slot}
    return convo


async def run_bundle_augment_turn(
    session_id: str,
    convo: dict,
    new_budget: Optional[float] = None,
    required_slot: Optional[str] = None,
    trace=None,
    timings=None,
) -> BundleTurn:
    """Add one more piece to the current look, keeping everything already
    in it.

    `new_budget`, when given, overrides the budget stored in
    convo["last_bundle"] -- needed when the same message that asks to
    augment also states a new budget ("increase the budget to $300, add
    another thing").

    `required_slot`, when given (bundle.matching._match_augment_target
    resolved a specifically-named accessory, e.g. "add sunglasses" ->
    "eyewear"), restricts the solver to that one accessory slot instead of
    letting it pick whichever open slot scores highest. If the profile
    doesn't offer that slot at all (e.g. jewellery for beach_day), this
    declines up front with augment_slot_unavailable_text() -- no solve call,
    no budget-ceiling wording that would be misleading for a profile
    mismatch. If the slot IS offered but nothing in it fits the budget, the
    augment reads as a plain "nothing fit" miss below (see
    ps_bundle_solver.solve()'s docstring) -- and _remember_pending_slot
    stores `required_slot` on convo["last_bundle"] as "pending_augment_slot"
    before returning, so a later bare budget change with no item named
    (bundle.turn.run_bundle_turn's own "budget-only continuation" branch)
    still targets this same slot instead of falling back to the
    unconstrained behavior and possibly filling a different slot instead.
    None (the generic "add another thing" phrasing, with no specific item
    named) keeps that unconstrained behavior from the start.

    `locked` is set to the whole current look (+ cart) and `excluded` is
    whatever the customer has already explicitly dropped from THIS look
    (convo["last_bundle"]["dropped_skus"]), so the solver's core enumeration
    + greedy accessory step either fills one more open slot with something
    NEW within budget, or returns the same set of skus unchanged if nothing
    fits -- detected by comparing sku sets so an empty solver result and a
    "found the same look again" result log differently."""
    from as_trace import NO_TIMINGS  # local import avoids an import cycle, mirrors bundle/turn.py

    timings = timings or NO_TIMINGS
    convo = dict(convo or {})
    last_bundle = convo.get("last_bundle") if isinstance(convo.get("last_bundle"), dict) else None
    if not last_bundle:
        log.warning("bundle: augment called with no last_bundle in convo; nothing to grow")
        return BundleTurn(response=over_or_no_match_text(), products=[], convo=convo)

    profile_key = last_bundle["profile_key"]
    budget = new_budget if new_budget is not None else last_bundle["budget"]
    current_skus = set(last_bundle.get("skus") or [])
    dropped_skus = list(last_bundle.get("dropped_skus") or [])
    dropped_items = list(last_bundle.get("dropped_items") or [])

    # required_slot named but not part of THIS occasion profile at all (e.g.
    # jewellery for beach_day) -- never a budget question, no budget figure
    # would ever change the outcome, so this is checked BEFORE the solve
    # call and given its own reply rather than falling into
    # augment_budget_ceiling_text's "raise the budget" wording, which would
    # be actively misleading here. GET /bundle/profiles' accessory_slots
    # (cached via bundle.intent._profiles, same cache parse_bundle_intent
    # itself uses) is bundle_rules.md's own require/optional data, not a
    # hand-copied list -- see BundleProfile's docstring in ps_schemas.py.
    if required_slot is not None:
        profiles = await _profiles()
        profile = next((p for p in profiles if p.get("key") == profile_key), None)
        if profile is not None and required_slot not in (profile.get("accessory_slots") or []):
            log.info(
                "bundle: augment required_slot=%s not offered by profile=%s -- declining without a solve",
                required_slot,
                profile_key,
            )
            if trace:
                trace.action(f"bundle: augment -- {required_slot} isn't part of the {profile_key} profile")
            # A budget the same message stated ("raise the budget to 500 and
            # add sunglasses") still applies even though the accessory
            # doesn't -- otherwise the next "add another piece" would run
            # against the OLD figure and report the look as already at budget.
            budget_changed = new_budget is not None and new_budget != last_bundle.get("budget")
            if budget_changed:
                convo["last_bundle"] = {**last_bundle, "budget": new_budget}
                if trace:
                    trace.action(f"bundle: augment -- stored new budget={new_budget:.2f} despite the declined slot")
            return BundleTurn(
                response=augment_slot_unavailable_text(new_budget if budget_changed else None),
                products=[],
                convo=convo,
            )

    with timings.step("bundle_cart"):
        cart = await session_client.get_cart(session_id)
    cart_skus = [it["sku"] for it in (cart.get("items") or [])]
    locked = sorted(current_skus | set(cart_skus))

    with timings.step("bundle_solve"):
        bundles = await product_client.solve_bundle(
            profile_key=profile_key,
            budget=budget,
            locked=locked,
            excluded=dropped_skus,
            max_additions=1,
            exact_core=True,
            required_slot=required_slot,
        )

    next_ordinal = ordinal(len(current_skus) + 1)

    if not bundles:
        log.info(
            "bundle: augment found nothing profile=%s budget=%.2f locked=%d required_slot=%s",
            profile_key,
            budget,
            len(locked),
            required_slot,
        )
        if trace:
            trace.action(f"bundle: augment failed -- no fit within budget={budget:.2f}")
        return BundleTurn(
            response=augment_budget_ceiling_text(next_ordinal),
            products=[],
            convo=_remember_pending_slot(convo, last_bundle, required_slot),
        )

    top = bundles[0]
    new_sku_set = {item["id"] for item in top["items"] if item.get("id")}
    if new_sku_set <= current_skus:
        # Same look returned -- nothing new fit within budget (or, when
        # required_slot was set, that slot was forbidden by the profile or
        # nothing in it fit -- see run_bundle_augment_turn's docstring).
        log.info(
            "bundle: augment no-op profile=%s budget=%.2f required_slot=%s -- solver returned the same %d piece(s)",
            profile_key,
            budget,
            required_slot,
            len(current_skus),
        )
        if trace:
            trace.action(f"bundle: augment no-op -- budget={budget:.2f} already covers the whole look")
        return BundleTurn(
            response=augment_budget_ceiling_text(next_ordinal),
            products=[],
            convo=_remember_pending_slot(convo, last_bundle, required_slot),
        )

    new_skus = [item["id"] for item in top["items"] if item.get("id")]
    convo["last_bundle"] = {
        "profile_key": profile_key,
        "budget": budget,
        "skus": new_skus,
        "items": _slim_bundle_items(top["items"]),
        "dropped_skus": dropped_skus,
        "dropped_items": dropped_items,
    }
    owned = set(cart_skus)
    shown_items = [item for item in top["items"] if item.get("id") not in owned]

    log.info(
        "bundle: augment profile=%s budget=%.2f -> look now %d piece(s) (was %d), total=%.2f",
        profile_key,
        budget,
        len(new_skus),
        len(current_skus),
        top["total"],
    )
    if trace:
        trace.action(f"bundle: augment -- look now {len(new_skus)} piece(s), total {top['total']:.2f}")
    return BundleTurn(response="", products=shown_items, convo=convo, total=top["total"])


# "Add the bikini back" / "add a bikini" (right after dropping the only one)
# -- bring a SPECIFIC previously-dropped piece (bundle.matching.
# _match_restore_target matched it against convo["last_bundle"]
# ["dropped_items"]) back into the look, overriding the exclusion
# run_bundle_drop_turn put it under. Symmetric with run_bundle_drop_turn:
# `restore_sku` moves from `excluded` back into `locked`, forcing the
# solver's core enumeration (if it's a core item) or its locked-accessory
# handling (if it's an accessory) to include exactly that SKU, the same way
# any other locked item already works -- no special-casing needed for
# core vs. accessory, unlike replace/drop which differ between the two.
# `core_delta=0` is correct for either slot kind here: `locked` (kept_skus +
# restore_sku + cart) already contains the FULL core-slot subset the winning
# core must match exactly, whether restore_sku is itself core (now part of
# that subset) or accessory (irrelevant to core-slot filtering either way).
# `max_additions=0` + `bypass_quality_floor=True` mirror run_bundle_drop_
# turn's own rationale: `locked` plus zero new additions already pins the
# result down to one specific answer, so there's nothing left for the
# quality floor to accept-or-reject between.
async def run_bundle_restore_turn(
    session_id: str,
    restore_sku: str,
    convo: dict,
    new_budget: Optional[float] = None,
    trace=None,
    timings=None,
) -> BundleTurn:
    """Bring one previously-dropped piece of the look back in, keeping
    everything already in it. Assumes `restore_sku` is in
    convo["last_bundle"]["dropped_skus"].

    `new_budget`, when given, overrides the budget stored in
    convo["last_bundle"] -- same rationale as run_bundle_augment_turn's own
    parameter ("increase the budget to $300, add the bikini back" in one
    message)."""
    from as_trace import NO_TIMINGS  # local import avoids an import cycle, mirrors bundle/turn.py

    timings = timings or NO_TIMINGS
    convo = dict(convo or {})
    last_bundle = convo.get("last_bundle") if isinstance(convo.get("last_bundle"), dict) else None

    # restore_sku must be a piece THIS look actually dropped; convo state
    # could be stale.
    if not last_bundle or restore_sku not in (last_bundle.get("dropped_skus") or []):
        log.warning("bundle: restore called for sku=%s not in last_bundle's dropped_skus", restore_sku)
        return BundleTurn(response=over_or_no_match_text(), products=[], convo=convo)

    profile_key = last_bundle["profile_key"]
    budget = new_budget if new_budget is not None else last_bundle["budget"]
    kept_skus = list(last_bundle.get("skus") or [])
    dropped_skus = [s for s in (last_bundle.get("dropped_skus") or []) if s != restore_sku]
    dropped_items = [it for it in (last_bundle.get("dropped_items") or []) if it.get("id") != restore_sku]
    restore_title = next(
        (it.get("title") for it in (last_bundle.get("dropped_items") or []) if it.get("id") == restore_sku),
        None,
    )

    with timings.step("bundle_cart"):
        cart = await session_client.get_cart(session_id)
    cart_skus = [it["sku"] for it in (cart.get("items") or [])]
    locked = sorted(set(kept_skus) | set(cart_skus) | {restore_sku})

    with timings.step("bundle_solve"):
        bundles = await product_client.solve_bundle(
            profile_key=profile_key,
            budget=budget,
            locked=locked,
            excluded=dropped_skus,
            exact_core=True,
            core_delta=0,
            max_additions=0,
            bypass_quality_floor=True,
        )

    if not bundles:
        log.info(
            "bundle: restore found nothing profile=%s budget=%.2f restore_sku=%s locked=%d",
            profile_key,
            budget,
            restore_sku,
            len(locked),
        )
        if trace:
            trace.action(f"bundle: restore failed for {restore_sku} -- no fit within budget={budget:.2f}")
        return BundleTurn(response=cant_restore_text(restore_title), products=[], convo=convo)

    top = bundles[0]
    new_skus = [item["id"] for item in top["items"] if item.get("id")]
    convo["last_bundle"] = {
        "profile_key": profile_key,
        "budget": budget,
        "skus": new_skus,
        "items": _slim_bundle_items(top["items"]),
        "dropped_skus": dropped_skus,
        "dropped_items": dropped_items,
    }

    # Don't repeat items already in the cart.
    owned = set(cart_skus)
    shown_items = [item for item in top["items"] if item.get("id") not in owned]

    log.info(
        "bundle: restore profile=%s budget=%.2f restore_sku=%s -> look now %d piece(s), total=%.2f",
        profile_key,
        budget,
        restore_sku,
        len(new_skus),
        top["total"],
    )
    if trace:
        trace.action(f"bundle: restored {restore_sku} -- look now {len(new_skus)} piece(s), total {top['total']:.2f}")
    return BundleTurn(response="", products=shown_items, convo=convo, total=top["total"])
