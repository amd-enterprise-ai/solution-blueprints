# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""The actual work of a cart turn, once cart.turn.run_cart_turn has parsed the
intent and dispatched on its `op`:

  * reply templates    -- render_cart, _added_reply, _clarify_text -- a
                           TEMPLATED confirmation built from the returned
                           cart, never LLM prose (prices come from the cart
                           snapshot, so a cart turn can't misquote them).
  * cart helpers        -- thin wrappers around as_session_client's cart API
                           (add/remove/undo), plus shaping a cart's lines as
                           product-like dicts so cart.resolver can treat
                           the cart and the shown set uniformly.
  * op handlers          -- _do_add / _do_remove / _do_set_qty / _do_open /
                           _do_replace / _do_checkout: resolve the parsed
                           target(s) against the right scope and execute.
                           _do_remove's scope is the CART, but a single named
                           target that isn't in the cart gets one more chance
                           before reporting "not found": _bundle_drop_fallback
                           checks whether it's a piece of convo["last_bundle"]
                           instead (a proposed-but-not-yet-confirmed look)
                           and, if so, hands off to
                           bundle.edit.run_bundle_drop_turn -- same idea as
                           _do_replace's existing hand-off to
                           run_bundle_replace_turn, just for a removal
                           instead of a substitution.
  * _handle_pending      -- resolves an outstanding disambiguation ("which
                           one?") or confirmation ("add it?" / "checkout?")
                           from a PRIOR turn, or returns None to signal a
                           topic change.

pending (in conversational state) carries three multi-turn flows:
  * disambiguate     -- several matches -> ask which; next turn resolves
                         against the stored candidates.
  * confirm          -- an add resolved by product-search -> name + price,
                         wait "yes".
  * checkout_confirm -- show the cart + total, wait "yes"/"no".
last_mutation drives undo; a batch add/remove records every line it touched.
"""

import logging
from typing import Optional

import as_product_client as product_client
import as_session_client as session_client
from as_config import SEARCH_TOP_K
from bundle.edit import run_bundle_drop_turn, run_bundle_replace_turn

from .common import _MAX_QTY, CartTurn, _first_sentence, _money, slim_product, turn
from .intent import _split_conjunct_targets, _targets_of
from .resolver import Resolution, resolve_target

log = logging.getLogger("assistant-server")

# ─────────────────────────── reply templates ───────────────────────────


def render_cart(cart: dict, *, total_only: bool = False) -> str:
    items = cart.get("items") or []
    if not items:
        return "Your cart is empty."
    currency = cart.get("currency")
    subtotal = cart.get("subtotal")
    if total_only:
        return f"Your cart total is {_money(subtotal, currency)} across {cart.get('item_count', 0)} item(s)."
    lines = [
        f"{i}. {it['quantity']}× {it.get('title') or it['sku']} — {_money(it.get('line_total'), it.get('currency'))}"
        for i, it in enumerate(items, 1)
    ]
    lines.append(f"Subtotal: {_money(subtotal, currency)}")
    return "Here's your cart:\n" + "\n".join(lines)


def _names(products: list[dict]) -> str:
    return ", ".join(f"**{p.get('title') or p.get('id')}**" for p in products)


def _added_reply(products: list[dict], cart: dict, notes: list[str]) -> str:
    if len(products) == 1:
        p = products[0]
        price = _money(p.get("price"), p.get("currency") or cart.get("currency"))
        head = f"Added **{p.get('title') or p.get('id')}** ({price}) to your cart."
    else:
        head = f"Added {_names(products)} to your cart."
    head += (
        f" You now have {cart.get('item_count', 0)} item(s), subtotal "
        f"{_money(cart.get('subtotal'), cart.get('currency'))}."
    )
    if notes:
        head += " Note: " + "; ".join(notes) + "."
    return head


def _checkout_confirm_text(cart: dict) -> str:
    return (
        render_cart(cart) + f"\n\nReady to place this order for {_money(cart.get('subtotal'), cart.get('currency'))}? "
        'Say "yes" to confirm, or "no" to keep shopping.'
    )


def _clarify_text(reason: str, scope: list[dict], candidates: list[dict]) -> str:
    if reason == "disambiguate" and candidates:
        opts = []
        for i, c in enumerate(candidates, 1):
            label = c.get("title") or c.get("id")
            desc = _first_sentence(c.get("description"), 70)
            opts.append(f"{i}) {label}" + (f" — {desc}" if desc else ""))
        return "I found a few that match: " + "; ".join(opts) + ". Which one would you like?"
    if reason == "out_of_range":
        return f"I've only shown you {len(scope)} item(s) so far — which one did you mean?"
    if reason == "nothing":
        return "I haven't shown you any products yet. What are you looking for?"
    if reason == "dangling":
        return "Which item did you mean?"
    return 'Could you tell me which item you mean? You can use its number, e.g. "add 1".'


# ─────────────────────────── cart helpers ───────────────────────────


def _cart_qty(cart: dict, sku: str) -> int:
    for it in cart.get("items") or []:
        if it["sku"] == sku:
            return it["quantity"]
    return 0


def _cart_item(cart: dict, sku: str) -> Optional[dict]:
    for it in cart.get("items") or []:
        if it["sku"] == sku:
            return it
    return None


def _cart_as_products(cart: dict) -> list[dict]:
    """Present cart lines as product-like dicts so the resolver treats the cart
    and the shown set uniformly. category/style/description come from the line's
    metadata when present; title alone is enough for the synonym matcher."""
    out = []
    for it in cart.get("items") or []:
        meta = it.get("metadata") or {}
        out.append(
            {
                "id": it["sku"],
                "title": it.get("title"),
                "price": it.get("unit_price"),
                "currency": it.get("currency"),
                "image_url": it.get("image_url"),
                "category": meta.get("category"),
                "style": meta.get("style"),
                "description": meta.get("description"),
            }
        )
    return out


def _cart_meta(product: dict) -> dict | None:
    """Attribute snapshot stored on a cart line so a later remove can match it
    by type/attribute (colour/material live in the description)."""
    meta = {k: product.get(k) for k in ("category", "style", "brand", "description") if product.get(k)}
    return meta or None


async def _add_one(session_id: str, product: dict, n: int, cart: dict) -> tuple[dict, dict]:
    prev = _cart_qty(cart, product["id"])
    cart = await session_client.add_item(
        session_id,
        sku=product["id"],
        quantity=n,
        title=product.get("title"),
        unit_price=product.get("price"),
        currency=product.get("currency"),
        image_url=product.get("image_url"),
        metadata=_cart_meta(product),
    )
    return cart, {"sku": product["id"], "prev_quantity": prev, "added": n}


async def _remove_line(session_id: str, product: dict, cart: dict) -> tuple[dict, Optional[dict]]:
    sku = product["id"]
    prev = _cart_qty(cart, sku)
    if prev == 0:
        return cart, None
    existing = _cart_item(cart, sku) or {}
    snap = {
        "sku": sku,
        "quantity": prev,
        "title": existing.get("title") or product.get("title"),
        "unit_price": existing.get("unit_price"),
        "currency": existing.get("currency"),
        "image_url": existing.get("image_url"),
        "metadata": existing.get("metadata"),
    }
    cart = await session_client.remove_item(session_id, sku)
    return cart, snap


async def _apply_undo(session_id: str, m: dict) -> dict:
    op = m.get("op")
    if op == "add":
        items = m.get("items") or (
            [{"sku": m["sku"], "prev_quantity": m.get("prev_quantity", 0)}] if m.get("sku") else []
        )
        cart = None
        for it in items:
            prev = int(it.get("prev_quantity") or 0)
            if prev <= 0:
                cart = await session_client.remove_item(session_id, it["sku"])
            else:
                cart = await session_client.set_quantity(session_id, it["sku"], prev)
                if cart is None:
                    cart = await session_client.get_cart(session_id)
        return cart if cart is not None else await session_client.get_cart(session_id)
    if op in {"remove", "clear"}:
        items = m.get("items") or ([m["item"]] if m.get("item") else [])
        cart = None
        for it in items:
            cart = await session_client.add_item(
                session_id,
                sku=it["sku"],
                quantity=int(it.get("quantity") or 1),
                title=it.get("title"),
                unit_price=it.get("unit_price"),
                currency=it.get("currency"),
                image_url=it.get("image_url"),
                metadata=it.get("metadata"),
            )
        return cart if cart is not None else await session_client.get_cart(session_id)
    if op == "set_qty":
        prev = int(m.get("prev_quantity") or 0)
        if prev <= 0:
            return await session_client.remove_item(session_id, m["sku"])
        updated = await session_client.set_quantity(session_id, m["sku"], prev)
        return updated if updated is not None else await session_client.get_cart(session_id)
    return await session_client.get_cart(session_id)


# ─────────────────────────── op handlers ───────────────────────────


async def _do_add(session_id, intent, shown, focus, cart, convo, trace, timings):
    targets = _split_conjunct_targets(_targets_of(intent))
    if not targets:
        return turn(_clarify_text("dangling", shown, []), cart, convo)
    n = 1 if intent.get("quantity") is None else intent["quantity"]
    if n <= 0:
        return turn("Okay, I'll leave the cart as it is.", cart, convo)
    n = min(n, _MAX_QTY)

    # "add all" / "add everything (shown)" -- the customer means the WHOLE
    # shown set, not one product to resolve. Handled up front rather than as
    # a per-target resolution case, since it isn't "one item to find" --
    # it's "every item currently on screen".
    if any(t.get("kind") == "all" for t in targets):
        if not shown:
            return turn("I haven't shown you anything yet to add. What are you looking for?", cart, convo)
        mutations = []
        for p in shown:
            cart, mut = await _add_one(session_id, p, n, cart)
            mutations.append(mut)
        convo["focus"] = slim_product(shown[-1])
        convo["last_mutation"] = {"op": "add", "items": mutations}
        return turn(_added_reply(shown, cart, []), cart, convo)

    single = len(targets) == 1

    resolved: list[dict] = []
    notes: list[str] = []
    for t in targets:
        res = await resolve_target(t, shown, focus, allow_llm=False)
        if res.product is not None:
            resolved.append(res.product)
            continue
        if single:
            if res.reason == "not_found" and t.get("kind") == "name":
                return await _resolve_by_name(session_id, intent, convo, cart, trace, timings)
            if res.reason == "disambiguate":
                convo["pending"] = {
                    "kind": "disambiguate",
                    "op": "add",
                    "quantity": intent.get("quantity"),
                    "candidates": [slim_product(c) for c in res.candidates],
                }
                return turn(_clarify_text("disambiguate", shown, res.candidates), cart, convo)
            return turn(_clarify_text(res.reason or "unclear", shown, []), cart, convo)
        notes.append(_note_for(t, res))

    if not resolved:
        return turn(
            _clarify_text("unclear", shown, []) if not notes else "I couldn't add those: " + "; ".join(notes) + ".",
            cart,
            convo,
        )

    mutations = []
    for p in resolved:
        cart, mut = await _add_one(session_id, p, n, cart)
        mutations.append(mut)
    convo["focus"] = slim_product(resolved[-1])
    convo["last_mutation"] = {"op": "add", "items": mutations}
    return turn(_added_reply(resolved, cart, notes), cart, convo)


async def _do_remove(session_id, intent, shown, focus, cart, convo, trace=None, timings=None):
    targets = _split_conjunct_targets(_targets_of(intent))
    scope = _cart_as_products(cart)
    single = len(targets) == 1

    if not targets:
        # bare "remove": only unambiguous if the cart holds exactly one line
        if len(scope) == 1:
            targets = [{"kind": "ordinal", "index": 1, "superlative": None, "name": None}]
            single = True
        else:
            return turn("Which item would you like to remove?", cart, convo)

    qty = intent.get("quantity")

    # single decrement ("remove one", "remove 2 of the shoes")
    if single and qty is not None:
        res = await resolve_target(targets[0], scope, focus, allow_llm=True, trace=trace)
        if res.product is None:
            if targets[0].get("kind") == "name" and res.reason == "not_found":
                bundle_turn = await _bundle_drop_fallback(session_id, targets[0], convo, cart, trace, timings)
                if bundle_turn is not None:
                    return bundle_turn
            return _resolve_remove_miss(res, scope, cart, convo, targets[0])
        sku = res.product["id"]
        prev = _cart_qty(cart, sku)
        if prev == 0:
            return turn(f"**{res.product.get('title') or sku}** isn't in your cart.", cart, convo)
        new_q = prev - max(qty, 0)
        title = (_cart_item(cart, sku) or {}).get("title") or res.product.get("title") or sku
        if new_q > 0:
            updated = await session_client.set_quantity(session_id, sku, new_q)
            cart = updated if updated is not None else cart
            convo["last_mutation"] = {"op": "set_qty", "sku": sku, "prev_quantity": prev}
            return turn(f"Updated **{title}** to {new_q}. " + render_cart(cart), cart, convo)
        # clamp to a full removal
        cart, snap = await _remove_line(session_id, res.product, cart)
        convo["last_mutation"] = {"op": "remove", "items": [snap]} if snap else None
        return turn(f"Removed **{title}** from your cart. " + render_cart(cart), cart, convo)

    # remove whole line(s)
    removed, snaps, notes = [], [], []
    for t in targets:
        res = await resolve_target(t, scope, focus, allow_llm=True, trace=trace)
        if res.product is None:
            if single:
                if t.get("kind") == "name" and res.reason == "not_found":
                    bundle_turn = await _bundle_drop_fallback(session_id, t, convo, cart, trace, timings)
                    if bundle_turn is not None:
                        return bundle_turn
                return _resolve_remove_miss(res, scope, cart, convo, t)
            # batch remove: deliberately NOT attempted here -- see
            # _bundle_drop_fallback's docstring for why a partial hand-off
            # mid-batch is left as a known gap rather than guessed at.
            notes.append(_note_for(t, res))
            continue
        cart, snap = await _remove_line(session_id, res.product, cart)
        if snap is None:
            notes.append(f"'{res.product.get('title') or res.product.get('id')}' isn't in your cart")
            continue
        removed.append(snap["title"] or snap["sku"])
        snaps.append(snap)

    if not removed:
        return turn(
            "I couldn't remove that: " + "; ".join(notes) + "." if notes else "Nothing was removed.", cart, convo
        )
    convo["last_mutation"] = {"op": "remove", "items": snaps}
    names = ", ".join(f"**{t}**" for t in removed)
    tail = (" Note: " + "; ".join(notes) + ".") if notes else ""
    return turn(f"Removed {names} from your cart.{tail} " + render_cart(cart), cart, convo)


def _resolve_remove_miss(res, scope, cart, convo, target):
    if res.reason == "disambiguate":
        convo["pending"] = {
            "kind": "disambiguate",
            "op": "remove",
            "quantity": None,
            "candidates": [slim_product(c) for c in res.candidates],
        }
        return turn(_clarify_text("disambiguate", scope, res.candidates), cart, convo)
    if res.reason == "dangling":
        return turn("Which item did you mean?", cart, convo)
    if not scope:
        return turn("Your cart is empty.", cart, convo)
    label = target.get("name") or "that"
    return turn(f'I don\'t have "{label}" in your cart.', cart, convo)


async def _do_set_qty(session_id, intent, shown, focus, cart, convo):
    targets = _targets_of(intent)
    qty = intent.get("quantity")
    if not targets:
        return turn("Which item's quantity would you like to change?", cart, convo)
    if qty is None:
        return turn("What quantity would you like?", cart, convo)
    # resolve against the cart first (setting an existing line), else the shown set
    res = await resolve_target(targets[0], _cart_as_products(cart), focus, allow_llm=True)
    if res.product is None:
        res = await resolve_target(targets[0], shown, focus, allow_llm=False)
    if res.product is None:
        return turn(_clarify_text(res.reason or "unclear", shown, res.candidates), cart, convo)
    sku = res.product["id"]
    title = res.product.get("title") or sku
    prev = _cart_qty(cart, sku)
    if qty <= 0:
        if prev == 0:
            return turn(f"**{title}** isn't in your cart.", cart, convo)
        cart, snap = await _remove_line(session_id, res.product, cart)
        convo["last_mutation"] = {"op": "remove", "items": [snap]} if snap else None
        return turn(f"Removed **{title}** from your cart. " + render_cart(cart), cart, convo)
    qty = min(qty, _MAX_QTY)
    updated = await session_client.set_quantity(session_id, sku, qty)
    if updated is None:
        cart, _ = await _add_one(session_id, res.product, qty, cart)
    else:
        cart = updated
    convo["focus"] = slim_product(res.product)
    convo["last_mutation"] = {"op": "set_qty", "sku": sku, "prev_quantity": prev}
    return turn(f"Set **{title}** to {qty}. " + render_cart(cart), cart, convo)


async def _do_open(session_id, intent, shown, focus, cart, convo):
    targets = _targets_of(intent)
    if not targets:
        return turn(_clarify_text("dangling", shown, []), cart, convo)
    if any(t.get("kind") == "all" for t in targets):
        if not shown:
            return turn("I haven't shown you anything yet. What are you looking for?", cart, convo)
        lines = [
            f"{i}. {p.get('title') or p.get('id')} — {_money(p.get('price'), p.get('currency'))}"
            for i, p in enumerate(shown, 1)
        ]
        return turn("Here's everything currently shown:\n" + "\n".join(lines), cart, convo)
    res = await resolve_target(targets[0], shown, focus, allow_llm=False)
    if res.product is None:
        return turn(_clarify_text(res.reason or "unclear", shown, res.candidates), cart, convo)
    convo["focus"] = slim_product(res.product)
    title = res.product.get("title") or res.product["id"]
    price = _money(res.product.get("price"), res.product.get("currency"))
    body = f"Here's the **{title}** — {price}."
    desc = _first_sentence(res.product.get("description"))
    if desc:
        body += f" {desc}"
    return turn(body, cart, convo)


async def _do_replace(session_id, intent, shown, cart, convo, trace, timings):
    """Swap one item for "something else". Only meaningful for a piece of the
    LAST SUCCESSFUL BUNDLE (convo["last_bundle"], set by
    bundle.turn.run_bundle_turn) -- that's the only case where "keep everything
    else, find a different one within the same budget" has a well-defined
    meaning we can act on deterministically via product-search's existing
    locked/excluded solve() params (see bundle.edit.run_bundle_replace_turn).

    A plain shown/searched item that isn't part of a bundle has no "look" to
    regenerate against, so this doesn't fabricate a replace for it -- it
    points the customer at a fresh search instead ("change the sneakers"
    without a bundle context reads as "find other sneakers", not a cart
    mutation)."""
    targets = _targets_of(intent)
    if not targets:
        return turn(_clarify_text("dangling", shown, []), cart, convo)
    res = await resolve_target(targets[0], shown, convo.get("focus"), allow_llm=False)
    if res.product is None:
        return turn(_clarify_text(res.reason or "unclear", shown, res.candidates), cart, convo)

    sku = res.product["id"]
    title = res.product.get("title") or sku
    last_bundle = convo.get("last_bundle") if isinstance(convo.get("last_bundle"), dict) else None
    if not last_bundle or sku not in (last_bundle.get("skus") or []):
        noun = (targets[0].get("name") or "item").strip()
        return turn(
            f"I can't swap **{title}** directly -- want me to search for a different {noun} instead?",
            cart,
            convo,
        )

    bundle_turn = await run_bundle_replace_turn(session_id, sku, convo, trace=trace, timings=timings)
    if bundle_turn.response:
        # No fit within budget after the swap -- same fixed dead-end text a
        # regular bundle turn uses, no LLM.
        return CartTurn(response=bundle_turn.response, cart=cart, convo=bundle_turn.convo, products=[])
    # Success -- hand the refreshed look to responder_node exactly like a
    # normal bundle hit. is_bundle=True is what makes the graph route this
    # cart_node result to responder_node instead of terminating on a
    # templated reply (see graph.graph._cart_gate).
    return CartTurn(response="", cart=cart, convo=bundle_turn.convo, products=bundle_turn.products, is_bundle=True)


async def _do_checkout(cart: dict, convo: dict) -> CartTurn:
    if not (cart.get("items") or []):
        return turn("Your cart is empty, so there's nothing to check out yet.", cart, convo)
    convo["pending"] = {"kind": "checkout_confirm"}
    return turn(_checkout_confirm_text(cart), cart, convo)


async def _bundle_drop_fallback(
    session_id: str,
    target: dict,
    convo: dict,
    cart: dict,
    trace,
    timings,
) -> Optional[CartTurn]:
    """When a cart-remove's target isn't found in the real cart, check
    whether it names a piece of the customer's currently proposed look
    instead (convo["last_bundle"]) before reporting "not found".

    A bare "remove sarong" (no "from this outfit") is genuinely ambiguous by
    wording alone -- unlike graph.router.route_with_pending's
    fast_parse_drop_hint override, which only forces route=bundle when the
    message ALSO names the outfit/look explicitly, this narrower case (no
    outfit/look word, or one the LLM router still read as cart_action)
    reaches cart_action instead. From here the answer isn't in the wording,
    it's in the data: the real cart doesn't have it, but the proposed look
    might, and that's a strong enough signal to act on -- the same principle
    ROUTER_PROMPT's bundle case (5) uses when it does see the system-noted
    look.

    Deliberately single-target only, mirroring _do_replace and cart.turn.
    run_cart_turn's own augment redirect: a batch remove ("remove the shoes
    and the sarong") that only partially misses the cart would need to mix
    a templated cart reply with an LLM-phrased bundle reply in one turn,
    which is left as a known gap rather than guessed at here. allow_llm=False
    keeps this deterministic and cheap: "sarong" is expected to hit the
    look's title via plain substring match (cart.resolver.resolve_target's
    level 3), the same way it would against the cart.

    Returns None when there's no last_bundle, the target doesn't match
    exactly one of its pieces, or the resulting drop call comes back with
    no fit (that still returns a CartTurn -- the "no fit" case is a real,
    already-phrased response, not a None) -- callers get an ordinary miss,
    never a raised exception."""
    last_bundle = convo.get("last_bundle") if isinstance(convo.get("last_bundle"), dict) else None
    if not last_bundle:
        return None
    items = last_bundle.get("items") or []
    if not items:
        return None
    res = await resolve_target(target, items, None, allow_llm=False, trace=trace)
    sku = res.product.get("id") if res.product else None
    if not sku:
        return None  # no match, or ambiguous within the look -- let the caller's ordinary "not found" stand
    log.info("cart: remove missed cart scope, matched last_bundle piece sku=%s -- handing off to bundle drop", sku)
    bundle_turn = await run_bundle_drop_turn(session_id, sku, convo, trace=trace, timings=timings)
    if bundle_turn.response:
        return CartTurn(response=bundle_turn.response, cart=cart, convo=bundle_turn.convo, products=[])
    return CartTurn(response="", cart=cart, convo=bundle_turn.convo, products=bundle_turn.products, is_bundle=True)


def _note_for(target: dict, res: Resolution) -> str:
    label = target.get("name") or (f"item {target.get('index')}" if target.get("index") else "one item")
    if res.reason == "disambiguate":
        return f"'{label}' matched several items"
    if res.reason == "out_of_range":
        return f"there's no item {target.get('index')}"
    if res.reason == "not_found":
        return f"couldn't find '{label}'"
    return f"'{label}' was unclear"


async def _resolve_by_name(session_id, intent, convo, cart, trace, timings):
    """An add for a named item not on screen: search the catalog, then name it +
    price and wait for confirmation before mutating (the narrative confirm
    flow). Only used for add -- remove never searches the catalog."""
    from as_trace import NO_TIMINGS

    timings = timings or NO_TIMINGS
    targets = _targets_of(intent)
    name = (targets[0].get("name") if targets else "") or ""
    try:
        with timings.step("search"):
            hits = await product_client.search(name, top_k=SEARCH_TOP_K)
    except Exception:
        log.exception("cart: by-name product search failed")
        return turn(f'I couldn\'t look up "{name}" just now — could you try again?', cart, convo)

    if not hits:
        return turn(f'I couldn\'t find anything matching "{name}" in our catalog.', cart, convo)

    top = hits[0]
    if trace:
        trace.action(f"by-name resolve: {name!r} -> {top.get('id')} {top.get('title')!r}")
    convo["pending"] = {
        "kind": "confirm",
        "op": "add",
        "product": slim_product(top),
        "quantity": 1 if intent.get("quantity") is None else max(intent["quantity"], 0),
    }
    price = _money(top.get("price"), top.get("currency"))
    return turn(f"I found **{top.get('title')}** ({price}). Would you like me to add it to your cart?", cart, convo)


async def _handle_pending(session_id, intent, pending, convo, cart, cart_items, focus, trace):
    """Resolve a pending disambiguation / confirmation, or return None to signal
    a topic change (the caller then handles the message fresh)."""
    op = intent["op"]
    targets = _targets_of(intent)

    # an explicit different cart command abandons the pending question
    if op in {"view", "clear"}:
        convo["pending"] = None
        return None

    if pending.get("kind") == "confirm":
        product = pending.get("product") or {}
        qty = pending.get("quantity") or 1
        if intent.get("confirm") or op == "add":
            convo["pending"] = None
            if qty <= 0:
                return turn("Okay, I won't add it.", cart, convo)
            cart, mut = await _add_one(session_id, product, min(qty, _MAX_QTY), cart)
            convo["focus"] = slim_product(product)
            convo["last_mutation"] = {"op": "add", "items": [mut]}
            return turn(_added_reply([product], cart, []), cart, convo)
        if intent.get("cancel") or op == "none":
            convo["pending"] = None
            return turn("Okay, I won't add it.", cart, convo)
        return None  # unrelated -> topic change

    if pending.get("kind") == "checkout_confirm":
        if intent.get("confirm") or op == "checkout":
            convo["pending"] = None
            return CartTurn(
                response="Great, checking you out now!",
                cart=cart,
                convo=convo,
                checkout=True,
            )
        if intent.get("cancel") or op == "none":
            convo["pending"] = None
            return turn("Okay, I won't place the order. Let me know if you'd like to keep shopping.", cart, convo)
        return None  # unrelated -> topic change

    if pending.get("kind") == "disambiguate":
        candidates = pending.get("candidates") or []
        if intent.get("cancel"):
            convo["pending"] = None
            return turn("Okay, no problem.", cart, convo)
        # Resolve the reply against the stored candidates. allow_llm so an
        # attribute pick ("the white one", "the linen pair") can narrow by
        # reading the candidates' descriptions, not just their titles.
        res = (
            await resolve_target(targets[0], candidates, None, allow_llm=True)
            if targets
            else Resolution(reason="unclear")
        )
        if res.product is not None:
            convo["pending"] = None
            pend_op = pending.get("op") or "add"
            qty = intent.get("quantity") if intent.get("quantity") is not None else pending.get("quantity")
            if pend_op == "remove":
                cart, snap = await _remove_line(session_id, res.product, cart)
                convo["last_mutation"] = {"op": "remove", "items": [snap]} if snap else None
                title = (snap or {}).get("title") or res.product.get("title") or res.product["id"]
                return turn(f"Removed **{title}** from your cart. " + render_cart(cart), cart, convo)
            n = 1 if qty is None else min(max(qty, 1), _MAX_QTY)
            cart, mut = await _add_one(session_id, res.product, n, cart)
            convo["focus"] = slim_product(res.product)
            convo["last_mutation"] = {"op": "add", "items": [mut]}
            return turn(_added_reply([res.product], cart, []), cart, convo)
        # Couldn't map the reply onto a candidate -- likely a question about them
        # ("which is white?") or a vague reply. Re-show the candidates WITH
        # descriptions and KEEP pending, so the customer can decide, rather than
        # silently dropping the disambiguation.
        return turn(_clarify_text("disambiguate", candidates, candidates), cart, convo)

    convo["pending"] = None
    return None
