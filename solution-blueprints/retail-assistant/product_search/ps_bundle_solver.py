# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Bundle solver: exact core enumeration + greedy marginal-gain
accessory augmentation + MMR-style top-k diversification.

Reads precomputed data from ps_bundle_data.py's in-memory cache.
No LLM, no network calls -- pure arithmetic over the cached catalog/pair
scores, so a call typically completes in single-digit to low hundreds of
milliseconds on a 100-SKU catalog.

Core combinations (top/bottom/footwear, one_piece/footwear, swim/footwear)
are enumerated exhaustively via itertools.product over the slot-filtered
candidates, so the best core is found exactly, not approximated. Accessory
slots are then added on top by greedy marginal-gain (highest score-per-slot
first, one item per slot) rather than enumerated, since the accessory
combination space grows too fast to search exactly. This is a budget-
constrained multiple-choice knapsack over item slots: pick at most one item
per slot to maximize bundle coherence/utility under a total-price ceiling.
"""

import itertools
import logging
import math
import time
from typing import Optional

import ps_bundle_data as data

log = logging.getLogger("product-search-bundle-optimizer")

ACCESSORY_SLOTS = ("layer", "outer", "bag", "headwear", "eyewear", "jewellery", "accessory")
CORE_SLOTS = frozenset({"top", "bottom", "one_piece", "footwear", "swim"})


class BundleSolveError(ValueError):
    """Raised for a caller/input error (unknown profile/objective, unknown
    locked/excluded SKU) -- distinct from "no valid bundle found", which is a
    normal, expected outcome and returned as an empty result, not an
    exception."""


def _pair(a: str, b: str) -> dict:
    key = f"{a}|{b}" if a < b else f"{b}|{a}"
    return data.pair_scores().get(key, {"s": 0.0, "hits": []})


def _item_utility(item: dict, obj: dict, profile: dict, is_accessory: bool) -> float:
    u = 1.0 + obj.get("price_pull", 0) * math.log(item["price"])
    if is_accessory:
        u = obj.get("accessory_bonus", 0.5) + obj.get("price_pull", 0) * 0.5 * math.log(item["price"])
    if item["pattern_load"] == 2:
        u += obj.get("loud_print_bonus", 0.0)
    u += profile.get("mood_bonus", {}).get(item["mood"], 0.0)
    return u


def _coherence_score(skus: list[str], profile: dict) -> float:
    """Style/occasion fit ALONE, independent of price or the chosen
    objective: the sum of pairwise style-compatibility terms (S-EDGE,
    S-MOOD-MATCH/CLASH, S-FORMALITY, S-COLOR/S-COLOR-ECHO) plus each item's
    profile-specific mood fit (mood_bonus). Used ONLY as a quality gate (see
    min_coherence_score in bundle_rules.md) -- deliberately separate from
    _bundle_score, which also folds in price/objective terms that dominate
    its magnitude and would otherwise swamp a real style clash (an expensive
    item can't "buy its way" past a mismatched mood, and a cheap item isn't
    penalised just for being cheap)."""
    by_sku = data.by_sku()
    items = [by_sku[s] for s in skus]
    pair_sum = sum(_pair(a, b)["s"] for a, b in itertools.combinations(skus, 2))
    mood_sum = sum(profile.get("mood_bonus", {}).get(i["mood"], 0.0) for i in items)
    return pair_sum + mood_sum


def _bundle_score(skus: list[str], obj: dict, profile: dict) -> float:
    by_sku = data.by_sku()
    items = [by_sku[s] for s in skus]
    u = sum(_item_utility(i, obj, profile, i["slot"] not in CORE_SLOTS) for i in items)
    p = sum(_pair(a, b)["s"] for a, b in itertools.combinations(skus, 2))
    print_weight = next(r["weight"] for r in data.rules()["soft"] if r["id"] == "S-PRINT")
    loud = sum(1 for i in items if i["pattern_load"] == 2)
    set_pen = print_weight * max(0, loud - 1)
    total = sum(i["price"] for i in items)
    price_pen = obj.get("price_penalty_per_100", 0.0) * total / 100.0
    return u + p + set_pen - price_pen


def _filter_items(profile: dict, locked: tuple, excluded: tuple) -> list[dict]:
    lo, hi = profile["formality"]
    out = []
    for r in data.catalog():
        if r["sku"] in excluded:
            continue
        if r["slot"] in profile.get("forbid", []):
            continue
        if not (lo <= r["formality"] <= hi) and r["sku"] not in locked:
            continue
        out.append(r)
    return out


def _explain(skus: list[str]) -> list[dict]:
    hits = []
    for a, b in itertools.combinations(sorted(skus), 2):
        p = _pair(a, b)
        for h in p["hits"]:
            hits.append((abs(p["s"]), h, a, b, p["s"]))
    hits.sort(reverse=True)
    return [{"rule": h[1], "a": h[2], "b": h[3], "s": h[4]} for h in hits[:5]]


def _sanitize_for_log(value: object) -> str:
    """Return a log-safe single-line representation."""
    return str(value).replace("\r", "\\r").replace("\n", "\\n")


def solve(
    profile_key: str,
    budget: float,
    objective_key: str = "balanced",
    locked: Optional[list[str]] = None,
    excluded: Optional[list[str]] = None,
    top_k: int = 1,
    max_additions: Optional[int] = None,
    exact_core: bool = False,
    core_delta: Optional[int] = None,
    bypass_quality_floor: bool = False,
    open_slots_from: Optional[list[str]] = None,
    required_slot: Optional[str] = None,
) -> list[dict]:
    """Returns up to `top_k` diversified bundles: [{skus, score, total, why}],
    best first. An empty list means no valid outfit fits (unknown budget/
    profile combination, or the pool/budget genuinely rules everything out --
    both are normal outcomes, not errors).

    `max_additions`, when given, caps how many NEW accessory items the greedy
    step is allowed to add on top of the core (items already in `locked` are
    unaffected -- they're already in the result before the greedy step ever
    runs). Used by assistant-server's "add one more thing to the look"
    follow-up: without this, the greedy loop below keeps adding
    accessories as long as each one has positive marginal gain and fits the
    budget, which is exactly right for building a look from scratch but
    wrong for "add ONE thing" -- it would happily add two or three items in
    one call if the budget allowed it. None (the default) keeps the
    unbounded behavior, so a normal from-scratch solve and `replace` (which
    doesn't want a cap either) are unaffected.

    `exact_core`, when True, requires the winning core's sku set to match
    `locked`'s core-slot subset by exactly `core_delta` EXTRA items (not just
    contain it). Some profiles (anything with a `swim` requirement) enumerate
    cores of VARIABLE size -- e.g. beach_day's [swim, shoes],
    [swim, shoes, bottom], and [swim, shoes, bottom, top] are all valid
    cores, so a plain "contains these locked skus" filter lets a core with an
    extra unlocked top sneak in ahead of the exact one being grown/replaced,
    silently changing more of the look than asked. False (the default) keeps
    the "build the best full core around what's locked" behavior a normal
    solve/cart-merge wants.

    `bypass_quality_floor`, when True, skips the min_coherence_score check
    below entirely -- for a caller that has already pinned every SKU in the
    result (`locked` fixes the core, `max_additions=0` adds no accessories),
    there is no set of candidates left for that floor to choose among; it
    would only ever veto the one fixed answer, which isn't what it's for.
    bundle.edit.run_bundle_drop_turn is the one caller that needs this: an
    explicit "remove this piece, nothing put back" request should always
    succeed, whatever the resulting look's style score.

    `open_slots_from`, when given, restricts which ACCESSORY slots the
    greedy step (below) is allowed to fill to just the slot(s) these SKUs
    occupy -- every other open accessory slot (e.g. one an earlier, separate
    drop left empty) stays untouched even though `max_additions` would
    otherwise allow filling it. bundle.edit.run_bundle_replace_turn passes
    `[old_sku]` so "swap X for something else" can only ever refill X's own
    slot: when old_sku is a core item this resolves to a core slot, which no
    accessory ever matches, so nothing is added there either way (the swap
    itself is entirely handled by the core enumeration above); when old_sku
    is itself an accessory, this is what lets the greedy step put a genuine
    replacement into that one slot, without also reopening an unrelated slot
    some earlier turn already emptied on purpose.

    `required_slot`, when given, restricts the greedy step to ONLY the named
    accessory slot -- e.g. "eyewear" for "add sunglasses to the look".
    Unlike `open_slots_from` (which reopens the slot an existing, already-
    resolved SKU occupies), this names the slot directly, for adding a piece
    that isn't in the look yet. If that slot is empty after `_filter_items`
    (forbidden by the profile, or nothing in it fits the remaining budget),
    the greedy step simply adds nothing -- the caller sees the bundle
    returned unchanged, the same "nothing fit" outcome as a plain budget
    miss; this function does not distinguish "forbidden slot" from "over
    budget" for the caller, since a coherent price-only justification isn't
    always the right message either. Composes with `open_slots_from` by
    plain AND (both are simple candidate filters); no current caller passes
    both.

    `core_delta` says how many EXTRA core items (beyond `locked`'s core-slot
    subset) the winning core is allowed to have; only consulted when
    exact_core is True. If not given explicitly, it's AUTO-DERIVED as the
    number of `excluded` skus that are themselves core-slot items -- i.e.
    "how many core slots did the caller just vacate by excluding something
    that was in them". This makes both of assistant-server's followups
    correct with NO caller-side slot knowledge:

    - augment: excluded=[] -> 0 core-slot exclusions -> core_delta=0, i.e.
      the winning core must equal `locked`'s core-slot subset exactly
      (nothing new picked) -- `locked` there IS the whole current core
      already, unchanged.
    - replace: excluded=[old_sku]. If old_sku was a CORE item (shoes/top/
      bottom/...), core_delta auto-derives to 1: `locked` is the core MINUS
      that one slot, so requiring exactly 1 extra core item finds a
      replacement for exactly that slot. If old_sku was an ACCESSORY item
      instead (a belt, say), core_delta auto-derives to 0: `locked`'s
      core-slot subset is untouched (the belt was never part of it), so
      requiring 0 extra core items keeps the core exactly as-is while the
      accessory pool (handled separately, below) picks a different
      accessory.

    An explicit `core_delta` value, when given, always overrides the
    auto-derived one (kept for callers with an unusual reason to want a
    different count; no current caller needs this).

    When `exact_core` and `core_delta`/the auto-derived count is 0 but no
    enumerated core matches `locked`'s core-slot subset exactly (true for
    every non-swim profile, whose cores are only ever the full top+bottom+
    footwear/one_piece+footwear shape, never anything narrower), that locked
    core-slot subset itself becomes the sole candidate core rather than
    yielding no result -- an explicit "drop this core item, nothing put back"
    request (core_delta=0) is by definition asking for exactly that
    incomplete shape. Pair this with `max_additions=0` and
    `bypass_quality_floor=True` (see below) to also stop the greedy
    accessory step and the style-quality floor from second-guessing that
    same explicit request.

    Raises BundleSolveError for a caller mistake (unknown profile_key /
    objective_key, or a locked/excluded SKU not in the catalog) -- these
    should never happen from correctly-validated input and indicate a bug
    upstream, so they're surfaced loudly rather than silently returning [].
    """
    t0 = time.perf_counter()
    rules = data.rules()
    by_sku = data.by_sku()

    if profile_key not in rules["profiles"]:
        raise BundleSolveError(f"unknown profile_key {profile_key!r} (known: {sorted(rules['profiles'])})")
    if objective_key not in rules["objectives"]:
        raise BundleSolveError(f"unknown objective_key {objective_key!r} (known: {sorted(rules['objectives'])})")

    locked_tuple: tuple[str, ...] = tuple(locked or ())
    excluded_tuple: tuple[str, ...] = tuple(excluded or ())
    for sku in locked_tuple + excluded_tuple:
        if sku not in by_sku:
            raise BundleSolveError(f"SKU {sku!r} is not in the catalog")

    profile = rules["profiles"][profile_key]
    obj = rules["objectives"][objective_key]
    pool = _filter_items(profile, locked_tuple, excluded_tuple)
    by_slot: dict[str, list[dict]] = {}
    for r in pool:
        by_slot.setdefault(r["slot"], []).append(r)

    cores: list[list[dict]] = []
    shoes = by_slot.get("footwear", [])
    if "swim" in profile.get("require", []):
        tops, bottoms = by_slot.get("top", []), by_slot.get("bottom", [])
        for sw, sh in itertools.product(by_slot.get("swim", []), shoes):
            cores.append([sw, sh])
            for op in by_slot.get("one_piece", []):
                cores.append([sw, sh, op])
            for b in bottoms:
                cores.append([sw, sh, b])
                cores.extend([sw, sh, b, t] for t in tops)
            cores.extend([sw, sh, t] for t in tops)
    else:
        for op, sh in itertools.product(by_slot.get("one_piece", []), shoes):
            cores.append([op, sh])
        for t, b, sh in itertools.product(by_slot.get("top", []), by_slot.get("bottom", []), shoes):
            cores.append([t, b, sh])

    locked_core = [s for s in locked_tuple if by_sku[s]["slot"] in CORE_SLOTS]
    if locked_core:
        locked_core_set = set(locked_core)
        if exact_core:
            if core_delta is None:
                allowed_extra = sum(1 for s in excluded_tuple if by_sku[s]["slot"] in CORE_SLOTS)
            else:
                allowed_extra = core_delta
            cores = [
                c
                for c in cores
                if locked_core_set <= {i["sku"] for i in c}
                and len({i["sku"] for i in c}) - len(locked_core_set) == allowed_extra
            ]
            if not cores and allowed_extra == 0:
                # A non-swim profile only ever enumerates FULL-shape cores
                # (top+bottom+footwear, or one_piece+footwear) -- above, the
                # loop that builds `cores` never emits anything narrower than
                # that. So a caller asking for "locked_core, plus exactly 0
                # extra" (bundle.edit.run_bundle_drop_turn dropping a core
                # item, nothing put back) can never match one of those, even
                # though what's being asked for is a valid, if incomplete,
                # core -- swim profiles are the only ones where a smaller
                # core is already in the enumerated list (e.g. beach_day's
                # [swim, shoes] alongside [swim, shoes, bottom, top]), which
                # is why this only shows up for the fixed-shape profiles.
                # Treat locked_core itself, as-is, as the sole candidate
                # instead of failing: the caller only reaches this with
                # allowed_extra=0 when the customer explicitly asked to
                # remove the piece and leave the slot empty, so an
                # incomplete core is the intended outcome, not a defect.
                cores = [[by_sku[s] for s in locked_core]]
        else:
            cores = [c for c in cores if all(any(i["sku"] == s for i in c) for s in locked_core)]

    acc_pool = [
        r
        for sl in ACCESSORY_SLOTS
        for r in by_slot.get(sl, [])
        if sl in profile.get("optional", []) + profile.get("require", [])
    ]
    locked_acc = [s for s in locked_tuple if by_sku[s]["slot"] in ACCESSORY_SLOTS]

    locked_acc_cost = sum(by_sku[s]["price"] for s in locked_acc)

    open_slot_set: Optional[set[str]] = None
    if open_slots_from is not None:
        open_slot_set = {by_sku[s]["slot"] for s in open_slots_from if s in by_sku}

    scored: list[tuple[float, float, tuple[str, ...]]] = []
    cores_over_budget = 0
    for core in cores:
        skus = [i["sku"] for i in core] + list(locked_acc)
        total = sum(i["price"] for i in core) + locked_acc_cost
        if total > budget:
            cores_over_budget += 1
            continue
        score = _bundle_score(skus, obj, profile)
        used_slots = {by_sku[s]["slot"] for s in skus}
        candidates = [
            r
            for r in acc_pool
            if r["slot"] not in used_slots
            and r["sku"] not in skus
            and (open_slot_set is None or r["slot"] in open_slot_set)
            and (required_slot is None or r["slot"] == required_slot)
        ]
        additions = 0
        while True:
            if max_additions is not None and additions >= max_additions:
                break
            best_gain, best_item = 1e-9, None
            for r in candidates:
                if total + r["price"] > budget:
                    continue
                gain = _bundle_score(skus + [r["sku"]], obj, profile) - score
                if gain > best_gain:
                    best_gain, best_item = gain, r
            if best_item is None:
                break
            skus.append(best_item["sku"])
            total += best_item["price"]
            score += best_gain
            additions += 1
            used_slots.add(best_item["slot"])
            candidates = [r for r in candidates if r["slot"] not in used_slots]
        scored.append((score, total, tuple(sorted(skus))))

    min_coherence_score = rules.get("min_coherence_score", 0.0)
    scored.sort(key=lambda x: -x[0])
    out: list[dict] = []
    filtered_low_quality = 0
    best_rejected_coherence: Optional[float] = None
    for score, total, bundle_skus in scored:
        coherence = _coherence_score(list(bundle_skus), profile)
        if coherence < min_coherence_score and not bypass_quality_floor:
            filtered_low_quality += 1
            if best_rejected_coherence is None:  # scored is sorted desc by
                best_rejected_coherence = coherence  # score; first rejection here is the closest miss
            continue
        sset = set(bundle_skus)
        if any(len(sset & set(p["skus"])) / len(sset | set(p["skus"])) >= 0.6 for p in out):
            continue
        out.append(
            {
                "skus": list(bundle_skus),
                "score": round(score, 2),
                "total": round(total, 2),
                "why": _explain(list(bundle_skus)),
            }
        )
        if len(out) >= top_k:
            break

    elapsed_ms = (time.perf_counter() - t0) * 1000
    try:
        safe_budget = float(budget)
    except (TypeError, ValueError):
        safe_budget = 0.0
    log.info(
        "product-search-bundle-optimizer: solve profile=%s budget=%.2f objective=%s "
        "locked=%d excluded=%d -> %d core(s) evaluated (%d over budget, %d below quality floor "
        "min_coherence_score=%.2f%s), %d bundle(s) returned (best_score=%s, best_total=%s) in %.0f ms",
        _sanitize_for_log(profile_key),
        safe_budget,
        _sanitize_for_log(objective_key),
        len(locked_tuple),
        len(excluded_tuple),
        len(cores),
        cores_over_budget,
        filtered_low_quality,
        min_coherence_score,
        f", closest_miss_coherence={best_rejected_coherence:.2f}" if best_rejected_coherence is not None else "",
        len(out),
        out[0]["score"] if out else None,
        out[0]["total"] if out else None,
        elapsed_ms,
    )
    return out
