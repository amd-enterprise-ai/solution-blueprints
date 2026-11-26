// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useEffect, useState } from "react";
import type { PipelineInfoResponse, PipelineStage } from "../types/api";

/**
 * Fetches GET /pipeline once and caches the result at module scope -- the stage
 * list is fixed per deployment, so every component instance (a fresh one mounts
 * on every analysis run, since StageProgress only renders during the loading
 * phase) can share a single fetch instead of re-requesting it each time.
 */

let cachedStages: Promise<PipelineStage[]> | null = null;

function fetchStages(): Promise<PipelineStage[]> {
  if (!cachedStages) {
    cachedStages = fetch("/pipeline")
      .then((resp) => {
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        return resp.json() as Promise<PipelineInfoResponse>;
      })
      .then((data) => data.stages)
      .catch((err) => {
        cachedStages = null; // allow a retry on the next call instead of caching a failure forever
        throw err;
      });
  }
  return cachedStages;
}

/** Returns [] until the real stage list has loaded (or if the fetch fails). */
export function usePipelineStages(): PipelineStage[] {
  const [stages, setStages] = useState<PipelineStage[]>([]);

  useEffect(() => {
    let cancelled = false;
    fetchStages()
      .then((s) => {
        if (!cancelled) setStages(s);
      })
      .catch(() => {
        /* leave stages empty -- StageProgress renders gracefully with none */
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return stages;
}
