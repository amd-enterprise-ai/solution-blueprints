// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import type { Cart, CartAddPayload, CatalogProduct } from "@/types";

// Deterministic, SKU-addressed cart writes for clicks (Add / +- / Remove).
// Chat-driven cart turns go through assistant-server's cart_node instead and
// arrive back as an `event: cart` frame -- both mutate the same session-store
// cart, so whichever path ran last, the panel reflects it.
async function request(method: string, path: string, sessionId: string, body?: unknown): Promise<Cart> {
  const url = `${path}${path.includes("?") ? "&" : "?"}session_id=${encodeURIComponent(sessionId)}`;
  const init: RequestInit = { method };
  if (body !== undefined) {
    init.headers = { "Content-Type": "application/json" };
    init.body = JSON.stringify(body);
  }
  const resp = await fetch(url, init);
  if (!resp.ok) throw new Error(`cart ${resp.status}: ${await resp.text().catch(() => "")}`);
  return (await resp.json()) as Cart;
}

export function getCart(sessionId: string): Promise<Cart> {
  return request("GET", "/api/cart", sessionId);
}

export function addItem(sessionId: string, payload: CartAddPayload): Promise<Cart> {
  return request("POST", "/api/cart/items", sessionId, payload);
}

export function setQuantity(sessionId: string, sku: string, quantity: number): Promise<Cart> {
  return request("PUT", `/api/cart/items/${encodeURIComponent(sku)}`, sessionId, { quantity });
}

export function removeItem(sessionId: string, sku: string): Promise<Cart> {
  return request("DELETE", `/api/cart/items/${encodeURIComponent(sku)}`, sessionId);
}

export function clearCart(sessionId: string): Promise<Cart> {
  return request("DELETE", "/api/cart", sessionId);
}

/**
 * Display fields are snapshotted at add-time by session-store, so a click-add
 * has to send them -- otherwise the cart line has no title, price or image.
 * `metadata` mirrors as_cart._cart_meta so a later spoken "remove the white
 * shorts" can still resolve the line by attribute.
 */
export function addProduct(sessionId: string, product: CatalogProduct, quantity = 1): Promise<Cart> {
  return addItem(sessionId, {
    sku: product.sku,
    quantity,
    title: product.title,
    unit_price: product.price,
    currency: product.currency,
    image_url: product.imageUrl,
    metadata: {
      category: product.category,
      style: product.styleArchetype,
      brand: product.brand,
      description: product.description,
    },
  });
}
