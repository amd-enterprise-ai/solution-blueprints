// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { createContext, useCallback, useContext, useEffect, useMemo, useReducer, useRef } from "react";
import type { Dispatch, ReactNode } from "react";
import { fromHit, loadCatalog } from "@/api/catalog";
import * as cartApi from "@/api/cart";
import { newSessionId, setFocus } from "@/api/session";
import { streamChat } from "@/api/chat";
import type { Cart, CatalogProduct } from "@/types";
import { initialState, reducer } from "./reducer";
import type { Action, AppState, OrderSummary } from "./types";

interface SessionValue {
  state: AppState;
  dispatch: Dispatch<Action>;
  sendTurn: (text: string, image?: string) => void;
  addToCart: (product: CatalogProduct) => Promise<void>;
  undoAdd: (feedId: number, sku: string) => Promise<void>;
  changeQuantity: (sku: string, quantity: number) => Promise<void>;
  requestRemove: (sku: string) => void;
  resolveRemove: (sku: string, confirmed: boolean) => Promise<void>;
  isPending: (sku: string) => boolean;
  inCart: (sku: string) => boolean;
  openPdp: (product: CatalogProduct) => void;
  closePdp: () => void;
  startOver: () => void;
  checkout: () => void;
  productFor: (sku: string) => CatalogProduct | undefined;
}

const SessionCtx = createContext<SessionValue | null>(null);

export function SessionProvider({ children }: { children: ReactNode }) {
  const [state, dispatch] = useReducer(reducer, newSessionId(), initialState);

  const sessionRef = useRef(state.sessionId);
  const epochRef = useRef(state.epoch);
  const cartRef = useRef<Cart | null>(null);
  const streamingRef = useRef(false);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    cartRef.current = state.cart;
  }, [state.cart]);

  useEffect(() => {
    streamingRef.current = state.streaming;
  }, [state.streaming]);

  useEffect(() => {
    loadCatalog()
      .then((products) => dispatch({ type: "catalog/loaded", products }))
      .catch(() => dispatch({ type: "catalog/failed" }));
  }, []);

  useEffect(() => {
    let cancelled = false;
    cartApi
      .getCart(state.sessionId)
      .then((cart) => {
        if (!cancelled) dispatch({ type: "cart/set", cart });
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [state.sessionId]);

  const fail = useCallback((message: string) => {
    dispatch({ type: "turn/error", text: message });
  }, []);

  const sendTurn = useCallback(
    (text: string, image?: string) => {
      const message = text.trim();
      if (!message && !image) return;

      const epoch = epochRef.current;
      const alive = () => epochRef.current === epoch;

      dispatch({ type: "turn/start", text: message, image });

      const controller = new AbortController();
      abortRef.current = controller;

      void streamChat(
        { session_id: sessionRef.current, message, image },
        {
          onRoute: (route) => {
            if (alive()) dispatch({ type: "turn/route", route });
          },
          onDelta: (delta) => {
            if (alive()) dispatch({ type: "turn/delta", text: delta });
          },
          onProducts: (hits) => {
            if (!alive()) return;
            dispatch({ type: "catalog/merge", products: hits.map(fromHit) });
            dispatch({ type: "turn/products", skus: hits.map((hit) => hit.id) });
          },
          onCart: (cart) => {
            if (alive()) dispatch({ type: "cart/set", cart });
          },
          onCheckout: () => {
            if (alive()) checkout();
          },
          onSafetyOverride: (response) => {
            if (alive()) dispatch({ type: "turn/safetyOverride", text: response });
          },
          onReplyCorrected: (response) => {
            if (alive()) dispatch({ type: "turn/replyCorrected", text: response });
          },
          onDone: () => {
            if (alive()) dispatch({ type: "turn/done" });
          },
          onError: (error) => {
            if (alive()) fail(error.message);
          },
        },
        controller.signal,
      );
    },
    [fail],
  );

  const addToCart = useCallback(
    async (product: CatalogProduct) => {
      dispatch({ type: "cart/pending", sku: product.sku, pending: true });
      try {
        const cart = await cartApi.addProduct(sessionRef.current, product);
        dispatch({ type: "cart/set", cart });
        dispatch({ type: "chip/added", sku: product.sku });
      } catch (error) {
        fail(`Couldn't add that: ${(error as Error).message}`);
      } finally {
        dispatch({ type: "cart/pending", sku: product.sku, pending: false });
      }
    },
    [fail],
  );

  const undoAdd = useCallback(
    async (feedId: number, sku: string) => {
      const line = cartRef.current?.items.find((item) => item.sku === sku);
      if (!line) return;
      dispatch({ type: "cart/pending", sku, pending: true });
      try {
        const cart =
          line.quantity > 1
            ? await cartApi.setQuantity(sessionRef.current, sku, line.quantity - 1)
            : await cartApi.removeItem(sessionRef.current, sku);
        dispatch({ type: "cart/set", cart });
        dispatch({ type: "chip/undone", id: feedId });
      } catch (error) {
        fail(`Couldn't undo that: ${(error as Error).message}`);
      } finally {
        dispatch({ type: "cart/pending", sku, pending: false });
      }
    },
    [fail],
  );

  const changeQuantity = useCallback(
    async (sku: string, quantity: number) => {
      dispatch({ type: "cart/pending", sku, pending: true });
      try {
        const cart =
          quantity > 0
            ? await cartApi.setQuantity(sessionRef.current, sku, quantity)
            : await cartApi.removeItem(sessionRef.current, sku);
        dispatch({ type: "cart/set", cart });
      } catch (error) {
        fail(`Couldn't update the cart: ${(error as Error).message}`);
      } finally {
        dispatch({ type: "cart/pending", sku, pending: false });
      }
    },
    [fail],
  );

  const resolveRemove = useCallback(
    async (sku: string, confirmed: boolean) => {
      if (!confirmed) {
        dispatch({ type: "cart/removeCancel" });
        return;
      }
      dispatch({ type: "cart/pending", sku, pending: true });
      try {
        const cart = await cartApi.removeItem(sessionRef.current, sku);
        dispatch({ type: "cart/set", cart });
      } catch (error) {
        fail(`Couldn't remove that: ${(error as Error).message}`);
      } finally {
        dispatch({ type: "cart/pending", sku, pending: false });
        dispatch({ type: "cart/removeCancel" });
      }
    },
    [fail],
  );

  const requestRemove = useCallback((sku: string) => {
    dispatch({ type: "cart/removeRequest", sku });
  }, []);

  const publishFocus = useCallback((product: CatalogProduct | null) => {
    if (streamingRef.current) return;
    void setFocus(sessionRef.current, product).catch(() => undefined);
  }, []);

  const openPdp = useCallback(
    (product: CatalogProduct) => {
      dispatch({ type: "pdp/open", product });
      publishFocus(product);
    },
    [publishFocus],
  );

  const closePdp = useCallback(() => {
    dispatch({ type: "pdp/close" });
    publishFocus(null);
  }, [publishFocus]);

  const startOver = useCallback(() => {
    abortRef.current?.abort();
    const sessionId = newSessionId();
    epochRef.current += 1;
    sessionRef.current = sessionId;
    dispatch({ type: "session/reset", sessionId });
  }, []);

  const checkout = useCallback(() => {
    const cart = cartRef.current;
    if (!cart || !cart.item_count) return;
    const order: OrderSummary = {
      number: `SA-${Math.floor(100000 + Math.random() * 899999)}`,
      lines: cart.items.map((item) => ({
        sku: item.sku,
        title: item.title ?? item.sku,
        quantity: item.quantity,
        lineTotal: item.line_total ?? 0,
      })),
      total: cart.subtotal,
      currency: cart.currency,
    };
    dispatch({ type: "order/place", order });
  }, []);

  const productFor = useCallback((sku: string) => state.catalogBySku.get(sku), [state.catalogBySku]);

  const isPending = useCallback((sku: string) => state.pendingSkus.includes(sku), [state.pendingSkus]);

  const inCart = useCallback(
    (sku: string) => Boolean(state.cart?.items.some((item) => item.sku === sku)),
    [state.cart],
  );

  const value = useMemo<SessionValue>(
    () => ({
      state,
      dispatch,
      sendTurn,
      addToCart,
      undoAdd,
      changeQuantity,
      requestRemove,
      resolveRemove,
      isPending,
      inCart,
      openPdp,
      closePdp,
      startOver,
      checkout,
      productFor,
    }),
    [
      state,
      sendTurn,
      addToCart,
      undoAdd,
      changeQuantity,
      requestRemove,
      resolveRemove,
      isPending,
      inCart,
      openPdp,
      closePdp,
      startOver,
      checkout,
      productFor,
    ],
  );

  return <SessionCtx.Provider value={value}>{children}</SessionCtx.Provider>;
}

export function useSession(): SessionValue {
  const ctx = useContext(SessionCtx);
  if (!ctx) throw new Error("useSession must be used inside SessionProvider");
  return ctx;
}
