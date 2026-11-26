// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import type { Cart, CatalogProduct, Route } from "@/types";

export type FeedItem =
  | { kind: "welcome"; id: number }
  | { kind: "seeds"; id: number }
  | { kind: "user"; id: number; text: string; image?: string }
  | { kind: "assistant"; id: number; text: string }
  | { kind: "cards"; id: number; skus: string[]; page: number }
  | { kind: "added"; id: number; sku: string; undone: boolean }
  | { kind: "hint"; id: number; text: string }
  | { kind: "error"; id: number; text: string };

export interface OrderSummary {
  number: string;
  lines: { sku: string; title: string; quantity: number; lineTotal: number }[];
  total: number;
  currency: string | null;
}

export type Phase = "intro" | "shopping" | "order";

export interface AppState {
  sessionId: string;
  phase: Phase;
  /** Bumped on Start over; a reply in flight from an older epoch is dropped. */
  epoch: number;
  nextId: number;

  catalog: CatalogProduct[];
  catalogBySku: Map<string, CatalogProduct>;
  catalogStatus: "loading" | "ready" | "error";

  dockExpanded: boolean;
  menuOpen: boolean;

  feed: FeedItem[];
  streaming: boolean;
  route: Route | null;
  /** Feed id of the assistant bubble currently receiving deltas. */
  activeBubbleId: number | null;

  cart: Cart | null;
  cartOpen: boolean;
  /** SKUs with a cart write in flight -- their controls disable until it lands. */
  pendingSkus: string[];
  /** SKU showing an inline remove confirmation in the cart, if any. */
  confirmRemoveSku: string | null;

  pdp: CatalogProduct | null;
  archOpen: boolean;
  order: OrderSummary | null;
}

export type Action =
  | { type: "catalog/loaded"; products: CatalogProduct[] }
  | { type: "catalog/failed" }
  | { type: "catalog/merge"; products: CatalogProduct[] }
  | { type: "intro/proceed" }
  | { type: "session/reset"; sessionId: string }
  | { type: "dock/expand" }
  | { type: "dock/collapse" }
  | { type: "dock/toggleMenu" }
  | { type: "dock/closeMenu" }
  | { type: "turn/start"; text: string; image?: string }
  | { type: "turn/route"; route: Route }
  | { type: "turn/delta"; text: string }
  | { type: "turn/products"; skus: string[] }
  | { type: "turn/safetyOverride"; text: string }
  | { type: "turn/replyCorrected"; text: string }
  | { type: "turn/done" }
  | { type: "turn/error"; text: string }
  | { type: "cards/page"; id: number; page: number }
  | { type: "cart/set"; cart: Cart }
  | { type: "cart/pending"; sku: string; pending: boolean }
  | { type: "cart/open" }
  | { type: "cart/close" }
  | { type: "chip/added"; sku: string }
  | { type: "chip/undone"; id: number }
  | { type: "cart/removeRequest"; sku: string }
  | { type: "cart/removeCancel" }
  | { type: "pdp/open"; product: CatalogProduct }
  | { type: "pdp/close" }
  | { type: "arch/open" }
  | { type: "arch/close" }
  | { type: "hint"; text: string }
  | { type: "order/place"; order: OrderSummary }
  | { type: "order/back" };
