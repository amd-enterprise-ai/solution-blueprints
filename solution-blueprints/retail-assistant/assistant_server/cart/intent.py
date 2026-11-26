# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Turns a cart-route message into a structured intent:

    {"op": ..., "targets": [...], "quantity": <int|None>,
     "confirm": <bool>, "cancel": <bool>}

Two-stage, cheapest first:
  * a DETERMINISTIC fast-path handles the unambiguous, common commands with
    no LLM at all -- item numbers ("add 1", "add 1 and 2", "the first and
    second"), and view / clear / undo. This is fast and can't be derailed by
    the model.
  * otherwise an LLM classifies (thinking off). It ONLY parses; it never
    sees prices and never mutates. On a non-JSON reply we retry once, then
    mark the intent unparsed so the caller asks the customer to clarify.

`targets` is a LIST, so "add 1 and 2" is one turn adding two items. A single
reference is just a one-element list.

Also home to two cheap, deterministic ROUTER-level signals (see
graph.router.route_with_pending), used to force route="cart_action" for
phrasing the LLM router reads inconsistently:
  * fast_parse_bare_ordinal  -- a message that is JUST an ordinal reference
                                 ("the third one") and nothing else.
  * fast_parse_open_by_name  -- "open <full shown item name>" ("open Cargo
                                 Bermuda Shorts").
Neither decides the full intent -- cart.ops's own op handlers still resolve
WHICH item and what to do with it; these only correct the ROUTE so the turn
reaches cart.ops at all instead of being misread as a fresh product search.
"""

import json
import logging
import re
from typing import Optional

from as_llm import chat_completion

log = logging.getLogger("assistant-server")

# ─────────────────────────── intent shape ───────────────────────────


def _default_intent() -> dict:
    return {"op": "none", "targets": [], "quantity": None, "confirm": False, "cancel": False}


def _blank_ref() -> dict:
    return {"kind": "none", "index": None, "superlative": None, "name": None}


def _coerce_ref(raw: dict) -> dict:
    out = _blank_ref()
    if not isinstance(raw, dict):
        return out
    kind = raw.get("kind")
    if kind in {"ordinal", "superlative", "pronoun", "name", "all", "none"}:
        out["kind"] = kind
    idx = raw.get("index")
    if isinstance(idx, bool):
        idx = None
    if isinstance(idx, int):
        out["index"] = idx
    sup = raw.get("superlative")
    if sup in {"cheapest", "most_expensive"}:
        out["superlative"] = sup
    name = raw.get("name")
    if isinstance(name, str) and name.strip():
        out["name"] = name.strip()
    return out


def _coerce_intent(raw: dict) -> dict:
    out = _default_intent()
    if not isinstance(raw, dict):
        return out
    op = raw.get("op")
    if op in {"add", "remove", "set_qty", "view", "clear", "undo", "open", "replace", "checkout", "none"}:
        out["op"] = op
    # targets (current shape) or a single legacy ref
    targets = []
    raw_targets = raw.get("targets")
    if isinstance(raw_targets, list):
        for t in raw_targets:
            r = _coerce_ref(t)
            if r["kind"] != "none":
                targets.append(r)
    if not targets:
        r = _coerce_ref(raw.get("ref") or {})
        if r["kind"] != "none":
            targets = [r]
    # "<ordinal> <noun>" ("the second dress", "the first pair") is ONE
    # reference: the noun is the item type, not a separate item. If the parser
    # emitted a positional target AND a bare name target, the name is a
    # qualifier -- drop it so we don't act on it as a second item.
    if any(t["kind"] in ("ordinal", "superlative", "pronoun", "all") for t in targets):
        targets = [t for t in targets if t["kind"] != "name"]
    out["targets"] = targets
    qty = raw.get("quantity")
    if isinstance(qty, bool):
        qty = None  # JSON true/false must not read as 1/0
    if isinstance(qty, int):
        out["quantity"] = qty
    out["confirm"] = bool(raw.get("confirm"))
    out["cancel"] = bool(raw.get("cancel"))
    return out


def _targets_of(intent: dict) -> list[dict]:
    """The list of references in an intent, tolerant of the legacy single-`ref`
    shape (so tests / old callers that pass {ref: {...}} still work)."""
    ts = intent.get("targets")
    if isinstance(ts, list) and ts:
        return [t for t in ts if isinstance(t, dict) and t.get("kind") not in (None, "none")]
    ref = intent.get("ref")
    if isinstance(ref, dict) and ref.get("kind") not in (None, "none"):
        return [ref]
    return []


# Splits a name-target that actually packs several item references into one
# string ("shoes and the dress", "the belt, the hat"). Conservative on
# purpose: splits on comma, "&", and "and the/a/an" -- NOT bare "and" -- so
# a genuine multi-word name like "black and white dress" stays intact. Small
# models often collapse a conjunction into a single target, and this
# recovers it deterministically so a multi-remove doesn't silently drop an
# item.
_CONJ_SPLIT_RE = re.compile(r"\s*(?:,|&|\band\s+the\b|\band\s+an?\b)\s*", re.IGNORECASE)
_LEADING_ARTICLE_RE = re.compile(r"^(?:the|a|an)\s+", re.IGNORECASE)


def _split_conjunct_targets(targets: list[dict]) -> list[dict]:
    out: list[dict] = []
    for t in targets:
        name = t.get("name")
        if t.get("kind") == "name" and name and _CONJ_SPLIT_RE.search(name):
            parts = [p.strip() for p in _CONJ_SPLIT_RE.split(name) if p.strip()]
            if len(parts) > 1:
                for p in parts:
                    p = _LEADING_ARTICLE_RE.sub("", p).strip()
                    if p:
                        out.append({"kind": "name", "index": None, "superlative": None, "name": p})
                continue
        out.append(t)
    return out


# ─────────────────────────── deterministic fast-path ───────────────────────────

_ORD_WORDS = {
    "first": 1,
    "second": 2,
    "third": 3,
    "fourth": 4,
    "fifth": 5,
    "sixth": 6,
    "seventh": 7,
    "eighth": 8,
    "ninth": 9,
    "tenth": 10,
}

# Bulk-add words ("add all", "add everything") and phrasing that qualifies
# WHAT "all" refers to ("all of these", "all from the shown list") without
# naming a real product type -- naming a real noun ("all the shorts") is
# deliberately NOT matched here, that's a name target, not kind="all".
_ALL_WORDS = {"all", "everything"}
_ALL_QUALIFIER_FILLER = {"of", "these", "them", "shown", "list", "from", "the"}
# Words to ignore inside a numeric add/remove command; anything left over that
# ISN'T one of these (or a number/ordinal) means there's a real noun in play
# ("add blue jeans") and we must defer to the LLM instead of fast-pathing.
_FILLER = {
    "to",
    "cart",
    "the",
    "my",
    "our",
    "a",
    "an",
    "of",
    "please",
    "them",
    "it",
    "item",
    "items",
    "number",
    "ones",
    "one",
    "and",
    "also",
    "as",
    "well",
    "in",
    "into",
    "from",
    "pair",
    "pairs",
    "this",
    "that",
    "these",
    "those",
    "me",
    "add",
    "put",
    "buy",
    "take",
    "grab",
    "get",
    "just",
    "then",
}
# A correction / hesitation marker means the customer is self-correcting
# ("the second one, no, the first one") -- the fast-path would wrongly collect
# BOTH numbers, so we bail to the LLM, which is told to honour the last choice.
_CORRECTION_RE = re.compile(
    r"\b(no|not|actually|instead|rather|wait|sorry|nvm|nevermind|scratch)\b|i mean|never mind|make that"
)
# An explicit "put it in the cart" intent, used to guard against the parser
# labelling a bare reference ("the second dress") as an add.
_ADD_VERB_RE = re.compile(
    r"\b(add|buy|take|grab|get|put|purchase|order|checkout|i'?ll take|i'?ll have|throw in|include|want)\b"
)

# "the third one" / "third" / "the 3rd" / "3rd one" -- a bare ordinal
# reference with nothing else in the message. This always means
# cart_action regardless of how the LLM router classifies it: only
# cart_action's own _do_open sets convo["focus"], which a later "add it"
# needs to resolve against. graph.router.route_with_pending uses this to
# force route="cart_action" for this narrow phrasing, the same "cheap
# deterministic backstop next to the LLM classifier" pattern as
# bundle.intent.fast_parse_augment/fast_parse_replace_hint.
_ORDINAL_WORD_VALUES = {
    "first": 1,
    "second": 2,
    "third": 3,
    "fourth": 4,
    "fifth": 5,
    "sixth": 6,
    "seventh": 7,
    "eighth": 8,
    "ninth": 9,
    "tenth": 10,
}
_ORDINAL_WORD_RE = "|".join(_ORDINAL_WORD_VALUES)
_BARE_ORDINAL_RE = re.compile(
    rf"^(?:the\s+)?(?:(\d+)(?:st|nd|rd|th)?|({_ORDINAL_WORD_RE}))\s*(?:one)?[.!]?$",
    re.IGNORECASE,
)


def fast_parse_bare_ordinal(message: str, max_index: Optional[int] = None) -> bool:
    """True for a message that is JUST an ordinal reference and nothing
    else -- see the module note on _BARE_ORDINAL_RE above. Deliberately
    narrow (whole-message match, not a substring search): a message that
    ALSO asks something else about the item ("the third one, what's it made
    of?") is legitimately a chat/product_search question, not a bare
    selection, and must not be forced here.

    `max_index` (optional): when given, the referenced position must fall
    within 1..max_index -- the number of items actually on screen (see
    graph.router.route_with_pending, which passes len(convo["last_shown"])).
    Without this, a message like "450" lexically matches the exact same
    pattern as "4th"/"fourth" (a bare number with an optional ordinal
    suffix) even though no shown list is ever 450 items long -- it's
    virtually always an unrelated bare number typed alone for a different
    reason (e.g. answering "what's your budget?" for an open bundle look),
    not a product reference. A caller with no shown list to bound against
    (max_index=None, or omitted) keeps the old, unbounded behavior."""
    text = message.strip()
    if not text:
        return False
    m = _BARE_ORDINAL_RE.match(text)
    if not m:
        return False
    if max_index is None:
        return True
    if m.group(1) is not None:
        return 1 <= int(m.group(1)) <= max_index
    return _ORDINAL_WORD_VALUES[m.group(2).lower()] <= max_index


# "open <full shown item name>" -- classify_route can read a full product
# name after "open" as a fresh product_search query rather than a reference
# to an item that was just shown, since there's no cart_action example
# covering "open by full name" the way there is for "open the second one"
# by ordinal. Only cart_action's own _do_open sets convo["focus"], so a
# product_search misfire here leaves a same-session "I'll buy it" with
# nothing to resolve the pronoun against.
#
# Requires TWO OR MORE words matching a shown title, not a single word:
# "open shorts" or "show me shorts" is far more likely a generic category
# browse than a reference to one specific shown item. Also narrower on the
# VERB than fast_parse_bare_ordinal: only "open"/"open up", NOT "show me" --
# "show me X" overlaps with genuine new-search phrasing (see ROUTER_PROMPT's
# product_search examples), whereas "open X" has no such competing meaning
# in this catalog's UX.
_OPEN_VERB_RE = re.compile(r"^(?:ok(?:ay)?[,! ]+)?(?:please[, ]+)?open(?:\s+up)?\b(.*)$", re.IGNORECASE)


def fast_parse_open_by_name(message: str, shown: list[dict]) -> bool:
    """True for "open <name>" where <name> is at least two words, all of
    which appear in one of `shown`'s titles -- see the module note above
    for why the verb and word-count restrictions exist. Requires `shown`
    to be non-empty: with nothing shown there's no title to check against,
    and no misroute this specifically guards against either."""
    if not shown:
        return False
    m = _OPEN_VERB_RE.match((message or "").strip())
    if not m:
        return False
    rest = _strip_punct(m.group(1))
    rest = _LEADING_ARTICLE_RE.sub("", rest).strip().lower()
    words = rest.split()
    if len(words) < 2:
        return False
    for p in shown:
        title_lc = str(p.get("title") or "").lower()
        if title_lc and all(w in title_lc for w in words):
            return True
    return False


# "change/swap/replace/switch <item> (for/to/on) (an)other / a different one /
# something else" -- a request to swap ONE piece of the last bundle for a
# different one. Deterministic and kept OUT of the LLM parser on purpose:
# it drives a real solver call (bundle.edit.run_bundle_replace_turn), so a
# misfire here is more costly than a misfire on add/remove.
#
# The courtesy-prefix and tail matching below avoid a single regex built
# from several adjacent, independently-optional groups over the same
# separator characters, which can force the engine to try many ways to
# split a long run of them: the courtesy prefix is stripped via a loop over
# one small regex per iteration, and the tail via plain token slicing (no
# regex at all).
_COURTESY_RE = re.compile(
    r"^(ok(?:ay)?|please|can you|could you|i'?d like to|i want to|i'?ll|i'?m ready to|let'?s|just)\b[,! ]*"
)
_REPLACE_VERB_RE = re.compile(r"^(change|swap|replace|switch)\b(.*)$")

_TAIL_CONNECTOR_WORDS = {"on", "for", "to", "with"}
_TAIL_ARTICLE_WORDS = {"a", "an"}
_TAIL_KEYWORDS = {"other", "another", "different"}
_TAIL_FILLER_NOUNS = {"one", "pair", "item"}


def _strip_courtesy(s: str) -> str:
    """Strip leading politeness/filler words one at a time via a loop over a
    small fixed regex, rather than a single regex with many chained
    optional groups -- see the note above _REPLACE_VERB_RE."""
    while True:
        m = _COURTESY_RE.match(s)
        if not m:
            return s
        s = s[m.end() :]


def _strip_replace_tail(rest: str) -> str:
    """Strip a trailing '(on/for/to/with) (a/an) other/another/different
    (one/pair/item)' or 'something else' from a replace target, via plain
    token slicing -- no regex, so no backtracking concern at all."""
    tokens = rest.split()
    if len(tokens) >= 2 and tokens[-2].lower() == "something" and tokens[-1].lower() == "else":
        tokens = tokens[:-2]
    else:
        if tokens and tokens[-1].lower() in _TAIL_FILLER_NOUNS:
            tokens = tokens[:-1]
        if tokens and tokens[-1].lower() in _TAIL_KEYWORDS:
            tokens = tokens[:-1]
            if tokens and tokens[-1].lower() in _TAIL_ARTICLE_WORDS:
                tokens = tokens[:-1]
    if tokens and tokens[-1].lower() in _TAIL_CONNECTOR_WORDS:
        tokens = tokens[:-1]
    return " ".join(tokens)


def _has_add_verb(message: str) -> bool:
    return bool(_ADD_VERB_RE.search((message or "").lower()))


_VERB_RE = re.compile(
    r"^(?:ok(?:ay)?[,! ]+)?(?:please[, ]+)?(?:can you[, ]+)?(?:could you[, ]+)?"
    r"(?:i'?d like to[, ]+)?(?:i want to[, ]+)?(?:let'?s[, ]+)?(?:just[, ]+)?"
    r"(add|put|buy|take|grab|get|remove|delete|drop)\b(.*)$"
)

# A finalize-the-purchase phrase with no item named -- "checkout", "place my
# order", "ring me up". Matched against the string after _strip_courtesy.
_CHECKOUT_VERB_RE = re.compile(
    r"^(?:check\s?out|complete (?:my |the )?(?:order|purchase)|"
    r"finalize (?:my |the )?(?:order|purchase)|place (?:my |the )?order|ring me up)\b(.*)$"
)


def _is_bare_checkout(s: str) -> bool:
    m = _CHECKOUT_VERB_RE.match(_strip_courtesy(s))
    if not m:
        return False
    rest_tokens = [t for t in _strip_punct(m.group(1)).replace(",", " ").split() if t]
    return all(t in _FILLER for t in rest_tokens)


def _strip_punct(s: str) -> str:
    return s.strip().strip(".!?,").strip()


def _is_bulk_all(rest: str) -> bool:
    """True when the only substantive content left in `rest` is 'all' /
    'everything' -- e.g. 'all into cart', 'all of these', 'everything',
    'all from the shown list'. False if a real product noun remains ('all
    the shorts' has a noun -- that's a name target, not this), so the caller
    still defers to the LLM for anything that isn't a bare bulk reference."""
    tokens = [t.strip(".!?,") for t in rest.replace(",", " ").split()]
    content = [t for t in tokens if t and t not in _FILLER and t not in _ALL_QUALIFIER_FILLER]
    return bool(content) and all(t in _ALL_WORDS for t in content)


def _extract_ordinals(rest: str) -> Optional[list[int]]:
    """Parse the tail of an add/remove command into a list of 1-based item
    indices (negative = from the end). Returns None if any non-filler,
    non-numeric word appears -- that signals a real product noun, so the caller
    should defer to the LLM rather than guess."""
    rest = rest.replace("#", " ").replace(",", " ").replace("&", " and ")
    idxs: list[int] = []
    for tok in rest.split():
        tok = tok.strip(".!?").lower()
        if not tok or tok in _FILLER:
            continue
        m = re.fullmatch(r"(\d+)(?:st|nd|rd|th)?", tok)
        if m:
            v = int(m.group(1))
            if v <= 0:
                return None
            idxs.append(v)
            continue
        if tok in _ORD_WORDS:
            idxs.append(_ORD_WORDS[tok])
            continue
        if tok in ("last", "final"):
            idxs.append(-1)
            continue
        return None  # a real word (product noun) -> not a pure numeric command
    return idxs


def _fast_parse(message: str) -> Optional[dict]:
    """Deterministic parse for the common, unambiguous commands. Returns a full
    intent dict, or None to fall through to the LLM."""
    s = _strip_punct((message or "").lower())
    if not s:
        return None

    has_mut_verb = bool(re.search(r"\b(add|put|buy|remove|delete|drop|clear|empty|reset|undo)\b", s))
    has_digit = bool(re.search(r"\d", s))

    # checkout (before the view check below, else "check out my cart" would
    # match "cart" with no mutation verb and be read as "view")
    if _is_bare_checkout(s):
        return {**_default_intent(), "op": "checkout"}

    # view: any cart mention that isn't a mutation and has no item reference
    if "cart" in s and not has_mut_verb and not has_digit:
        return {**_default_intent(), "op": "view"}
    if re.search(r"\bhow much\b.*\b(cart|total|altogether|in total)\b", s) or re.fullmatch(r"(cart )?total\??", s):
        return {**_default_intent(), "op": "view"}

    # clear
    if re.search(r"\b(clear|empty|reset)\b.*\bcart\b", s) or re.search(r"\bremove everything\b", s):
        return {**_default_intent(), "op": "clear"}

    # undo
    if s in {
        "undo",
        "undo that",
        "undo the last thing",
        "revert",
        "never mind",
        "nevermind",
        "cancel that",
    } or re.fullmatch(r"undo\b.*", s):
        return {**_default_intent(), "op": "undo"}

    # add / remove by item number(s)
    m = _VERB_RE.match(s)
    if m:
        verb, rest = m.group(1), m.group(2)
        op = "remove" if verb in {"remove", "delete", "drop"} else "add"
        # a quantity phrase ("2 more", "x2", "two of them") is NOT an item number
        if re.search(r"\b(more|extra|each|another)\b", rest) or re.search(r"\bx\s*\d", rest):
            return None
        # self-correction ("the second one, no, the first one") -> let the LLM
        # decide (it honours the last choice); the fast-path would take both.
        if _CORRECTION_RE.search(rest):
            return None
        # "add all (of these/them/the shown list)" / "add everything" -- a
        # bare bulk reference with no real product noun. Checked before
        # ordinal extraction so it doesn't fall through to the LLM (or worse,
        # get silently dropped as an unrecognised word).
        if op == "add" and _is_bulk_all(rest):
            all_targets = [{"kind": "all", "index": None, "superlative": None, "name": None}]
            return {"op": op, "targets": all_targets, "quantity": None, "confirm": False, "cancel": False}
        idxs = _extract_ordinals(rest)
        if idxs:
            targets = [{"kind": "ordinal", "index": i, "superlative": None, "name": None} for i in idxs]
            return {"op": op, "targets": targets, "quantity": None, "confirm": False, "cancel": False}

    # change/swap/replace/switch <item> (for/to/on) (an)other -- one target,
    # resolved the same way "remove the shoes" resolves its target (ordinal
    # first, else a name). No verb -> not a replace at all, defer to LLM.
    m = _REPLACE_VERB_RE.match(_strip_courtesy(s))
    if m:
        rest = _strip_replace_tail(m.group(2).strip())
        rest = _LEADING_ARTICLE_RE.sub("", rest).strip()
        if rest:
            idxs = _extract_ordinals(rest)
            if idxs:
                targets = [{"kind": "ordinal", "index": idxs[0], "superlative": None, "name": None}]
            else:
                targets = [{"kind": "name", "index": None, "superlative": None, "name": rest}]
        else:
            # "switch it for something else", "change to a different one" --
            # no noun left after stripping the verb and the generic tail;
            # refers to whatever's currently in focus.
            targets = [{"kind": "pronoun", "index": None, "superlative": None, "name": None}]
        return {"op": "replace", "targets": targets, "quantity": None, "confirm": False, "cancel": False}
    return None


# ─────────────────────────── LLM parser ───────────────────────────

_PARSER_SYSTEM = """You convert a retail shopping customer's latest message into a strict JSON cart intent. You ONLY classify intent. You never see prices, never compute anything, never invent products.

Output ONLY a JSON object, no prose, no markdown fences:
{
  "op": "add" | "remove" | "set_qty" | "view" | "clear" | "undo" | "open" | "checkout" | "none",
  "targets": [ { "kind": "ordinal"|"superlative"|"pronoun"|"name"|"all"|"none",
                 "index": <int or null>,          // ordinal: 1 = first shown; negative counts from the end (-1 last)
                 "superlative": "cheapest"|"most_expensive"|null,
                 "name": <string or null> } ],    // name: the product words/type, e.g. "shoes", "blue jeans"
  "quantity": <int or null>,   // units for add/remove/set_qty; null = unspecified
  "confirm": <true|false>,     // customer is saying yes / confirming a previous question
  "cancel": <true|false>       // customer is saying no / cancelling / objecting
}

targets is a LIST -- one entry per item the customer refers to. "add the first and the third" -> two ordinal targets. Most messages have exactly one target; "view"/"clear"/"undo"/"none" have an empty list.

How to fill a target:
- A position ("the first one", "second", "the last one") -> ordinal (index 1, 2, -1). Bare numbers that pick a shown card ("add 2", "1 and 3") -> ordinal(s), NOT quantity.
- An ordinal followed by a TYPE noun ("the second dress", "the first pair") is ONE ordinal target -- the noun is the item type, not a second item. Do NOT also emit a name target for it.
- "the cheapest" / "the most expensive" -> superlative.
- A bare pronoun with NO noun ("it", "that", "them", "these") -> pronoun.
- EVERY currently shown item, with no specific one picked out ("add all of these", "add all into cart", "add everything", "all of them", "add all 6 items") -> all (no index/name needed). Only use this when the customer means the WHOLE shown set -- "all the shorts" names a specific product type instead (-> name: "shorts"), it isn't kind="all".
- A product type or name, INCLUDING a demonstrative + noun ("the shoes", "this dress", "those sandals", "blue jeans") -> name, with the noun/phrase in "name" (e.g. "shoes", "dress", "blue jeans").

quantity vs item number: a lone number is an item number (ordinal). Quantity is only when the customer says how MANY ("two of them", "2 more", "x3", "a couple").

op:
- add: put item(s) in the cart. Use ONLY when the customer clearly wants it added/bought -- there is an add/buy verb ("add the first one", "add 1 and 2", "I'll take it", "buy the second dress"). A bare reference with NO such verb is NOT add.
- open: look at / select / point to a shown item WITHOUT buying -- a bare reference with no add or remove verb ("the second one", "that dress", "i mean the second dress", "show me the first one", "open the second one"). When in doubt between add and open, choose open (it doesn't change the cart) -- EXCEPT for kind="all": there's no sensible way to "open" every item at once, so a bare "all"/"everything" (even without an add verb) should be add, not open, unless the customer explicitly asks to just SEE them ("show me all of them" -> open is fine there too, since it's an explicit view request, not a name for "open" to act on one item).
- remove: take out / reduce ("remove the shoes", "remove one", "take out item 2").
- replace: swap ONE shown item for a different one -- "change/swap/replace/switch X (for/to) something else / another one" ("change the ballet flats for something else", "swap the hat"). This is NOT remove (the customer wants a substitute, not to just drop it) and NOT add. Most phrasings of this are already caught before you see them; only use this op if the customer clearly wants a substitute for one specific item.
- set_qty: set an exact quantity ("make it 3").
- view: show the cart or a total ("what's in my cart", "how much altogether").
- clear: empty the cart.
- undo: reverse the last change ("undo that", "I didn't ask you to add that").
- checkout: finalize the purchase / place the order for whatever is currently
  in the cart -- "checkout", "check out", "place my order", "complete my
  purchase", "I'm ready to check out", "ring me up". No specific product is
  named. If the message ALSO names a specific item ("order the red dress",
  "check out this jacket"), that's add or open instead -- judge by whether a
  product is named, not by the presence of the word "order"/"checkout" alone.
- none: no cart action -- negation ("don't add anything"), irrealis ("I'd take it but..."), sarcasm, bare acknowledgements.

Honour the LAST choice on self-correction. Ignore filler, disfluency, ALL-CAPS. confirm/cancel matter mainly when a question is pending."""

_PARSER_EXAMPLES = [
    ("add the first one", {"op": "add", "targets": [{"kind": "ordinal", "index": 1}]}),
    ("add 1 and 2", {"op": "add", "targets": [{"kind": "ordinal", "index": 1}, {"kind": "ordinal", "index": 2}]}),
    (
        "add the first and the third",
        {"op": "add", "targets": [{"kind": "ordinal", "index": 1}, {"kind": "ordinal", "index": 3}]},
    ),
    ("add the second one, no, the first one", {"op": "add", "targets": [{"kind": "ordinal", "index": 1}]}),
    ("add zero pairs of the first one", {"op": "add", "targets": [{"kind": "ordinal", "index": 1}], "quantity": 0}),
    ("add the cheapest one", {"op": "add", "targets": [{"kind": "superlative", "superlative": "cheapest"}]}),
    ("add all of these", {"op": "add", "targets": [{"kind": "all"}]}),
    ("add everything", {"op": "add", "targets": [{"kind": "all"}]}),
    ("ok add all into cart", {"op": "add", "targets": [{"kind": "all"}]}),
    ("all from the shown list", {"op": "add", "targets": [{"kind": "all"}]}),
    ("show me all of them", {"op": "open", "targets": [{"kind": "all"}]}),
    ("I'll take it", {"op": "add", "targets": [{"kind": "pronoun"}], "quantity": 1}),
    ("add two of those", {"op": "add", "targets": [{"kind": "pronoun"}], "quantity": 2}),
    ("remove the shoes", {"op": "remove", "targets": [{"kind": "name", "name": "shoes"}]}),
    (
        "remove the shoes and the dress",
        {"op": "remove", "targets": [{"kind": "name", "name": "shoes"}, {"kind": "name", "name": "dress"}]},
    ),
    ("remove this dress from my cart", {"op": "remove", "targets": [{"kind": "name", "name": "dress"}]}),
    ("take out item 2", {"op": "remove", "targets": [{"kind": "ordinal", "index": 2}]}),
    ("remove one", {"op": "remove", "targets": [{"kind": "pronoun"}], "quantity": 1}),
    ("could you find a different hat for this look", {"op": "replace", "targets": [{"kind": "name", "name": "hat"}]}),
    ("add blue jeans", {"op": "add", "targets": [{"kind": "name", "name": "blue jeans"}]}),
    (
        "add the shoes and the dress",
        {"op": "add", "targets": [{"kind": "name", "name": "shoes"}, {"kind": "name", "name": "dress"}]},
    ),
    ("the second one", {"op": "open", "targets": [{"kind": "ordinal", "index": 2}]}),
    ("i mean the second dress", {"op": "open", "targets": [{"kind": "ordinal", "index": 2}]}),
    ("buy the second dress", {"op": "add", "targets": [{"kind": "ordinal", "index": 2}]}),
    ("make it 3", {"op": "set_qty", "targets": [{"kind": "pronoun"}], "quantity": 3}),
    ("what's in my cart?", {"op": "view", "targets": []}),
    ("checkout", {"op": "checkout", "targets": []}),
    ("place my order", {"op": "checkout", "targets": []}),
    ("I'm ready to check out", {"op": "checkout", "targets": []}),
    ("order the red dress", {"op": "add", "targets": [{"kind": "name", "name": "red dress"}]}),
    ("undo that", {"op": "undo", "targets": []}),
    ("I didn't ask you to add that", {"op": "undo", "targets": [], "cancel": True}),
    ("don't add anything yet", {"op": "none", "targets": []}),
    ("yes", {"op": "none", "targets": [], "confirm": True}),
    ("no", {"op": "none", "targets": [], "cancel": True}),
]


def _extract_json(raw: str) -> Optional[dict]:
    raw = (raw or "").strip()
    if "{" in raw and "}" in raw:
        raw = raw[raw.index("{") : raw.rindex("}") + 1]
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else None
    except (json.JSONDecodeError, ValueError):
        return None


def _build_parser_messages(message: str, convo: dict, cart: dict) -> list[dict]:
    shown = convo.get("last_shown") or []
    ctx = (
        f"State: shown_items={len(shown)}, has_focus={bool(convo.get('focus'))}, "
        f"cart_lines={len((cart or {}).get('items') or [])}, "
        f"pending={(convo.get('pending') or {}).get('kind') or 'none'}."
    )
    messages = [{"role": "system", "content": _PARSER_SYSTEM + "\n" + ctx}]
    for text, obj in _PARSER_EXAMPLES:
        messages.append({"role": "user", "content": text})
        messages.append({"role": "assistant", "content": json.dumps(obj)})
    messages.append({"role": "user", "content": message or ""})
    return messages


async def parse_intent(message: str, convo: dict, cart: dict) -> dict:
    """Fast-path first; LLM only for what the fast-path can't settle. On a
    non-JSON LLM reply, retry once, then mark the intent unparsed so the caller
    asks the customer to clarify (rather than silently doing nothing)."""
    fast = _fast_parse(message)
    if fast is not None:
        return fast

    messages = _build_parser_messages(message, convo, cart)
    try:
        raw = await chat_completion(messages, temperature=0.0)
    except Exception:
        log.exception("cart: intent parse call failed")
        return {**_default_intent(), "unparsed": True}

    parsed = _extract_json(raw)
    if parsed is None:
        # Retry once with an even blunter instruction; small models occasionally
        # wrap or preface the JSON despite the "JSON only" rule.
        try:
            raw = await chat_completion(
                messages + [{"role": "user", "content": "Respond with ONLY the JSON object, nothing else."}],
                temperature=0.0,
            )
            parsed = _extract_json(raw)
        except Exception:
            log.exception("cart: intent parse retry failed")
            parsed = None

    if parsed is None:
        log.warning("cart: intent parse returned non-JSON after retry; will ask to clarify")
        return {**_default_intent(), "unparsed": True}
    return _coerce_intent(parsed)
