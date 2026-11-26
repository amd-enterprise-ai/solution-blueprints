# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Resolves one parsed reference (cart.intent's `target` shape) into a
concrete product against an ordered `scope` -- last_shown for an add,
the cart for a remove/set (you can't remove what isn't in it, so remove
never calls product-search).

Hybrid, in order of strictness (stop at the first level that yields exactly
one; several -> disambiguate; none -> next level):
  1. ordinal / number  -> index into the scope
  2. pronoun ("it")    -> focus, else the lone scope item
  3. title substring
  4. category / synonym ("shoes" -> a footwear line)
  5. LLM over the scope's contents (only when needed, and only for cart
     removals -- see `allow_llm` below)
"""

import json
import logging
from dataclasses import dataclass, field
from typing import Optional

from as_llm import chat_completion

from .common import _first_sentence

log = logging.getLogger("assistant-server")

# Synonym groups: surface words the customer might use -> tokens to look for in
# a product's title/category/style. Deliberately loose and multilingual-ish;
# the LLM level (below) is the fallback for anything this misses.
_CATEGORY_GROUPS = [
    # Umbrella "shoes/footwear" matches ANY footwear; specific words stay narrow
    # (so "sneakers" won't pull in sandals, and "jeans" won't pull in shorts).
    (
        {"shoe", "shoes", "footwear", "обувь"},
        {
            "shoe",
            "footwear",
            "sneaker",
            "trainer",
            "sandal",
            "slide",
            "mule",
            "boot",
            "heel",
            "pump",
            "loafer",
            "espadrille",
        },
    ),
    ({"sneaker", "sneakers", "trainer", "trainers", "кроссовки"}, {"sneaker", "trainer"}),
    ({"sandal", "sandals", "slide", "slides", "сандалии"}, {"sandal", "slide"}),
    ({"mule", "mules", "мюли"}, {"mule"}),
    ({"boot", "boots", "ботинки"}, {"boot"}),
    ({"heel", "heels", "pump", "pumps", "туфли"}, {"heel", "pump"}),
    ({"loafer", "loafers"}, {"loafer"}),
    ({"dress", "dresses", "gown", "gowns", "frock", "платье", "платья"}, {"dress", "gown"}),
    (
        {
            "top",
            "tops",
            "shirt",
            "shirts",
            "blouse",
            "blouses",
            "tee",
            "tees",
            "t-shirt",
            "tank",
            "camisole",
            "рубашка",
            "блузка",
            "футболка",
            "топ",
        },
        {"top", "shirt", "blouse", "tee", "tank", "camisole", "t-shirt"},
    ),
    ({"shorts", "short", "bermuda", "bermudas", "шорты"}, {"short", "bermuda"}),
    ({"jeans", "jean", "denim", "джинсы"}, {"jean", "denim"}),
    ({"pants", "trousers", "chino", "chinos", "брюки"}, {"pant", "trouser", "chino"}),
    ({"skirt", "skirts", "юбка"}, {"skirt"}),
    (
        {"jacket", "jackets", "coat", "coats", "blazer", "blazers", "cardigan", "куртка", "пальто", "жакет"},
        {"jacket", "coat", "blazer", "cardigan", "parka", "trench"},
    ),
    (
        {"bag", "bags", "purse", "purses", "tote", "totes", "clutch", "handbag", "сумка", "клатч"},
        {"bag", "purse", "tote", "clutch", "handbag", "crossbody"},
    ),
    ({"belt", "belts", "ремень"}, {"belt"}),
    ({"necklace", "necklaces", "pendant", "ожерелье"}, {"necklace", "pendant"}),
    ({"scarf", "scarves", "шарф"}, {"scarf"}),
    ({"hat", "hats", "шляпа"}, {"hat"}),
    ({"sunglasses", "очки"}, {"sunglass"}),
    (
        {"accessory", "accessories"},
        {"belt", "scarf", "hat", "necklace", "pendant", "earring", "bracelet", "sunglass", "jewel"},
    ),
]


@dataclass
class Resolution:
    product: Optional[dict] = None
    reason: Optional[str] = None  # out_of_range | nothing | dangling | disambiguate | not_found | unclear
    candidates: list[dict] = field(default_factory=list)


def _by_price(seq: list[dict], most_expensive: bool) -> Optional[dict]:
    priced = [p for p in seq if isinstance(p.get("price"), (int, float))]
    if not priced:
        return None
    return (max if most_expensive else min)(priced, key=lambda p: p["price"])


def _haystack(p: dict) -> str:
    # Deliberately title + category ONLY -- fields that describe what the
    # item IS, not free text that describes it. `style` and `description`
    # are excluded on purpose: they're editorial copy that can legitimately
    # mention OTHER item types as a styling/pairing suggestion (e.g. a pair
    # of shorts' style caption recommending "shell-embellished slides" to
    # wear with them) without the current item BEING that type. A
    # deterministic substring check can't tell "pairs with X" from "is X" --
    # only the LLM level below can, by actually reading the sentence -- so
    # free text stays out of this identity check and is handled there
    # instead (see _llm_resolve, which limits itself to title/category/
    # description and reasons over the sentence rather than keyword-matching
    # it).
    return " ".join(str(p.get(k) or "") for k in ("title", "category")).lower()


def _category_tokens(name_lc: str) -> set[str]:
    """Which _CATEGORY_GROUPS token-sets `name_lc` names, if any. Lets
    resolve_target tell "named a real, known category, zero items of it in
    scope" (a confident, cost-free miss -- skip the LLM) apart from "didn't
    name a recognized category at all" (a genuine fuzzy/attribute term worth
    the LLM's judgement) -- see resolve_target's level 4. This is a narrow,
    cheap optimization for the categories that have a synonym group here; it
    is NOT the general fix for type-mismatch (that lives in _llm_resolve's
    prompt below, which covers every case including terms not in this
    list)."""
    tokens: set[str] = set()
    words = set(name_lc.split())
    for group_words, group_tokens in _CATEGORY_GROUPS:
        if words & group_words or any(w in name_lc for w in group_words):
            tokens |= group_tokens
    return tokens


def _category_candidates(name_lc: str, scope: list[dict]) -> list[dict]:
    tokens = _category_tokens(name_lc)
    if not tokens:
        return []
    return [p for p in scope if any(tok in _haystack(p) for tok in tokens)]


async def _llm_resolve(query: str, scope: list[dict], trace=None) -> list[dict]:
    """Last resort for a fuzzy name over a small, known set (the cart) --
    reached when the deterministic levels (title substring, known category/
    synonym) didn't settle it AND the query isn't a recognized category with
    zero matches (that's handled as a confident miss before this is even
    called -- see resolve_target). So by the time this runs, the query is
    either a genuine free-text qualifier ("the linen one", "the cheaper
    pair") or a category we simply have no synonym group for yet.

    Each cart line is judged independently, with a required one-line
    justification, rather than asking for a single "pick the matches" pass
    over the whole scope: judging the whole scope in one pass biases the
    model toward matching whatever is on offer even when nothing actually
    fits. A line either genuinely corresponds to the request or it doesn't,
    regardless of how many other lines exist alongside it, so scope size is
    never part of the decision -- the model is only asked to name what does
    or does not correspond about each line on its own. There is no honest
    "reason" for "sandals" matching a "shorts" line, so requiring one gives
    the model nothing to default to; returning an empty result is the
    ordinary, common answer for most requests, not a fallback to avoid.
    """
    if not scope:
        return []
    log.warning("cart-resolve: LLM fallback invoked, query=%r scope_ids=%s", query, [p.get("id") for p in scope])
    if trace:
        trace.action(f"cart-resolve: no deterministic match for {query!r} -- asking LLM over {len(scope)} line(s)")
    lines = []
    for p in scope:
        bits = [f'{p.get("id")}: {p.get("title", "")}']
        if p.get("category"):
            bits.append(f'[{p["category"]}]')
        desc = _first_sentence(p.get("description"), 120)
        if desc:
            bits.append(f"— {desc}")
        lines.append(" ".join(bits))
    system = (
        "You judge whether a shopping request refers to each of the following "
        "cart lines. Judge EVERY line independently, on its actual item type "
        "AND its attributes (colour, material, fit, brand) against the "
        "request -- never on how many lines there are or whether any other "
        "line looks like a better or worse fit. Most requests correspond to "
        "NONE of a given cart's lines; returning no matches at all is the "
        "ordinary, correct outcome for most requests, not a fallback to "
        "avoid -- a cart holding only one line is not, by itself, a reason "
        "to match that line. For example, a request for 'sandals' against a "
        "cart line for 'Striped Linen Shorts' does not match, even when "
        "that shorts line is the only line in the cart: the item types are "
        "simply different, and no amount of it being the only option makes "
        "it sandals.\n\n"
        "Respond with ONLY a JSON array, exactly one object per cart line "
        "below, in the same order, shaped exactly as:\n"
        '{"sku": "<sku>", "match": true or false, "reason": "<one short '
        "phrase: what specifically about THIS line's type/attributes does "
        'or does not correspond to the request>"}\n'
        "No prose before or after the array, no markdown fences."
    )
    user = f'Request: "{query}"\nCart lines:\n' + "\n".join(lines)
    try:
        raw = await chat_completion(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            temperature=0.0,
        )
    except Exception:
        log.exception("cart: LLM cart-resolve failed")
        return []
    raw = raw.strip()
    if "[" in raw and "]" in raw:
        raw = raw[raw.index("[") : raw.rindex("]") + 1]
    try:
        entries = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        log.warning("cart: LLM cart-resolve returned unparseable output: %r", raw[:200])
        return []
    if not isinstance(entries, list):
        return []
    # Only a scored match=true on a SKU we actually listed counts; a
    # malformed or hallucinated sku is silently dropped rather than trusted.
    matched_ids = {
        str(e["sku"]) for e in entries if isinstance(e, dict) and e.get("match") is True and e.get("sku") is not None
    }
    if trace:
        verdicts = "; ".join(
            f'{e.get("sku")}={e.get("match")} ({e.get("reason")})' for e in entries if isinstance(e, dict)
        )
        trace.action(f"cart-resolve: LLM verdict for {query!r} -> {verdicts or 'unparseable/empty'}")
    return [p for p in scope if str(p.get("id")) in matched_ids]


async def resolve_target(
    ref: dict, scope: list[dict], focus: Optional[dict], *, allow_llm: bool = False, trace=None
) -> Resolution:
    """Resolve one reference against an ordered `scope` (last_shown for add,
    the cart for remove/set). Deterministic except the optional LLM level, which
    is used only when allow_llm is set (fuzzy cart removals). `trace`
    (as_trace.TurnTrace, optional) records the level-4/5 decision so it's
    visible in the per-turn transcript regardless of the general logger's
    configured level -- see _llm_resolve's docstring for why that channel
    matters here."""
    kind = ref.get("kind")

    if kind == "ordinal":
        idx = ref.get("index")
        if not isinstance(idx, int) or idx == 0:
            return Resolution(reason="unclear")
        if not scope:
            return Resolution(reason="nothing")
        pos = idx - 1 if idx > 0 else len(scope) + idx
        if 0 <= pos < len(scope):
            return Resolution(product=scope[pos])
        return Resolution(reason="out_of_range")

    if kind == "superlative":
        if not scope:
            return Resolution(reason="nothing")
        chosen = _by_price(scope, most_expensive=ref.get("superlative") == "most_expensive")
        return Resolution(product=chosen) if chosen else Resolution(reason="unclear")

    if kind == "pronoun":
        if focus:
            return Resolution(product=focus)
        if len(scope) == 1:
            return Resolution(product=scope[0])
        return Resolution(reason="dangling")

    if kind == "name":
        name_lc = (ref.get("name") or "").strip().lower()
        if not name_lc:
            return Resolution(reason="unclear")
        # level 3: title substring (strong signal)
        matches = [p for p in scope if name_lc in str(p.get("title") or "").lower()]
        if len(matches) == 1:
            if trace:
                p = matches[0]
                trace.action(
                    f"cart-resolve: {name_lc!r} matched level-3 title substring -> " f"{p.get('id')} {p.get('title')!r}"
                )
            return Resolution(product=matches[0])
        if len(matches) > 1:
            if trace:
                trace.action(
                    f"cart-resolve: {name_lc!r} matched {len(matches)} titles (level-3) -> disambiguate: "
                    + ", ".join(f'{p.get("id")} {p.get("title")!r}' for p in matches)
                )
            return Resolution(reason="disambiguate", candidates=matches)
        # level 4: category / synonym
        cat_tokens = _category_tokens(name_lc)
        cat = [p for p in scope if any(tok in _haystack(p) for tok in cat_tokens)] if cat_tokens else []
        if len(cat) == 1:
            if trace:
                p = cat[0]
                trace.action(
                    f"cart-resolve: {name_lc!r} recognized as category tokens {sorted(cat_tokens)} -> "
                    f"matched level-4 on {p.get('id')} {p.get('title')!r} (category={p.get('category')!r})"
                )
            return Resolution(product=cat[0])
        # name_lc named a REAL, known category ("sandals", "shoes", ...) and
        # scope has none of it -- a free, confident miss, so the LLM call is
        # skipped entirely rather than paying for a round trip whose answer
        # is already known. This is only a cheap shortcut for the categories
        # that have a synonym group here -- the general fix for ANY type
        # mismatch (known category or not) is _llm_resolve's per-line
        # judgement below, which this shortcut merely avoids calling when
        # it's unnecessary.
        if cat_tokens and not cat:
            log.warning(
                "cart-resolve: %r matched a known category with zero scope items -> "
                "confident not_found, skipping LLM",
                name_lc,
            )
            if trace:
                trace.action(
                    f"cart-resolve: {name_lc!r} recognized as a known category with 0 scope "
                    "matches -> confident not_found (LLM skipped)"
                )
            return Resolution(reason="not_found")
        # level 5: LLM judges each scope line independently against the
        # request (see _llm_resolve's docstring for the per-line true/false +
        # reason shape). Reached for a genuine free-text qualifier the
        # coarse matcher can't see ("white shorts", "the linen one"), a
        # category with no synonym group, or to narrow >1 category
        # candidates. Fuzzy cart ops only.
        if allow_llm:
            llm = await _llm_resolve(ref.get("name") or "", scope, trace=trace)
            if len(llm) == 1:
                return Resolution(product=llm[0])
            if len(llm) > 1:
                return Resolution(reason="disambiguate", candidates=llm)
        # LLM off or inconclusive: fall back to the category candidates if any.
        if len(cat) > 1:
            return Resolution(reason="disambiguate", candidates=cat)
        return Resolution(reason="not_found")

    return Resolution(reason="unclear")
