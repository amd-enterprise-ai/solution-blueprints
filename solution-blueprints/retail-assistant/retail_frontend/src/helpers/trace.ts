// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import type { Route } from "@/types";

const TRACE: Record<Route, string> = {
  product_search: "Router → retrieval: hybrid search → RRF fusion",
  bundle: "Router → bundle: solve outfit slots (CPU)",
  cart_action: "Router → cart: resolve reference → session store",
  chat: "Router → responder: grounded in what's on screen",
};

export function traceFor(route: Route | null): string {
  return route ? TRACE[route] : "Router → classifying the turn";
}
