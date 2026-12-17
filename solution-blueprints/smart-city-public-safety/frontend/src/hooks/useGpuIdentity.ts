// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useEffect, useState } from "react";
import { API_BASE } from "../lib/runtimeConfig";

export interface GpuIdentityResponse {
  name: string | null;
  vram_gb: number | null;
  count: number;
  platform?: string | null;
}

// The pipeline records the GPU model when it starts, so an answer without a name is
// asked again for a while.
const RETRY_MS = 15_000;
const MAX_ATTEMPTS = 40;

// Null while unanswered. The name is null where the driver exposes no product name.
export function useGpuIdentity() {
  const [identity, setIdentity] = useState<GpuIdentityResponse | null>(null);

  useEffect(() => {
    let cancelled = false;
    let timer: number | null = null;
    let attempts = 0;

    const fetchIdentity = async () => {
      attempts += 1;
      try {
        const res = await fetch(`${API_BASE}/api/v1/system/gpu`);
        if (res.ok) {
          const data = (await res.json()) as GpuIdentityResponse;
          if (cancelled) return;
          setIdentity(data);
          if (data.name) return;
        }
      } catch {
        // Retried below; the built-in label stays in place meanwhile.
      }
      if (!cancelled && attempts < MAX_ATTEMPTS) {
        timer = window.setTimeout(() => void fetchIdentity(), RETRY_MS);
      }
    };

    void fetchIdentity();
    return () => {
      cancelled = true;
      if (timer !== null) window.clearTimeout(timer);
    };
  }, []);

  return identity;
}
