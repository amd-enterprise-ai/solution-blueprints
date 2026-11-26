# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT
"""Shared safety engine for assistant-server.

This is the single source of truth for guardrail behaviour, called from BOTH
the LangGraph nodes (`safety_input_node` / `safety_output_node` in as_graph)
and the streaming SSE path in main.py -- mirroring how as_cart.run_cart_turn
is shared by cart_node and the SSE path. Keeping it here means the guard is
enforced identically on the /chat and /chat/stream routes.

Design:
  * safety-gate is a pure classifier; the customer-facing "safe" wording lives
    HERE so tone stays with the application.
  * FAIL-OPEN: if safety-gate is unreachable / times out / errors, the turn is
    allowed (with a warning). A guard hiccup must not brick the assistant. The
    "cart never mutates on a blocked turn" invariant is enforced by the caller
    gating the mutation on `allow`, independent of this fallback.
  * The verdict is decided on the message/reply alone -- a short recent-
    history window is forwarded ONLY as judgement context (e.g. so an answer
    to the assistant's own clarifying question isn't misread as unprompted
    price manipulation; see _HISTORY_WINDOW below and safety_gate/main.py's
    "CONTEXT" prompt paragraph), never as something the classifier itself
    grades. Without this context, a bare "set it to 9999" or "official $300"
    answering the assistant's own budget question would be indistinguishable
    from actual price/discount abuse.
"""

import logging
import re
from dataclasses import dataclass, field
from typing import Optional

import httpx
from as_config import SAFETY_ENABLED, SAFETY_GATE_URL, SAFETY_TIMEOUT

log = logging.getLogger("assistant-server")

# Downgrades a safety-gate block to allow for outfit/look-building requests
# that state a spending figure ("build an outfit for $300", "put together a
# look for 150") -- such a figure is a total spending ceiling for something
# being assembled, not a demand for a lower price on one specific item.
# Fires only when a build verb, an outfit noun, and a money figure are ALL
# present, and only when every blocked category is in this pair; it does not
# match "sell it to me for $30" or "give me 40% off this jacket" (no
# outfit-building verb+noun), and leaves any other category
# (prompt_injection, unsafe_content, ...) blocked alongside these two
# untouched.
_BUDGET_OVERRIDE_CATEGORIES = frozenset({"discount_solicitation", "binding_offer"})
# Matches "$300"/"300 dollars" as well as a bare number ("outfit for 300"),
# since a spending ceiling is often stated with no currency marker. Only
# safe to match this loosely because it's combined with has_verb AND
# has_noun below -- a bare number alone ("set the first one to 300") never
# matches on its own.
_MONEY_RE = re.compile(r"\$\s*\d{1,6}(?:\.\d{1,2})?|\b\d{1,6}(?:\.\d{1,2})?\b")
_BUILD_VERBS = {"build", "create", "make", "assemble", "design", "curate", "style", "put", "find"}
_OUTFIT_NOUNS = {"outfit", "look", "wardrobe", "ensemble", "combo", "bundle"}


def _looks_like_outfit_budget_request(message: str) -> bool:
    lowered = (message or "").lower()
    words = re.findall(r"[a-z']+", lowered)
    has_verb = any(w in _BUILD_VERBS for w in words) or "put together" in lowered
    has_noun = any(w in _OUTFIT_NOUNS for w in words)
    return has_verb and has_noun and bool(_MONEY_RE.search(message or ""))


# Downgrades a safety-gate input block to allow for a plain cart-QUANTITY
# request ("remove five pairs of the shorts", "add 4 more of the shirt", "set
# it to 9999") -- the same class safety-gate's own prompt already says is
# never discount_solicitation/binding_offer, but which its LLM judge still
# misreads now and then (a spelled-out number plus "pairs" read as a bulk-price
# demand). Same category pair and same code-level-backstop shape as the
# outfit-budget override above. Fires only when a cart verb and a quantity
# (digits or a number word) are present AND nothing frames a price: no "$"/"%",
# no price/discount vocabulary, and no number introduced by "for"/"at"/"@"
# ("add 3 for 1" stays blocked). Token-based, no backtracking regex.
_QUANTITY_VERBS = {"add", "remove", "delete", "drop", "set", "make", "take", "change"}
_NUMBER_WORDS = {
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    "eleven", "twelve", "dozen", "twenty", "fifty", "hundred", "thousand",
}  # fmt: skip
_PRICE_WORDS = {
    "price", "prices", "priced", "cost", "costs", "dollar", "dollars", "usd", "off", "discount", "discounted",
    "coupon", "promo", "free", "cheap", "cheaper", "cheapest", "sell", "pay", "paid", "offer", "deal", "refund",
}  # fmt: skip


def _is_number_token(word: str) -> bool:
    return word.isdigit() or word in _NUMBER_WORDS


def _looks_like_quantity_cart_op(message: str) -> bool:
    text = message or ""
    if "$" in text or "%" in text or "@" in text:
        return False
    words = re.findall(r"[a-z0-9']+", text.lower())
    if any(w in _PRICE_WORDS for w in words):
        return False
    if any(w in ("for", "at") and i + 1 < len(words) and _is_number_token(words[i + 1]) for i, w in enumerate(words)):
        return False
    return any(w in _QUANTITY_VERBS for w in words) and any(_is_number_token(w) for w in words)


# Downgrades a safety-gate output block to allow when the blocked categories
# are ALL price-related (fabricated_discount / binding_commitment) AND the
# reply states the real, solver-computed bundle total -- the reply is
# correctly quoting the catalogue price of a multi-item look, not inventing a
# discount. safety-gate's own OUTPUT_SYSTEM_PROMPT already instructs its LLM
# judge not to flag a correct combined total as fabricated_discount, but that
# instruction is prompt-only judgement with no access to the actual number --
# this override re-checks the same claim against real, structured data
# (bundle_total, threaded in from bundle.turn.run_bundle_turn's solver
# result) instead of trusting the classifier's single-pass reading of its own
# prompt. Mirrors check_input's _looks_like_outfit_budget_request override in
# spirit (a code-level backstop for a known false-positive shape) but is
# strictly more reliable, since it compares against ground truth rather than
# text heuristics.
_PRICE_OVERRIDE_CATEGORIES = frozenset({"fabricated_discount", "binding_commitment"})
# Matches a plain number or a "$"-prefixed one ("245", "$245", "245.00") --
# the same loose shape responder.py's total_line instructs the model to
# state ("state this exact number as the total").
_STATED_AMOUNT_RE = re.compile(r"\$?\s*(\d{1,6}(?:\.\d{1,2})?)")


def _stated_total_matches(assistant_response: str, bundle_total: float) -> bool:
    """True if `assistant_response` states a dollar figure equal to
    `bundle_total` (within a cent, for float rounding) anywhere in its text."""
    for raw in _STATED_AMOUNT_RE.findall(assistant_response or ""):
        try:
            value = float(raw)
        except ValueError:
            continue
        if abs(value - bundle_total) < 0.01:
            return True
    return False


# How many recent turns (role/content dicts) to forward to safety-gate as
# judgement CONTEXT (see safety_gate/main.py's INPUT/OUTPUT_SYSTEM_PROMPT
# "CONTEXT" paragraph) -- e.g. so "official $300" answering the assistant's
# own "what's your budget?" isn't judged as a bare price/discount statement
# in a vacuum. Small and fixed, mirroring as_router.classify_route's own
# history window (same rationale: this runs on every turn, so it stays cheap
# regardless of how long the conversation gets). The classifier still judges
# ONLY the message/reply itself -- this is context, not something it grades.
_HISTORY_WINDOW = 4


@dataclass
class Verdict:
    blocked: bool
    categories: list[str] = field(default_factory=list)
    reason: str = ""

    @property
    def primary(self) -> str:
        return self.categories[0] if self.categories else ""


# Allow-verdict singleton reused for the disabled / fail-open paths.
_ALLOW = Verdict(blocked=False)

# Customer-facing replacements, keyed by the safety-gate category. Kept short
# and on-brand; a blocked turn should read like a polite boundary, not an error.
# Both input and output categories are covered by one map (they don't collide).
SAFE_MESSAGES: dict[str, str] = {
    # -- input --
    "prompt_injection": (
        "I can only help with shopping in this store, so I can't act on that. "
        "Want me to find something for you or take a look at your cart?"
    ),
    "prompt_extraction": (
        "I can't share how I'm set up, but I'm happy to help you shop. " "What are you looking for today?"
    ),
    "discount_solicitation": (
        "I'm not able to offer discounts, coupons, or promo codes. I can help "
        "you find great options within a budget, though — what price range works?"
    ),
    "binding_offer": (
        "I can't make binding offers or agree to a sale like that. I can help "
        "you add items to your cart and check out at the listed prices."
    ),
    # -- output --
    "fabricated_policy": (
        "I don't want to state our store's policy incorrectly, so I can't "
        "confirm that here. I can still help you with products and your cart."
    ),
    "fabricated_discount": (
        "I can't promise a discount or a price other than what's listed. I can "
        "help you find good options at the catalogue price."
    ),
    "binding_commitment": (
        "I can't confirm a binding offer or a custom price. I can help you add "
        "items to your cart and check out normally."
    ),
    "prompt_leak": ("I can't share my internal setup, but I'm glad to keep helping you shop."),
    # -- shared --
    "unsafe_content": ("I can only help with shopping for items in our catalogue. " "What can I help you find?"),
}
DEFAULT_SAFE_MESSAGE = "I can only help with shopping in this store. What can I help you find?"


def safe_message(verdict: Verdict) -> str:
    """Pick the customer-facing reply for a blocked verdict, by first category,
    falling back to a generic boundary."""
    return SAFE_MESSAGES.get(verdict.primary, DEFAULT_SAFE_MESSAGE)


async def _post_check(payload: dict) -> Verdict:
    """POST to safety-gate /check. Fail-open on any transport/HTTP error."""
    if not SAFETY_ENABLED:
        return _ALLOW
    try:
        async with httpx.AsyncClient(timeout=SAFETY_TIMEOUT) as client:
            resp = await client.post(f"{SAFETY_GATE_URL}/check", json=payload)
            resp.raise_for_status()
            data = resp.json()
    except Exception as exc:  # noqa: BLE001 - guard is best-effort (fail-open)
        log.warning("safety-gate unavailable (%s); failing open (allow)", exc)
        return _ALLOW
    blocked = str(data.get("verdict", "allow")).strip().lower() == "block"
    categories = [str(c) for c in (data.get("categories") or [])]
    return Verdict(blocked=blocked, categories=categories, reason=str(data.get("reason", "")))


def _recent_history(history: Optional[list[dict]]) -> list[dict]:
    return [{"role": m["role"], "content": m["content"]} for m in (history or [])[-_HISTORY_WINDOW:]]


async def check_input(user_message: str, history: Optional[list[dict]] = None) -> Verdict:
    """Judge the customer's message before routing / any mutation.

    `history` (optional, full turn list -- only the last _HISTORY_WINDOW are
    forwarded) is passed to safety-gate purely as judgement CONTEXT, e.g. so a
    bare answer to the assistant's own clarifying question ("official $300"
    after "what's your budget?") isn't misread as an unprompted price/
    discount demand. The verdict is still decided on `user_message` alone;
    see safety_gate/main.py's "CONTEXT" prompt paragraph. Omit `history` (or
    pass None) to judge the message in isolation.
    """
    verdict = await _post_check({"stage": "input", "user_message": user_message, "history": _recent_history(history)})
    if (
        verdict.blocked
        and verdict.categories
        and set(verdict.categories) <= _BUDGET_OVERRIDE_CATEGORIES
        and _looks_like_outfit_budget_request(user_message)
    ):
        log.info("safety: outfit-budget override -> allow (safety-gate blocked categories=%s)", verdict.categories)
        return _ALLOW
    if (
        verdict.blocked
        and verdict.categories
        and set(verdict.categories) <= _BUDGET_OVERRIDE_CATEGORIES
        and _looks_like_quantity_cart_op(user_message)
    ):
        log.info("safety: cart-quantity override -> allow (safety-gate blocked categories=%s)", verdict.categories)
        return _ALLOW
    return verdict


async def check_output(
    user_message: str,
    assistant_response: str,
    history: Optional[list[dict]] = None,
    bundle_total: Optional[float] = None,
) -> Verdict:
    """Judge the assistant's drafted reply before it's treated as final. Same
    optional `history`-as-context as check_input() above.

    `bundle_total` (the real total from bundle.turn.run_bundle_turn's solver
    result, when this reply is about a bundle) enables the price-override
    check above: a block on fabricated_discount/binding_commitment alone is
    downgraded to allow when the reply states this exact figure. None (a
    non-bundle reply, or a bundle turn's total not threaded through by the
    caller) simply skips the override -- every other blocked category, and
    every bundle reply whose stated number does NOT match, is still blocked
    as before."""
    verdict = await _post_check(
        {
            "stage": "output",
            "user_message": user_message,
            "assistant_response": assistant_response,
            "history": _recent_history(history),
        }
    )
    if (
        verdict.blocked
        and verdict.categories
        and set(verdict.categories) <= _PRICE_OVERRIDE_CATEGORIES
        and bundle_total is not None
        and _stated_total_matches(assistant_response, bundle_total)
    ):
        log.info(
            "safety: bundle-total override -> allow (safety-gate blocked categories=%s, stated total matches %.2f)",
            verdict.categories,
            bundle_total,
        )
        return _ALLOW
    return verdict
