// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useEffect, useRef } from "react";
import { WS_BASE } from "../lib/runtimeConfig";

// The fields of a pushed alert that the dashboard uses. Every alert is CRITICAL: the API
// raises none for a zone that is SAFE.
export interface Alert {
  alert_id: string;
  timestamp: string;
  location_name: string;
  description: string;
}

const MAX_RECONNECT_DELAY = 30_000;
const INITIAL_RECONNECT_DELAY = 1_000;

/**
 * Calls onAlert for each alert the API pushes over /ws/alerts while the component is
 * mounted, reconnecting with exponential backoff. The API pushes an alert once, when
 * its threshold engine raises it, so stored alerts are never delivered here.
 */
export function useLiveAlerts(onAlert: (alert: Alert) => void) {
  const onAlertRef = useRef(onAlert);
  useEffect(() => {
    onAlertRef.current = onAlert;
  });

  useEffect(() => {
    // Per run: a socket closed by this run's cleanup must not reconnect.
    let disposed = false;
    let socket: WebSocket | null = null;
    let reconnectTimer: number | null = null;
    let reconnectDelay = INITIAL_RECONNECT_DELAY;

    const connect = () => {
      if (disposed) return;
      socket = new WebSocket(`${WS_BASE}/ws/alerts`);

      socket.onopen = () => {
        reconnectDelay = INITIAL_RECONNECT_DELAY;
      };

      socket.onmessage = (ev: MessageEvent) => {
        try {
          const msg = JSON.parse(ev.data as string);
          if (msg.type === "alert") onAlertRef.current(msg.data as Alert);
        } catch {
          // ignore malformed frames
        }
      };

      socket.onclose = () => {
        if (disposed) return;
        reconnectTimer = window.setTimeout(connect, reconnectDelay);
        reconnectDelay = Math.min(reconnectDelay * 2, MAX_RECONNECT_DELAY);
      };
    };

    connect();

    return () => {
      disposed = true;
      if (reconnectTimer !== null) window.clearTimeout(reconnectTimer);
      socket?.close();
    };
  }, []);
}
