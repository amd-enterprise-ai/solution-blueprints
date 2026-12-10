// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useCallback, useEffect, useRef, useState } from "react";
import { clearToolCache } from "../lib/api";

/**
 * How long a manual reload may stay busy. A normal tool call takes about a
 * second over a slow link, and one reload runs a few of them; 30 s is far
 * beyond that, yet short enough that the user is not left waiting.
 */
export const RELOAD_TIMEOUT_MS = 30_000;

/**
 * A panel's reload counter and the state of a manual reload.
 *
 * The shared tool answers are up to 8 s old, so `reload` drops them first. A
 * manual reload stays busy until every effect that hands its work to `track`
 * has finished, and stamps `updatedAt` when none of them failed; otherwise it
 * sets `failed`. A reload that is still open after `RELOAD_TIMEOUT_MS` ends
 * as failed, so a hung request cannot lock the control. Polls and events use
 * `refresh`, which is neither busy nor stamped.
 */
export function useReload() {
  const [tick, setTick] = useState(0);
  const [reloading, setReloading] = useState(false);
  const [updatedAt, setUpdatedAt] = useState<number | null>(null);
  const [failedLast, setFailedLast] = useState(false);
  const count = useRef(0);
  /** The first tick that belongs to the manual reload under way, if any. */
  const since = useRef(Infinity);
  const open = useRef(0);
  const failed = useRef(false);
  const mounted = useRef(false);
  /** Identifies the manual reload under way; work from an older one is ignored. */
  const generation = useRef(0);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      clearTimeout(timer.current);
    };
  }, []);

  const refresh = useCallback(() => {
    count.current += 1;
    setTick(count.current);
  }, []);

  const reload = useCallback(() => {
    clearToolCache();
    failed.current = false;
    open.current = 0;
    generation.current += 1;
    const mine = generation.current;
    refresh();
    since.current = count.current;
    setReloading(true);
    setFailedLast(false);
    clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      if (generation.current !== mine) return;
      since.current = Infinity;
      setReloading(false);
      setFailedLast(true);
    }, RELOAD_TIMEOUT_MS);
  }, [refresh]);

  /** Whether the effect run for this tick belongs to a manual reload. */
  const manual = useCallback((forTick: number) => forTick >= since.current, []);

  /**
   * Count the work an effect starts for this tick as part of the manual
   * reload. The work resolves to false, or rejects, when it failed. It counts
   * even if the effect is cancelled meanwhile, so the busy state always ends.
   */
  const track = useCallback(
    (forTick: number, work: Promise<boolean | void>) => {
      if (forTick < since.current) return;
      open.current += 1;
      const mine = generation.current;
      void work
        .then(
          (ok) => ok !== false,
          () => false,
        )
        .then((ok) => {
          if (mine !== generation.current) return;
          if (!ok) failed.current = true;
          open.current -= 1;
          if (open.current > 0) return;
          clearTimeout(timer.current);
          since.current = Infinity;
          if (!mounted.current) return;
          setReloading(false);
          if (failed.current) setFailedLast(true);
          else setUpdatedAt(Date.now());
        });
    },
    [],
  );

  return { tick, refresh, reload, reloading, updatedAt, failed: failedLast, manual, track };
}
