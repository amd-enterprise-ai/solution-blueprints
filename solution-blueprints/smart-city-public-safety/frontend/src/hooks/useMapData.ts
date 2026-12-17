// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

/**
 * useMapData - fetches the camera map for a city, refreshes it on an interval, and
 * applies live counts from /ws/counts.
 */

import { useCallback, useEffect, useRef, useState, useTransition } from "react";
import { API_BASE, WS_BASE } from "../lib/runtimeConfig";

// The fields of a camera in the map response that the dashboard reads.
export interface CameraMarker {
  stream_id: number;
  location_name: string;
  lat: number;
  lon: number;
  severity: "SAFE" | "CRITICAL";
  person_count: number;
  stream_status: string;
  webrtc_whep_url?: string | null;
  tooltip_width?: number | null;
  tooltip_aspect_ratio?: string | null;
}

export interface MapData {
  cameras: CameraMarker[];
}

const MAX_RECONNECT_DELAY = 30_000;
const INITIAL_RECONNECT_DELAY = 1_000;

export function useMapData(refreshMs = 10_000, cityLabel?: string) {
  const [mapData, setMapData] = useState<MapData | null>(null);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  const wsRef = useRef<WebSocket | null>(null);
  const reconnectDelayRef = useRef(INITIAL_RECONNECT_DELAY);
  const reconnectTimerRef = useRef<number | null>(null);
  const [, startTransition] = useTransition();

  const prevCityRef = useRef(cityLabel);
  const abortRef = useRef<AbortController | null>(null);
  const hasDataRef = useRef(false);

  const fetchMapData = useCallback(async () => {
    abortRef.current?.abort();
    const ac = new AbortController();
    abortRef.current = ac;

    // On city switch, clear stale data so React unmounts old
    // CamCard/WhepPlayer components immediately.
    if (prevCityRef.current !== cityLabel) {
      prevCityRef.current = cityLabel;
      setMapData(null);
      setFailed(false);
      hasDataRef.current = false;
    }

    // Show the loading spinner only when there is nothing to show yet
    // (initial load or city switch). Periodic refreshes update in place
    // so existing camera feeds stay mounted and keep streaming.
    if (!hasDataRef.current) {
      setLoading(true);
    }
    try {
      const params = new URLSearchParams();
      if (cityLabel) params.set("city", cityLabel);
      const res = await fetch(
        `${API_BASE}/api/v1/dashboard/map?${params.toString()}`,
        { signal: ac.signal },
      );
      if (res.ok) {
        const data: MapData = await res.json();
        if (!ac.signal.aborted) {
          setMapData(data);
          setFailed(false);
          hasDataRef.current = true;
        }
      } else if (!ac.signal.aborted) {
        setFailed(true);
      }
    } catch (err: unknown) {
      if (err instanceof DOMException && err.name === "AbortError") return;
      setFailed(true);
    } finally {
      if (!ac.signal.aborted) setLoading(false);
    }
  }, [cityLabel]);

  // REST is the source of the camera list; the WebSocket only patches counts between
  // refreshes.
  useEffect(() => {
    void fetchMapData();
    const id = setInterval(() => void fetchMapData(), refreshMs);
    return () => {
      clearInterval(id);
      abortRef.current?.abort();
    };
  }, [fetchMapData, refreshMs]);

  const handleWsMessage = useCallback(
    (ev: MessageEvent) => {
      try {
        const msg = JSON.parse(ev.data as string);
        if (msg.type === "count_update") {
          const { stream_id, person_count, severity } = msg.data;
          startTransition(() => {
            setMapData((prev) => {
              // The API pushes every live stream every two seconds. Most pushes are for
              // another city or repeat the count, and those leave the state as it is so
              // that nothing renders again.
              const index = prev ? prev.cameras.findIndex((cam) => cam.stream_id === stream_id) : -1;
              if (!prev || index < 0) return prev;
              const cam = prev.cameras[index];
              if (cam.person_count === person_count && cam.severity === severity) return prev;
              const cameras = prev.cameras.slice();
              cameras[index] = { ...cam, person_count, severity };
              return { ...prev, cameras };
            });
          });
        }
      } catch {
        // ignore malformed frames
      }
    },
    [startTransition]
  );

  // WebSocket with exponential backoff reconnection
  useEffect(() => {
    // Per run: a socket closed by this run's cleanup must not reconnect, even after the
    // effect has started again on the same component.
    let disposed = false;

    const connect = () => {
      if (disposed) return;

      const ws = new WebSocket(`${WS_BASE}/ws/counts`);
      wsRef.current = ws;

      ws.onopen = () => {
        reconnectDelayRef.current = INITIAL_RECONNECT_DELAY;
      };

      ws.onmessage = handleWsMessage;

      // A failed connection also closes, so this covers errors too.
      ws.onclose = () => {
        if (disposed) return;
        const delay = reconnectDelayRef.current;
        reconnectDelayRef.current = Math.min(delay * 2, MAX_RECONNECT_DELAY);
        reconnectTimerRef.current = window.setTimeout(connect, delay);
      };
    };

    connect();

    return () => {
      disposed = true;
      if (reconnectTimerRef.current) {
        clearTimeout(reconnectTimerRef.current);
      }
      wsRef.current?.close();
    };
  }, [handleWsMessage]);

  return { mapData, loading, failed };
}
