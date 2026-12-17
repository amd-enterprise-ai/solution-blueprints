// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useEffect, useState } from "react";
import { API_BASE } from "../lib/runtimeConfig";

export interface CityLocation {
  zone_id: string;
  label: string;
}

const NO_LOCATIONS: CityLocation[] = [];
// The API can still be starting when the dashboard first loads.
const RETRY_MS = 5_000;

/** The report locations of a city, by its id in the hotspot config (for example "austin_downtown"). */
export function useLocationsByCity(cityId: string): CityLocation[] {
  const [loaded, setLoaded] = useState<{ cityId: string; locations: CityLocation[] }>({
    cityId: "",
    locations: NO_LOCATIONS,
  });

  useEffect(() => {
    if (!cityId) return;
    const controller = new AbortController();
    let retryTimer: number | null = null;

    const load = () => {
      fetch(
        `${API_BASE}/api/v1/dashboard/locations?city_id=${encodeURIComponent(cityId)}`,
        { signal: controller.signal },
      )
        .then((res) => {
          if (!res.ok) throw new Error(res.statusText);
          return res.json() as Promise<Record<string, CityLocation[]>>;
        })
        .then((data) => {
          if (!controller.signal.aborted) {
            setLoaded({ cityId, locations: data[cityId] ?? NO_LOCATIONS });
          }
        })
        .catch(() => {
          if (!controller.signal.aborted) retryTimer = window.setTimeout(load, RETRY_MS);
        });
    };

    load();
    return () => {
      controller.abort();
      if (retryTimer !== null) window.clearTimeout(retryTimer);
    };
  }, [cityId]);

  return loaded.cityId === cityId ? loaded.locations : NO_LOCATIONS;
}
