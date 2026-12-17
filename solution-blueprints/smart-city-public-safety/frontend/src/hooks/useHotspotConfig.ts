// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useEffect, useState } from "react";
import { API_BASE } from "../lib/runtimeConfig";

export interface HotspotStyle {
  color: string;
  radius: number;
  pulse: boolean;
}

export interface HotspotMainLocation {
  id: string;
  label: string;
  center: [number, number];
  zoom: number;
}

// The parts of the API's hotspot config that the dashboard reads.
export interface HotspotConfig {
  main_locations: HotspotMainLocation[];
  styles: Record<string, HotspotStyle>;
}

const FALLBACK_STYLES: Record<string, HotspotStyle> = {
  critical: { color: "#ED1C24", radius: 10, pulse: true },
  safe: { color: "#22C55E", radius: 6, pulse: false },
};

// Used until the API answers, and kept when it cannot be reached.
const FALLBACK_CONFIG: HotspotConfig = {
  main_locations: [
    {
      id: "austin_downtown",
      label: "Austin Downtown, TX",
      center: [30.2672, -97.7431],
      zoom: 13,
    },
    {
      id: "dallas_downtown",
      label: "Dallas Downtown, TX",
      center: [32.7767, -96.797],
      zoom: 13,
    },
    {
      id: "houston_downtown",
      label: "Houston Downtown, TX",
      center: [29.7604, -95.3698],
      zoom: 13,
    },
  ],
  styles: FALLBACK_STYLES,
};

export function useHotspotConfig() {
  const [config, setConfig] = useState<HotspotConfig>(FALLBACK_CONFIG);

  useEffect(() => {
    const controller = new AbortController();
    fetch(`${API_BASE}/api/v1/dashboard/hotspot-config`, { signal: controller.signal })
      .then((res) => (res.ok ? (res.json() as Promise<HotspotConfig>) : null))
      .then((data) => {
        if (data && Array.isArray(data.main_locations) && data.main_locations.length > 0) {
          // Every severity keeps a style, so markers need no fallback of their own.
          setConfig({
            main_locations: data.main_locations,
            styles: { ...FALLBACK_STYLES, ...data.styles },
          });
        }
      })
      .catch(() => {
        // Fallback config remains active.
      });
    return () => controller.abort();
  }, []);

  return { config };
}
