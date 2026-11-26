# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from typing import Literal, Optional

from pydantic import BaseModel, Field

# Closed vocabulary of structured attribute-filter keys a caller may pass in
# SearchRequest.attribute_filters -- kept in sync with
# ps_attribute_families.py / ps_db.py's own allow-list (checked again there,
# since ps_db.py builds raw SQL from these keys and shouldn't trust this
# type-level restriction alone). Only "color_family" exists today (fit/style
# are a later iteration).
AttributeFilterKey = Literal["color_family"]


class SearchRequest(BaseModel):
    query: Optional[str] = None
    image_url: Optional[str] = None
    top_k: int = Field(default=10, ge=1, le=100)
    # Chroma "where" metadata filter, e.g. {"category": "footwear"}
    where: Optional[dict] = None
    # Structured, closed-vocabulary filter derived from a customer's stated
    # preferences (e.g. {"color_family": "warm"}), matched against the
    # attr_{key} Chroma metadata AND the Postgres FTS/trigram sources (see
    # ps_db.py) -- unlike `where`, this is applied to every search source,
    # not just Chroma.
    attribute_filters: Optional[dict[AttributeFilterKey, str]] = None
    # Closed-vocabulary catalog category (e.g. "Shorts", "Shirts & Blouses"
    # -- see GET /catalog/preference-options' `categories`), ANDed onto
    # every search source (Chroma `where` + Postgres FTS/trigram) so a
    # structured attribute_filters match (e.g. color_family) can't backfill
    # top_k with an unrelated category's items -- unlike attribute_filters,
    # this is a plain top-level catalog column, not an `attributes` key.
    category: Optional[str] = None
    # Strict upper price bound (e.g. "find something cheaper than the
    # Ribbed Tank Top" -> the tank top's price), ANDed onto every search
    # source the same way as `category`. None means no price ceiling.
    price_max: Optional[float] = Field(default=None, gt=0)


class PreferenceOptions(BaseModel):
    """Known values for each structured attribute filter, so a caller (e.g.
    assistant-server extracting a customer's free-text preference) can map
    onto a closed vocabulary instead of hardcoding/duplicating it."""

    color_families: list[str]
    categories: list[str]


class ProductResult(BaseModel):
    id: str
    title: str
    description: Optional[str] = None
    category: Optional[str] = None
    brand: Optional[str] = None
    style: Optional[str] = None
    price: Optional[float] = None
    currency: Optional[str] = None
    image: Optional[str] = None
    image_url: Optional[str] = None
    # Flattened catalog attributes (color/print/silhouette/material/season,
    # see ingest.py's _parse_attributes/_to_metadata). Lets
    # assistant-server's responder check whether a hit actually matches an
    # attribute (e.g. color) the customer asked for, since
    # title/description/style rarely mention color at all. Optional/
    # defaulted so existing callers that don't set it (or products with no
    # attributes) are unaffected.
    attributes: Optional[dict] = None
    score: float
    matched_via: list[str]


class SearchResponse(BaseModel):
    query: Optional[str] = None
    results: list[ProductResult]


# ─────────────────────── Bundle optimizer ───────────────────────


class BundleProfile(BaseModel):
    key: str
    label: str
    # Accessory slots (ps_bundle_solver.ACCESSORY_SLOTS) this profile allows
    # at all (its require + optional lists) -- lets a caller with a specific
    # required_slot in mind (bundle.edit.run_bundle_augment_turn) tell "this
    # profile never offers this slot at all" (e.g. jewellery for beach_day)
    # apart from "the slot exists but nothing in it fit the budget", without
    # a second network round-trip or duplicating bundle_rules.md's
    # require/optional/forbid tables on the caller side.
    accessory_slots: list[str]


class BundleProfilesResponse(BaseModel):
    """Lets assistant-server learn the current set of valid profile_key
    values (and their human labels) from bundle_rules.md at runtime, instead
    of hardcoding them on the caller side -- bundle_rules.md stays the single
    source of truth even for the occasion enum a router LLM is given."""

    profiles: list[BundleProfile]


class BundleAccessorySlot(BaseModel):
    key: str
    # The catalog categories bundle_rules.md's Slots table maps to this slot
    # (e.g. eyewear -> ["Sunglasses"]) -- human-readable enough to hand an
    # LLM directly, no separate label needed.
    categories: list[str]


class BundleAccessorySlotsResponse(BaseModel):
    """Lets assistant-server learn the current accessory-slot vocabulary
    (ps_bundle_solver.ACCESSORY_SLOTS, each with the catalog categories it
    covers) from bundle_rules.md at runtime, instead of hand-copying the slot
    list on the caller side -- same rationale as BundleProfilesResponse
    above, for the closed vocabulary an "add a new accessory to the look"
    LLM match is given. Core slots (top/bottom/footwear/...) are excluded:
    the bundle-augment flow this feeds only ever grows a look by one
    ACCESSORY, never a core piece."""

    slots: list[BundleAccessorySlot]


class BundleSolveRequest(BaseModel):
    profile_key: str
    budget: float = Field(gt=0)
    # Internal scoring preset (see bundle_rules.md's Objectives section).
    # Not user-facing in v0 -- assistant-server always sends "balanced".
    objective_key: str = "balanced"
    # SKUs that MUST be in the result (e.g. already in the customer's cart).
    locked: list[str] = Field(default_factory=list)
    # SKUs to leave out of the pool entirely (e.g. already shown in a
    # previous "any other options?" turn, or something the customer rejected).
    excluded: list[str] = Field(default_factory=list)
    top_k: int = Field(default=1, ge=1, le=5)
    # Caps how many NEW accessory items the solver's greedy step may add on
    # top of `locked` (None = unbounded, the default). Used for
    # "add one more thing to the look" (max_additions=1) -- see
    # ps_bundle_solver.solve()'s docstring for why the unbounded default is
    # wrong for that case. 0 is also valid -- "add nothing at all", used when
    # dropping one piece of the look with nothing put in its place.
    max_additions: Optional[int] = Field(default=None, ge=0)
    # When True, the winning core must match the core-slot subset of `locked`
    # by exactly `core_delta` extra items, not just contain it -- see
    # ps_bundle_solver.solve()'s docstring. Needed for replace/augment on any
    # profile with a variable-size core (e.g. beach_day's optional top), so
    # the solver can't swap in an extra core item beyond what was explicitly
    # asked for.
    exact_core: bool = False
    # How many EXTRA core items (beyond `locked`'s core-slot subset) the
    # winning core may have; only consulted when exact_core is True. None
    # (default) means 0 -- augment's "don't change the core at all" case. A
    # single-item core replace (swapping shoes/top/bottom/etc. for something
    # else) needs 1: `locked` is the core MINUS the one slot being swapped,
    # so a plain exact-equality check (core_delta=None) can never match any
    # core and always returns [] -- see ps_bundle_solver.solve()'s docstring.
    core_delta: Optional[int] = Field(default=None, ge=0)
    # Skips the min_coherence_score style-quality floor (see
    # ps_bundle_solver.solve()'s docstring). Used when `locked` already fully
    # pins down the result (an explicit drop, paired with max_additions=0) --
    # the floor exists to pick among candidate cores/accessory sets, and
    # there is nothing left to pick among once the caller has already fixed
    # every SKU in the result.
    bypass_quality_floor: bool = False
    # Restricts which accessory slots the greedy accessory step may fill to
    # just the slot(s) these SKUs occupy -- see ps_bundle_solver.solve()'s
    # docstring. Used for a single-piece swap, so the replacement can only
    # ever land in the slot being replaced, never a different slot an
    # earlier, unrelated drop happened to leave open.
    open_slots_from: Optional[list[str]] = None
    # Restricts the greedy accessory step to ONLY the given slot (one of
    # ps_bundle_solver.ACCESSORY_SLOTS) -- see ps_bundle_solver.solve()'s
    # docstring. Used for "add a specific accessory to the look" (e.g. "add
    # sunglasses" -> eyewear), so the greedy step fills that slot specifically
    # instead of whichever open slot scores highest.
    required_slot: Optional[str] = None


class BundleItem(ProductResult):
    """A catalog item that's part of a solved bundle. Same shape as a normal
    search hit (ProductResult) so it flows through assistant-server's
    existing card / citation / slim_product pipeline unchanged.
    `score`/`matched_via` carry no ranking meaning here (the bundle's overall
    fit lives on Bundle.score, not the item) -- defaulted so callers don't
    have to fill them in."""

    score: float = 0.0
    matched_via: list[str] = Field(default_factory=lambda: ["bundle"])


class Bundle(BaseModel):
    items: list[BundleItem]
    score: float
    total: float
    # Top rule-hits that drove this bundle's score, e.g.
    # [{"rule": "S-EDGE", "a": "SS-004", "b": "SS-005", "s": 2.8}, ...] --
    # surfaced for future "why this?" UI, not required by the current turn.
    why: list[dict]


class BundleSolveResponse(BaseModel):
    # 0 or more, best first (see BundleSolveRequest.top_k). An empty list is
    # a normal outcome (no outfit fits the budget/profile), not an error.
    bundles: list[Bundle]
