// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import type { CatalogProduct, ConvoState, SlimProduct } from "@/types";

const CONVO_KEY = "_convo";

export function newSessionId(): string {
  // session-store validates ^[A-Za-z0-9_-]{1,128}$ -- a UUID qualifies.
  return crypto.randomUUID();
}

async function getContext(sessionId: string): Promise<Record<string, unknown>> {
  const resp = await fetch(`/api/session/context?session_id=${encodeURIComponent(sessionId)}`);
  if (!resp.ok) return {};
  const body = (await resp.json()) as { context?: Record<string, unknown> };
  return body.context ?? {};
}

/**
 * Publish what the customer is looking at, so the assistant resolves "what's
 * it made of?" / "add it" without the product being named (PRD principle 2).
 *
 * assistant-server's set_convo shallow-merges only at the TOP level of
 * context, so `_convo` is replaced wholesale -- we must read, patch and write
 * back the whole blob. That makes this a read-modify-write race against a turn
 * in flight, which would clobber last_shown/pending. Callers must only invoke
 * it while no turn is streaming.
 */
export async function setFocus(sessionId: string, product: CatalogProduct | null): Promise<void> {
  const context = await getContext(sessionId);
  const convo = ((context[CONVO_KEY] as ConvoState) ?? {}) as ConvoState;
  convo.focus = product ? toSlim(product) : null;
  await fetch(`/api/session/context?session_id=${encodeURIComponent(sessionId)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ context: { [CONVO_KEY]: convo }, merge: true }),
  });
}

function toSlim(product: CatalogProduct): SlimProduct {
  return {
    id: product.sku,
    title: product.title,
    description: product.description,
    category: product.category,
    brand: product.brand,
    style: product.styleArchetype,
    price: product.price,
    currency: product.currency,
    image_url: product.imageUrl,
  };
}
