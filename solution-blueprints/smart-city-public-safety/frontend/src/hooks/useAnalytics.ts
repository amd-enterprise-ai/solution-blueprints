// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useEffect, useState } from "react";
import type { TimeRange } from "../features/app/appSlice";
import { API_BASE } from "../lib/runtimeConfig";

const KPI_REFRESH_MS = 10_000;
const HEATMAP_REFRESH_MS = 30_000;
const TREND_REFRESH_MS = 15_000;

// The fields of each response that the dashboard reads.
export interface KPIData {
  active_critical_zones: number;
  peak_crowd_count: number;
  streams_live: number;
  streams_total: number;
  detection_latency_p95: number;
}

export interface TrendZone {
  zone_id: string;
  zone_name: string;
  data: number[];
}

export interface TrendData {
  zones: TrendZone[];
  labels: string[];
}

function analyticsUrl(endpoint: string, params: Record<string, string | undefined>): string {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value) query.set(key, value);
  }
  return `${API_BASE}/api/v1/analytics/${endpoint}?${query.toString()}`;
}

// Keeps a URL's last good response while a request for it fails. After the URL changes,
// which it does with the city and the range, nothing is returned until the new one
// answers, so one city's numbers never show under another city's name.
function usePolledJson<T>(url: string, intervalMs: number): T | null {
  const [loaded, setLoaded] = useState<{ url: string; data: T } | null>(null);

  useEffect(() => {
    let controller: AbortController | null = null;
    const load = () => {
      controller?.abort();
      const request = new AbortController();
      controller = request;
      fetch(url, { signal: request.signal })
        .then((res) => (res.ok ? (res.json() as Promise<T>) : null))
        .then((json) => {
          if (json !== null && !request.signal.aborted) setLoaded({ url, data: json });
        })
        .catch(() => {
          // Keeps the previous value; aborted requests also land here.
        });
    };

    load();
    const id = setInterval(load, intervalMs);
    return () => {
      clearInterval(id);
      controller?.abort();
    };
  }, [url, intervalMs]);

  return loaded?.url === url ? loaded.data : null;
}

/** Polls the analytics KPIs, weekly heatmap and trend endpoints for the selected range and city. */
export function useAnalytics(timeRange: TimeRange, cityLabel?: string) {
  const kpis = usePolledJson<KPIData>(
    analyticsUrl("kpis", { range: timeRange, city: cityLabel }),
    KPI_REFRESH_MS,
  );
  const heatmap = usePolledJson<{ grid: number[][] }>(
    analyticsUrl("heatmap-weekly", { city: cityLabel }),
    HEATMAP_REFRESH_MS,
  );
  const trends = usePolledJson<TrendData>(
    analyticsUrl("trends", { range: timeRange, city: cityLabel }),
    TREND_REFRESH_MS,
  );

  return { kpis, heatmap: heatmap?.grid ?? null, trends };
}
