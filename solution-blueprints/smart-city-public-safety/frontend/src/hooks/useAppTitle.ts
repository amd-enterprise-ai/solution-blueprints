// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useEffect, useState } from "react";
import { API_BASE } from "../lib/runtimeConfig";

// Shown until the API answers, and when it sends no title.
const FALLBACK_TITLE = "Smart City Public Safety";

// The API can start after the dashboard is first opened, so it is asked again for a while.
const RETRY_MS = 5_000;
const MAX_ATTEMPTS = 60;

// The display title is the chart's com.amd.aim.title annotation, which reaches the API as
// APP_TITLE and comes back from its health endpoint.
export function useAppTitle(): string {
  const [title, setTitle] = useState(FALLBACK_TITLE);

  useEffect(() => {
    let cancelled = false;
    let timer: number | null = null;
    let attempts = 0;

    const fetchTitle = async () => {
      attempts += 1;
      try {
        const res = await fetch(`${API_BASE}/api/v1/health`);
        if (res.ok) {
          const data = (await res.json()) as { title?: string };
          if (cancelled) return;
          if (data.title) {
            setTitle(data.title);
            document.title = data.title;
          }
          return;
        }
      } catch {
        // Asked again below; the fallback title stays in place meanwhile.
      }
      if (!cancelled && attempts < MAX_ATTEMPTS) {
        timer = window.setTimeout(() => void fetchTitle(), RETRY_MS);
      }
    };

    void fetchTitle();
    return () => {
      cancelled = true;
      if (timer !== null) window.clearTimeout(timer);
    };
  }, []);

  return title;
}
