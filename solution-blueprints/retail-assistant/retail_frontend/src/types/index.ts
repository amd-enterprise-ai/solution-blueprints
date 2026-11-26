// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

/** Route classified by assistant-server, delivered as the first SSE frame. */
export type Route = "product_search" | "bundle" | "cart_action" | "chat";

/** product-search ProductResult / BundleItem, passed through by assistant-server. */
export interface ProductHit {
  id: string;
  title: string;
  description?: string | null;
  category?: string | null;
  brand?: string | null;
  style?: string | null;
  price?: number | null;
  currency?: string | null;
  image?: string | null;
  image_url?: string | null;
  score: number;
  matched_via: string[];
}

export interface CatalogAttributes {
  color?: string;
  print?: string;
  silhouette?: string;
  material?: string;
  season?: string;
}

/**
 * A row of spring_summer.csv, normalised. This is the shape the UI renders
 * everywhere; search hits are resolved to it by SKU.
 */
export interface CatalogProduct {
  sku: string;
  title: string;
  description: string;
  price: number;
  currency: string;
  category: string;
  brand: string;
  imageRef: string;
  imageUrl: string;
  /** CSV `style` is "Coastal — wear it open over…"; split into the two below. */
  styleArchetype: string;
  styleNote: string;
  attributes: CatalogAttributes;
}

/** session-store CartOut. */
export interface CartItem {
  sku: string;
  quantity: number;
  title?: string | null;
  unit_price?: number | null;
  currency?: string | null;
  image_url?: string | null;
  metadata?: Record<string, unknown> | null;
  line_total?: number | null;
  updated_at?: string;
}

export interface Cart {
  session_id: string;
  items: CartItem[];
  item_count: number;
  subtotal: number;
  currency: string | null;
  updated_at?: string | null;
}

/** Body accepted by session-store POST /cart/items. */
export interface CartAddPayload {
  sku: string;
  quantity?: number;
  title?: string | null;
  unit_price?: number | null;
  currency?: string | null;
  image_url?: string | null;
  metadata?: Record<string, unknown> | null;
}

/**
 * as_cart.slim_product — the projection assistant-server persists in
 * conversational state. We write only `focus`; the rest is server-owned.
 */
export interface SlimProduct {
  id: string;
  title?: string;
  description?: string;
  category?: string;
  brand?: string;
  style?: string;
  price?: number;
  currency?: string;
  image_url?: string;
}

/** The `_convo` blob inside session-store's per-session context. */
export interface ConvoState {
  last_shown?: SlimProduct[];
  focus?: SlimProduct | null;
  pending?: unknown;
  last_mutation?: unknown;
}

export interface ChatStreamRequest {
  session_id: string;
  message: string;
  /** base64 data URI; assistant-server rejects anything not starting data:image/ */
  image?: string;
}
