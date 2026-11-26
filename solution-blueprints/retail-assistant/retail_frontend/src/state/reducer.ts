// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { indexBySku } from "@/api/catalog";
import type { Action, AppState, FeedItem } from "./types";

export function initialState(sessionId: string): AppState {
  return {
    sessionId,
    phase: "intro",
    epoch: 0,
    nextId: 1,
    catalog: [],
    catalogBySku: new Map(),
    catalogStatus: "loading",
    dockExpanded: true,
    menuOpen: false,
    feed: [],
    streaming: false,
    route: null,
    activeBubbleId: null,
    cart: null,
    cartOpen: false,
    pendingSkus: [],
    confirmRemoveSku: null,
    pdp: null,
    archOpen: false,
    order: null,
  };
}

function push(state: AppState, make: (id: number) => FeedItem): AppState {
  return { ...state, feed: [...state.feed, make(state.nextId)], nextId: state.nextId + 1 };
}

function patch(state: AppState, id: number, fn: (item: FeedItem) => FeedItem): AppState {
  return { ...state, feed: state.feed.map((item) => (item.id === id ? fn(item) : item)) };
}

function dropOpening(feed: FeedItem[]): FeedItem[] {
  return feed.filter((item) => item.kind !== "welcome" && item.kind !== "seeds");
}

export function reducer(state: AppState, action: Action): AppState {
  switch (action.type) {
    case "catalog/loaded":
      return {
        ...state,
        catalog: action.products,
        catalogBySku: indexBySku(action.products),
        catalogStatus: "ready",
      };

    case "catalog/failed":
      return { ...state, catalogStatus: "error" };

    case "catalog/merge": {
      if (!action.products.length) return state;
      const bySku = new Map(state.catalogBySku);
      for (const product of action.products) {
        if (!bySku.has(product.sku)) bySku.set(product.sku, product);
      }
      return { ...state, catalogBySku: bySku };
    }

    case "intro/proceed": {
      const withWelcome = push(state, (id) => ({ kind: "welcome", id }));
      const withSeeds = push(withWelcome, (id) => ({ kind: "seeds", id }));
      return { ...withSeeds, phase: "shopping", dockExpanded: true };
    }

    case "session/reset": {
      const fresh = initialState(action.sessionId);
      return {
        ...fresh,
        catalog: state.catalog,
        catalogBySku: state.catalogBySku,
        catalogStatus: state.catalogStatus,
        epoch: state.epoch + 1,
      };
    }

    case "dock/expand":
      return { ...state, dockExpanded: true };
    case "dock/collapse":
      return { ...state, dockExpanded: false, menuOpen: false };
    case "dock/toggleMenu":
      return { ...state, menuOpen: !state.menuOpen };
    case "dock/closeMenu":
      return { ...state, menuOpen: false };

    case "turn/start": {
      const base: AppState = {
        ...state,
        feed: dropOpening(state.feed),
        dockExpanded: true,
        menuOpen: false,
        streaming: true,
        route: null,
        activeBubbleId: null,
      };
      return push(base, (id) => ({
        kind: "user",
        id,
        text: action.text,
        image: action.image,
      }));
    }

    case "turn/route":
      return { ...state, route: action.route };

    case "turn/delta": {
      if (state.activeBubbleId !== null) {
        return patch(state, state.activeBubbleId, (item) =>
          item.kind === "assistant" ? { ...item, text: item.text + action.text } : item,
        );
      }
      const id = state.nextId;
      return {
        ...push(state, () => ({ kind: "assistant", id, text: action.text })),
        activeBubbleId: id,
      };
    }

    case "turn/products":
      return push(state, (id) => ({ kind: "cards", id, skus: action.skus, page: 0 }));

    // The output guard rolled this reply back -- swap the bubble contents
    // for the safe replacement. Rendered identically to a normal reply: no
    // visual "this was filtered" cue is shown to the customer.
    case "turn/safetyOverride": {
      if (state.activeBubbleId === null) {
        return push(state, (id) => ({
          kind: "assistant",
          id,
          text: action.text,
        }));
      }
      return patch(state, state.activeBubbleId, (item) =>
        item.kind === "assistant" ? { ...item, text: action.text } : item,
      );
    }

    // A citation/completeness guard silently fixed the reply -- same
    // in-place swap as turn/safetyOverride above.
    case "turn/replyCorrected": {
      if (state.activeBubbleId === null) {
        return push(state, (id) => ({
          kind: "assistant",
          id,
          text: action.text,
        }));
      }
      return patch(state, state.activeBubbleId, (item) =>
        item.kind === "assistant" ? { ...item, text: action.text } : item,
      );
    }

    case "turn/done":
      return { ...state, streaming: false, route: null, activeBubbleId: null };

    case "turn/error": {
      const cleared: AppState = { ...state, streaming: false, route: null, activeBubbleId: null };
      return push(cleared, (id) => ({ kind: "error", id, text: action.text }));
    }

    case "cards/page":
      return patch(state, action.id, (item) => (item.kind === "cards" ? { ...item, page: action.page } : item));

    case "cart/set":
      return { ...state, cart: action.cart, cartOpen: action.cart.item_count > 0 || state.cartOpen };

    case "cart/pending":
      return {
        ...state,
        pendingSkus: action.pending
          ? state.pendingSkus.includes(action.sku)
            ? state.pendingSkus
            : [...state.pendingSkus, action.sku]
          : state.pendingSkus.filter((sku) => sku !== action.sku),
      };

    case "cart/open":
      return { ...state, cartOpen: true };
    case "cart/close":
      return { ...state, cartOpen: false };

    case "chip/added":
      return push(state, (id) => ({ kind: "added", id, sku: action.sku, undone: false }));

    case "chip/undone":
      return patch(state, action.id, (item) => (item.kind === "added" ? { ...item, undone: true } : item));

    case "cart/removeRequest":
      return { ...state, confirmRemoveSku: action.sku };

    case "cart/removeCancel":
      return { ...state, confirmRemoveSku: null };

    case "pdp/open":
      return { ...state, pdp: action.product, dockExpanded: true };
    case "pdp/close":
      return { ...state, pdp: null };

    case "arch/open":
      return { ...state, archOpen: true, menuOpen: false };
    case "arch/close":
      return { ...state, archOpen: false };

    case "hint":
      return push(state, (id) => ({ kind: "hint", id, text: action.text }));

    case "order/place":
      return {
        ...state,
        phase: "order",
        order: action.order,
        cartOpen: false,
        pdp: null,
        menuOpen: false,
      };

    case "order/back": {
      const back: AppState = {
        ...state,
        phase: "shopping",
        order: null,
        dockExpanded: true,
        cartOpen: (state.cart?.item_count ?? 0) > 0,
      };
      return push(back, (id) => ({
        kind: "hint",
        id,
        text: "Back in the shop — your cart and our conversation are still here.",
      }));
    }

    default:
      return state;
  }
}
