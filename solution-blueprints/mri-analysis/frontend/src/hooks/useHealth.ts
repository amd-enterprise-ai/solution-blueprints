// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useEffect, useRef, useState } from "react";

import { HEALTH_POLL_HEALTHY_MS, HEALTH_POLL_INTERVAL_MS } from "../defaults";
import { api } from "../services/api";
import type { HealthStatus } from "../types/api";

/**
 * Polls whether the AIM LLM is reachable, for the header status badge.
 *
 * Backs off once the answer is "ok" and pauses while the tab is hidden. A fixed fast
 * poll opened a connection every 15s for the whole session, which is enough traffic to
 * destabilise a `kubectl port-forward` tunnel during a demo.
 */
export function useHealth(): HealthStatus | null {
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const timer = useRef<number | null>(null);

  useEffect(() => {
    let active = true;

    const schedule = (delay: number) => {
      if (timer.current !== null) window.clearTimeout(timer.current);
      timer.current = window.setTimeout(check, delay);
    };

    const check = async () => {
      if (!active) return;
      if (document.visibilityState === "hidden") {
        schedule(HEALTH_POLL_INTERVAL_MS);
        return;
      }
      try {
        const status = await api.health();
        if (!active) return;
        setHealth(status);
        // Once it is up it rarely changes; keep checking often only while it is down.
        schedule(status.status === "ok" ? HEALTH_POLL_HEALTHY_MS : HEALTH_POLL_INTERVAL_MS);
      } catch {
        if (!active) return;
        setHealth({ status: "unavailable", model: "unreachable" });
        schedule(HEALTH_POLL_INTERVAL_MS);
      }
    };

    // Re-check promptly when the tab comes back, so a stale badge corrects itself.
    const onVisible = () => {
      if (document.visibilityState === "visible") schedule(0);
    };
    document.addEventListener("visibilitychange", onVisible);

    schedule(0);

    return () => {
      active = false;
      document.removeEventListener("visibilitychange", onVisible);
      if (timer.current !== null) window.clearTimeout(timer.current);
    };
  }, []);

  return health;
}
