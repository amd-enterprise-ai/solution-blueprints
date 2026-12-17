// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useState, useEffect } from "react";

const PROM_BASE = "/prometheus";
export const HISTORY_LEN = 20;
export const POLL_INTERVAL = 2000;

// "loading" until Prometheus first answers, "ok" while its answers hold data, "empty"
// when it answers without any series, as it does for a metric no exporter reports, and
// "unreachable" when the request fails.
export type QueryStatus = "loading" | "ok" | "empty" | "unreachable";

export interface PrometheusResult {
  // The last HISTORY_LEN samples of each series, keyed by GPU id, or "all" for a query
  // that returns a single series.
  series: Record<string, (number | null)[]>;
  timestamps: (number | null)[];
  status: QueryStatus;
}

const NO_SAMPLES: (number | null)[] = Array(HISTORY_LEN).fill(null);

/**
 * Polls an instant query every POLL_INTERVAL and keeps a short history of each series it
 * returns. Pass the same `transform` function on every render.
 */
export function usePrometheusQuery(
    query: string,
    transform?: (v: number) => number,
): PrometheusResult {
  const [series, setSeries] = useState<Record<string, (number | null)[]>>({});
  const [timestamps, setTimestamps] = useState<(number | null)[]>(NO_SAMPLES);
  const [status, setStatus] = useState<QueryStatus>("loading");

  useEffect(() => {
    let active = true;

    const poll = async () => {
      let results: { metric: Record<string, string>; value: [number, string] }[];
      try {
        const res = await fetch(`${PROM_BASE}/api/v1/query?query=${encodeURIComponent(query)}`);
        if (!res.ok) throw new Error(res.statusText);
        const json = await res.json();
        if (json.status !== "success") throw new Error(json.error ?? json.status);
        results = json.data?.result ?? [];
      } catch {
        if (active) setStatus("unreachable");
        return;
      }
      if (!active) return;
      if (results.length === 0) {
        setStatus("empty");
        return;
      }
      setStatus("ok");

      const samples = new Map<string, number>();
      for (const r of results) {
        const key = r.metric.gpu_id ?? "all";
        const raw = parseFloat(r.value[1]);
        const val = transform ? transform(raw) : raw;
        if (!isNaN(val) && !samples.has(key)) samples.set(key, Math.round(val * 10) / 10);
      }

      setSeries((prev) => {
        const next: Record<string, (number | null)[]> = {};
        for (const [key, val] of samples) {
          next[key] = [...(prev[key] ?? NO_SAMPLES).slice(1), val];
        }
        // A series that stops reporting leaves a gap, and is dropped once its whole
        // history is empty.
        for (const [key, values] of Object.entries(prev)) {
          if (samples.has(key)) continue;
          const shifted = [...values.slice(1), null];
          if (shifted.some((v) => v !== null)) next[key] = shifted;
        }
        return next;
      });
      setTimestamps((prev) => [...prev.slice(1), Date.now()]);
    };

    void poll();
    const id = setInterval(() => void poll(), POLL_INTERVAL);
    return () => {
      active = false;
      clearInterval(id);
    };
  }, [query, transform]);

  return { series, timestamps, status };
}

// Each query returns one series per GPU id, or a single series, so that a cluster with
// several nodes still gives every line one sample per poll. Range windows must exceed the
// Prometheus scrape interval (15 s in the Helm chart), or polls that land between scrapes
// come back empty.
export const QUERIES: Record<string, string> = {
  activeStreams: "smart_city_active_streams",
  streamFpsTotal: "sum(smart_city_stream_fps)",
  gpuCompute: "avg by (gpu_id) (avg_over_time(gpu_gfx_activity[30s]))",
  gpuMemory: "avg by (gpu_id) (avg_over_time(gpu_used_vram[30s]))",
  // Temperature and power metric names differ by GPU family (Radeon: edge temperature,
  // average package power; Instinct: junction temperature, package power), so each query
  // chains the names with PromQL "or".
  gpuTemp:
    "avg by (gpu_id) " +
    "(avg_over_time(gpu_edge_temperature[30s]) " +
    "or avg_over_time(gpu_junction_temperature[30s]))",
  gpuPower:
    "avg by (gpu_id) " +
    "(avg_over_time(gpu_average_package_power[30s]) " +
    "or avg_over_time(gpu_package_power[30s]) " +
    "or avg_over_time(gpu_power_usage[30s]))",
  // CPU use is averaged over the nodes, and memory in use is added up over them.
  cpuUtil:
    '100 - avg(rate(node_cpu_seconds_total{mode="idle"}[5m])) * 100',
  sysMem:
    "sum(avg_over_time(node_memory_MemTotal_bytes[30s]) - " +
    "avg_over_time(node_memory_MemAvailable_bytes[30s])) " +
    "/ 1024 / 1024 / 1024",
};

export const MB_TO_GB = (v: number): number => v / 1024;
