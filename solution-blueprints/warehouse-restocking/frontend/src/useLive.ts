// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useCallback, useEffect, useRef, useState } from "react";
import { api, SimEvent, State } from "./api";

// Events after which the state is fetched again right away (the poll catches everything else).
const REFRESH_ON = new Set([
  "accepted", "rejected", "started", "box_arrived", "item_packed", "item_short", "box_released",
  "dispatched", "completed", "failed", "item_lost", "stock_refilled", "box_inspected", "auto_orders",
]);

/** Live state: polls /api/state and listens to /events (server-sent events). */
export function useLive(onEvent: (ev: SimEvent) => void) {
  const [state, setState] = useState<State | null>(null);
  const [connected, setConnected] = useState(false);
  const handler = useRef(onEvent);
  handler.current = onEvent;
  const pending = useRef<number | null>(null);

  const refresh = useCallback(async () => {
    try {
      setState(await api<State>("/api/state"));
      setConnected(true);
    } catch {
      setConnected(false);
    }
  }, []);

  useEffect(() => {
    refresh();
    const poll = window.setInterval(refresh, 2000);
    const es = new EventSource("/events");
    es.onopen = () => setConnected(true);
    es.onerror = () => setConnected(false);
    es.onmessage = (m) => {
      const ev = JSON.parse(m.data) as SimEvent;
      handler.current(ev);
      if (REFRESH_ON.has(ev.type) && pending.current === null) {
        pending.current = window.setTimeout(() => {
          pending.current = null;
          refresh();
        }, 150);
      }
    };
    return () => {
      window.clearInterval(poll);
      es.close();
    };
  }, [refresh]);

  return { state, connected, refresh };
}
