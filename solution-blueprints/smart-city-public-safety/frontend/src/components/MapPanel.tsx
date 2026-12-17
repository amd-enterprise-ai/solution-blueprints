// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import {
  useEffect,
  useCallback,
  useMemo,
  useState,
  useRef,
  memo,
  useId,
  type CSSProperties,
} from "react";
import Hls from "hls.js";
import {
  PureCircleMarker,
  PureMapContainer,
  PureTileLayer,
  PureTooltip,
} from "./map/PureLeafletMap";
import { useLeafletMap } from "./map/LeafletMapContext";
import Place from "@mui/icons-material/Place";
import "leaflet/dist/leaflet.css";
import { useAppSelector, useAppDispatch } from "../store";
import { selectMode, selectMainLocationId } from "../features/app/appSelectors";
import { setSelectedMainLocationId } from "../features/app/appSlice";
import type { Severity } from "../features/app/appSlice";
import { AnimatedNumber } from "../hooks/AnimatedNumber";
import { useHotspotConfig } from "../hooks/useHotspotConfig";
import { useMapData } from "../hooks/useMapData";
import { useLiveAlerts, type Alert } from "../hooks/useAlerts";
import { formatAlertTime } from "../lib/formatTime";
import { LIVE, statusNote } from "../lib/streamStatus";
import {
  HLS_CONFIG,
  ICE_SERVERS,
  VIDEO_TRANSPORT,
  hlsUrlFromWhep,
} from "../lib/videoTransport";
import "../styles/components/MapPanel.css";

// The base map is the topographic map of The National Map of the U.S. Geological Survey,
// which is in the public domain and covers the United States. VITE_MAP_TILE_URL and
// VITE_MAP_TILE_ATTRIBUTION name another tile source when the image is built.
const USGS_TILES =
  "https://basemap.nationalmap.gov/arcgis/rest/services/USGSTopo/MapServer/tile/{z}/{y}/{x}";
const MAP_TILE_URL = (import.meta.env.VITE_MAP_TILE_URL as string) || USGS_TILES;
const MAP_TILE_ATTRIBUTION =
  (import.meta.env.VITE_MAP_TILE_ATTRIBUTION as string) ||
  "U.S. Geological Survey, The National Map";
// The deepest zoom level the source has tiles for. The map enlarges those when zoomed in
// further. The USGS map stops at 16; most other sources go to 19.
const MAP_TILE_MAX_NATIVE_ZOOM = MAP_TILE_URL === USGS_TILES ? 16 : 19;
const TOOLTIP_OFFSET: [number, number] = [0, -8];
// Marker colour of a camera that has no live data, and so no severity.
const OFFLINE_MARKER_COLOR = "#8A8B8E";

interface CameraData {
  stream_id: number;
  lat: number;
  lon: number;
  name: string;
  count: number;
  sev: Severity;
  status: string;
  live: boolean;
  webrtcWhepUrl?: string;
  tooltipWidth?: number;
  tooltipAspectRatio?: string;
}

function MapInvalidator() {
  const map = useLeafletMap();
  const mode = useAppSelector(selectMode);

  useEffect(() => {
    if (!map) return;
    const timer = setTimeout(() => map.invalidateSize(), 400);
    return () => clearTimeout(timer);
  }, [mode, map]);

  useEffect(() => {
    if (!map) return;
    const container = map.getContainer();
    if (!container || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => map.invalidateSize());
    ro.observe(container);
    return () => ro.disconnect();
  }, [map]);

  return null;
}

function FlyTo({ center, zoom }: { center: [number, number]; zoom: number }) {
  const map = useLeafletMap();
  useEffect(() => {
    if (!map) return;
    map.flyTo(center, zoom, { duration: 1.2 });
  }, [center, zoom, map]);
  return null;
}

function useZoom(initial: number) {
  const map = useLeafletMap();
  const [zoom, setZoom] = useState(() => map?.getZoom() ?? initial);

  useEffect(() => {
    if (!map) return;
    const handleZoomEnd = () => setZoom(map.getZoom());
    map.on("zoomend", handleZoomEnd);
    return () => {
      map.off("zoomend", handleZoomEnd);
    };
  }, [map]);

  return zoom;
}

function zoomScale(zoom: number): number {
  if (zoom >= 16) return 0.7;
  if (zoom >= 14) return 1.0;
  if (zoom >= 12) return 1.4;
  return 1.8;
}

const FILL_VIDEO: CSSProperties = {
  display: "block",
  width: "100%",
  height: "100%",
  objectFit: "cover",
};

const TOOLTIP_USES_WEBRTC = VIDEO_TRANSPORT === "webrtc";

// Upper bound on waiting for ICE gathering before the WHEP offer is sent.
const ICE_GATHER_TIMEOUT_MS = 1_500;

// ----------------------------------------------------------------
// WHEP connection pool
//
// Keeps peer connections open across tooltip open/close so
// re-hovering a marker shows video without renegotiating. A
// connection opens on marker mouseover.
// ----------------------------------------------------------------

const POOL_RETRY_LIMIT = 4;
const POOL_RETRY_BASE_MS = 2_500;

interface _PoolEntry {
  pc: RTCPeerConnection;
  streamReady: Promise<MediaStream>;
  failed: boolean;
  onFailed: (() => void) | null;
}

const _whepPool = new Map<string, _PoolEntry>();

function _poolEvict(whepUrl: string, entry: _PoolEntry) {
  entry.pc.close();
  if (_whepPool.get(whepUrl) === entry) _whepPool.delete(whepUrl);
}

function _poolConnect(whepUrl: string): _PoolEntry {
  const existing = _whepPool.get(whepUrl);
  if (existing && !existing.failed) return existing;
  if (existing) _poolEvict(whepUrl, existing);

  const pc = new RTCPeerConnection({ iceServers: ICE_SERVERS });
  let resolveStream!: (s: MediaStream) => void;
  let rejectStream!: (e: Error) => void;
  const streamReady = new Promise<MediaStream>((res, rej) => {
    resolveStream = res;
    rejectStream = rej;
  });

  const entry: _PoolEntry = { pc, streamReady, failed: false, onFailed: null };
  _whepPool.set(whepUrl, entry);

  // Video only: the pipeline publishes no audio track.
  pc.addTransceiver("video", { direction: "recvonly" });

  pc.ontrack = (ev) => resolveStream(ev.streams[0]);

  pc.onconnectionstatechange = () => {
    const s = pc.connectionState;
    if (s === "failed" || s === "closed") {
      entry.failed = true;
      rejectStream(new Error("connection_failed"));
      entry.onFailed?.();
    }
  };

  // Some browsers only transition iceConnectionState to "failed" without
  // ever setting connectionState to "failed". Handle both.
  pc.oniceconnectionstatechange = () => {
    if (pc.iceConnectionState === "failed") {
      entry.failed = true;
      rejectStream(new Error("ice_failed"));
      entry.onFailed?.();
    }
  };

  const url = new URL(whepUrl, window.location.origin).toString();
  (async () => {
    try {
      const offer = await pc.createOffer();
      await pc.setLocalDescription(offer);

      // Wait for ICE gathering to complete (or hit the cap) so the SDP sent
      // to MediaMTX includes every local host candidate.
      if (pc.iceGatheringState !== "complete") {
        await Promise.race([
          new Promise<void>((resolve) => {
            const onState = () => {
              if (pc.iceGatheringState === "complete") {
                pc.removeEventListener("icegatheringstatechange", onState);
                resolve();
              }
            };
            pc.addEventListener("icegatheringstatechange", onState);
          }),
          new Promise<void>((resolve) =>
            setTimeout(resolve, ICE_GATHER_TIMEOUT_MS),
          ),
        ]);
      }

      // localDescription carries the gathered candidates; offer.sdp does not.
      const sdpToSend = pc.localDescription?.sdp ?? offer.sdp;
      const res = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/sdp" },
        body: sdpToSend,
      });
      if (!res.ok) {
        entry.failed = true;
        pc.close();
        rejectStream(new Error(`whep_${res.status}`));
        return;
      }
      const answerSdp = await res.text();
      await pc.setRemoteDescription({
        type: "answer",
        sdp: answerSdp,
      });
    } catch (err) {
      entry.failed = true;
      pc.close();
      rejectStream(
        err instanceof Error ? err : new Error("whep_error"),
      );
    }
  })();

  return entry;
}

function _poolCleanAll() {
  for (const [, entry] of _whepPool) entry.pc.close();
  _whepPool.clear();
}

// ----------------------------------------------------------------
// usePooledStream - resolves a cached or new MediaStream for a URL
// ----------------------------------------------------------------

interface PooledStreamState {
  url: string;
  stream: MediaStream | null;
  failed: boolean;
}

function usePooledStream(whepUrl: string | undefined) {
  const [result, setResult] = useState<PooledStreamState | null>(null);

  useEffect(() => {
    if (!whepUrl) return;

    let cancelled = false;
    let retryTimer: number | null = null;
    let attempts = 0;
    let currentEntry: _PoolEntry | null = null;

    const tryConnect = () => {
      if (cancelled) return;
      const entry = _poolConnect(whepUrl);
      currentEntry = entry;
      entry.streamReady
        .then((s) => {
          if (!cancelled) {
            // If any track has ended (PC renegotiated / disconnected since
            // the stream was first captured), evict and fast-retry rather
            // than handing a dead stream to the video element.
            if (s.getTracks().some((t) => t.readyState === "ended")) {
              _poolEvict(whepUrl, entry);
              currentEntry = null;
              attempts += 1;
              if (attempts <= POOL_RETRY_LIMIT) {
                retryTimer = window.setTimeout(tryConnect, 200);
              } else {
                setResult({ url: whepUrl, stream: null, failed: true });
              }
              return;
            }
            setResult({ url: whepUrl, stream: s, failed: false });
            entry.onFailed = () => {
              if (cancelled) return;
              setResult({ url: whepUrl, stream: null, failed: false });
              _poolEvict(whepUrl, entry);
              currentEntry = null;
              attempts += 1;
              if (attempts <= POOL_RETRY_LIMIT) {
                const delay =
                  POOL_RETRY_BASE_MS * Math.pow(1.5, attempts - 1);
                retryTimer = window.setTimeout(tryConnect, delay);
              } else {
                setResult({ url: whepUrl, stream: null, failed: true });
              }
            };
          }
        })
        .catch(() => {
          if (cancelled) return;
          if (currentEntry) currentEntry.onFailed = null;
          currentEntry = null;
          attempts += 1;
          if (attempts <= POOL_RETRY_LIMIT) {
            const delay =
              POOL_RETRY_BASE_MS * Math.pow(1.5, attempts - 1);
            retryTimer = window.setTimeout(tryConnect, delay);
          } else {
            setResult({ url: whepUrl, stream: null, failed: true });
          }
        });
    };

    tryConnect();

    return () => {
      cancelled = true;
      if (retryTimer !== null) clearTimeout(retryTimer);
      if (currentEntry) currentEntry.onFailed = null;
      setResult(null);
    };
  }, [whepUrl]);

  const current = result && result.url === whepUrl ? result : null;
  return { stream: current?.stream ?? null, failed: current?.failed ?? false };
}

// ----------------------------------------------------------------
// TooltipVideo: plays HLS, or the pooled WebRTC stream with HLS
// fallback, and reconnects a frozen WebRTC stream
// ----------------------------------------------------------------

const TOOLTIP_SPINNER_WRAP: CSSProperties = {
  position: "absolute",
  inset: 0,
  display: "flex",
  alignItems: "center",
  justifyContent: "center",
  pointerEvents: "none",
};

// If WebRTC has not started playing within this window, fall back to HLS, which is served
// over the same gateway origin and needs no separate WebRTC media port.
const TOOLTIP_HLS_FALLBACK_MS = 6000;

const TooltipVideo = memo(function TooltipVideo({
  whepUrl,
  reserveSpace,
  width,
  aspectRatio,
}: {
  whepUrl?: string;
  reserveSpace: boolean;
  width?: number;
  aspectRatio?: string;
}) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const { stream, failed } = usePooledStream(
    TOOLTIP_USES_WEBRTC ? whepUrl : undefined,
  );
  const [playing, setPlaying] = useState(false);
  const [hlsFor, setHlsFor] = useState<string | null>(null);
  const hlsActive = whepUrl !== undefined && hlsFor === whepUrl;

  // HLS starts at once in HLS mode, or when WebRTC has not started playing in time.
  useEffect(() => {
    if (!whepUrl || playing || hlsActive) return;
    const timer = window.setTimeout(
      () => setHlsFor(whepUrl),
      TOOLTIP_USES_WEBRTC ? TOOLTIP_HLS_FALLBACK_MS : 0,
    );
    return () => window.clearTimeout(timer);
  }, [whepUrl, playing, hlsActive]);

  // The HLS player lives until the stream changes or the tooltip closes.
  useEffect(() => {
    if (!hlsActive || !whepUrl) return;
    const video = videoRef.current;
    if (!video) return;
    let hls: Hls | null = null;
    video.srcObject = null;
    const url = hlsUrlFromWhep(whepUrl);
    // hls.js first, as for the camera tiles; native HLS only where hls.js cannot run.
    if (Hls.isSupported()) {
      hls = new Hls(HLS_CONFIG);
      hls.loadSource(url);
      hls.attachMedia(video);
    } else if (video.canPlayType("application/vnd.apple.mpegurl")) {
      video.src = url;
      video.play().catch(() => undefined);
    }
    return () => {
      hls?.destroy();
      video.removeAttribute("src");
      setHlsFor(null);
    };
  }, [hlsActive, whepUrl]);

  // autoPlay does not start a programmatically set srcObject inside the Leaflet
  // tooltip, so play() is called explicitly.
  useEffect(() => {
    const video = videoRef.current;
    if (!video || !stream || hlsActive) return;
    video.srcObject = stream;
    const onPlay = () => setPlaying(true);
    video.addEventListener("playing", onPlay);
    // "canplay" fires earlier than "playing" on some browsers and covers
    // the case where the video resumes without a full play/pause cycle.
    video.addEventListener("canplay", onPlay);
    video.play().catch(() => {
      // Autoplay was blocked or the stream is not ready; the "playing" listener
      // catches the later start.
    });
    return () => {
      video.removeEventListener("playing", onPlay);
      video.removeEventListener("canplay", onPlay);
      video.srcObject = null;
      setPlaying(false);
    };
  }, [stream, hlsActive]);

  // A live stream's currentTime keeps advancing. If it stalls for three
  // consecutive checks, treat the stream as frozen and force a reconnect.
  useEffect(() => {
    if (!playing || !whepUrl) return;
    const video = videoRef.current;
    if (!video) return;
    let lastTime = video.currentTime;
    let stuckCount = 0;
    const timer = setInterval(() => {
      if (!videoRef.current) return;
      const cur = videoRef.current.currentTime;
      if (cur === lastTime) {
        if (++stuckCount >= 3) {
          clearInterval(timer);
          const poolEntry = _whepPool.get(whepUrl);
          if (poolEntry && !poolEntry.failed) {
            poolEntry.failed = true;
            poolEntry.onFailed?.();
          }
        }
      } else {
        lastTime = cur;
        stuckCount = 0;
      }
    }, 2_000);
    return () => clearInterval(timer);
  }, [playing, whepUrl]);

  const containerStyle = useMemo(
    () => ({
      width: width ?? 220,
      aspectRatio: aspectRatio ?? "16/9",
      background: "#111",
      borderRadius: 3,
      overflow: "hidden",
      marginTop: 6,
      position: "relative" as const,
    }),
    [width, aspectRatio],
  );

  if (!reserveSpace) return null;

  return (
    <div style={containerStyle}>
      <video
        ref={videoRef}
        autoPlay
        muted
        playsInline
        style={FILL_VIDEO}
      />
      {whepUrl && !playing && !hlsActive && !failed && (
        <div style={TOOLTIP_SPINNER_WRAP}>
          <span className="map-loading-spinner" />
        </div>
      )}
      {failed && !hlsActive && (
        <div style={TOOLTIP_SPINNER_WRAP}>
          <span style={{ color: "#888", fontSize: 11 }}>No signal</span>
        </div>
      )}
    </div>
  );
});

const HotspotMarkers = memo(function HotspotMarkers({
  onTooltipOpenChange,
}: {
  onTooltipOpenChange: (open: boolean) => void;
}) {
  const zoom = useZoom(13);
  const scale = zoomScale(zoom);
  const { config } = useHotspotConfig();
  const selectedMainLocationId = useAppSelector(selectMainLocationId);
  const [activeTooltip, setActiveTooltip] = useState<{
    locationId: string;
    streamId: number;
  } | null>(null);
  const activeTooltipStreamId =
    activeTooltip?.locationId === selectedMainLocationId ? activeTooltip.streamId : null;
  const selectedMainLocation = useMemo(
    () => config.main_locations.find((loc) => loc.id === selectedMainLocationId),
    [config.main_locations, selectedMainLocationId]
  );
  const { mapData } = useMapData(10_000, selectedMainLocation?.label);

  const markers = mapData?.cameras;
  const cameras: CameraData[] = useMemo(() => {
    if (!markers?.length) return [];
    return markers.map((c) => ({
      stream_id: c.stream_id,
      lat: c.lat,
      lon: c.lon,
      name: c.location_name,
      count: c.person_count,
      sev: (c.severity === "CRITICAL" ? "critical" : "safe") as Severity,
      status: c.stream_status,
      live: c.stream_status === LIVE,
      webrtcWhepUrl: c.webrtc_whep_url ?? undefined,
      tooltipWidth: c.tooltip_width ?? undefined,
      tooltipAspectRatio: c.tooltip_aspect_ratio ?? undefined,
    }));
  }, [markers]);

  // Pooled connections belong to the selected city's cameras.
  useEffect(() => () => _poolCleanAll(), [selectedMainLocationId]);

  // The alert pop-ups give way while a hover card is open. A marker can go away with its
  // card open, so the card counts as open only while its camera is still listed.
  const tooltipOpen = cameras.some((cam) => cam.stream_id === activeTooltipStreamId);
  useEffect(() => {
    onTooltipOpenChange(tooltipOpen);
  }, [tooltipOpen, onTooltipOpenChange]);

  return (
    <>
      {cameras.map((cam) => {
        // The style follows the severity the marker shows now, which a pushed count can
        // have changed since the map was last fetched.
        const styleCfg = config.styles[cam.sev];
        const r = Math.round(styleCfg.radius * scale);
        // A stream that is not LIVE has no current severity, so its marker is grey and dimmed
        // and does not pulse.
        const color = cam.live ? styleCfg.color : OFFLINE_MARKER_COLOR;
        const pulse = cam.live && styleCfg.pulse;
        return (
          <PureCircleMarker
            key={`marker-${cam.stream_id}`}
            center={[cam.lat, cam.lon]}
            radius={r}
            pathOptions={{
              color,
              fillColor: color,
              fillOpacity: cam.live ? 0.5 : 0.15,
              weight: 2,
              opacity: cam.live ? 0.9 : 0.35,
              className: pulse ? "hotspot-pulse" : "",
            }}
            eventHandlers={{
              mouseover: () => {
                if (!TOOLTIP_USES_WEBRTC || !cam.live || !cam.webrtcWhepUrl) return;
                // Connect ahead of the tooltip for the marker under the pointer only,
                // not for every camera of the city.
                _poolConnect(cam.webrtcWhepUrl).streamReady.catch(() => {
                  // The active TooltipVideo owns visible failure state.
                });
              },
              tooltipopen: () =>
                setActiveTooltip({
                  locationId: selectedMainLocationId,
                  streamId: cam.stream_id,
                }),
              tooltipclose: () => {
                setActiveTooltip((current) =>
                  current?.streamId === cam.stream_id ? null : current,
                );
              },
            }}
          >
            <PureTooltip direction="top" offset={TOOLTIP_OFFSET}>
              {cam.live ? (
                <div className="hotspot-tooltip">
                  <b>{cam.name}</b>
                  <div className="hotspot-tooltip__row">
                    Count: <AnimatedNumber value={cam.count} className="mono" />
                    <span style={{ marginLeft: 8 }}>
                      Severity:{" "}
                      <span style={{ color }}>{cam.sev.toUpperCase()}</span>
                    </span>
                  </div>
                  <TooltipVideo
                    whepUrl={
                      activeTooltipStreamId === cam.stream_id
                        ? cam.webrtcWhepUrl
                        : undefined
                    }
                    reserveSpace={Boolean(cam.webrtcWhepUrl)}
                    width={cam.tooltipWidth}
                    aspectRatio={cam.tooltipAspectRatio}
                  />
                </div>
              ) : (
                <div className="hotspot-tooltip">
                  <b>{cam.name}</b>
                  <div className="hotspot-tooltip__row">{statusNote(cam.status).label}</div>
                </div>
              )}
            </PureTooltip>
          </PureCircleMarker>
        );
      })}
    </>
  );
});


interface AlertToast {
  id: string;
  text: string;
  time: string;
  exiting?: boolean;
}

const MAX_VISIBLE_ALERTS = 4;
const MAX_PENDING_ALERTS = 10;
const ALERT_STAGGER_MS = 1200;
// How long a pop-up stays on screen.
const ALERT_LIFETIME_MS = 20_000;
// Matches the .alert-toast transition in MapPanel.css.
const ALERT_EXIT_MS = 350;

interface AlertStreamProps {
  // Names of the selected city's cameras; undefined until the city's map data has loaded.
  cityLocationNames?: Set<string>;
  hidden: boolean;
}

/**
 * Pops up the alerts the API pushes while this is on screen, one at a time and
 * ALERT_STAGGER_MS apart. A pop-up leaves after ALERT_LIFETIME_MS, or sooner to keep at
 * most MAX_VISIBLE_ALERTS on screen. The parent gives each city its own instance, so a
 * city switch starts empty.
 */
const AlertStream = memo(function AlertStream({
  cityLocationNames,
  hidden,
}: AlertStreamProps) {
  const [toasts, setToasts] = useState<AlertToast[]>([]);
  // Ids of the pop-ups on screen that are not leaving yet, newest first.
  const shownRef = useRef<string[]>([]);
  const pendingRef = useRef<AlertToast[]>([]);
  const drainingRef = useRef(false);
  const timersRef = useRef<Set<number>>(new Set());
  const locationNamesRef = useRef(cityLocationNames);
  useEffect(() => {
    locationNamesRef.current = cityLocationNames;
  });

  const later = useCallback((run: () => void, delayMs: number) => {
    const id = window.setTimeout(() => {
      timersRef.current.delete(id);
      run();
    }, delayMs);
    timersRef.current.add(id);
  }, []);

  useEffect(() => {
    const timers = timersRef.current;
    return () => timers.forEach((id) => window.clearTimeout(id));
  }, []);

  const dismiss = useCallback(
    (id: string) => {
      if (!shownRef.current.includes(id)) return;
      shownRef.current = shownRef.current.filter((shown) => shown !== id);
      setToasts((prev) => prev.map((t) => (t.id === id ? { ...t, exiting: true } : t)));
      later(() => setToasts((prev) => prev.filter((t) => t.id !== id)), ALERT_EXIT_MS);
    },
    [later],
  );

  const drain = useCallback(
    function showNext() {
      const toast = pendingRef.current.shift();
      if (!toast) {
        drainingRef.current = false;
        return;
      }
      drainingRef.current = true;
      setToasts((prev) => [toast, ...prev]);
      shownRef.current.unshift(toast.id);
      later(() => dismiss(toast.id), ALERT_LIFETIME_MS);
      if (shownRef.current.length > MAX_VISIBLE_ALERTS) {
        dismiss(shownRef.current[shownRef.current.length - 1]);
      }
      later(showNext, ALERT_STAGGER_MS);
    },
    [dismiss, later],
  );

  const onAlert = useCallback(
    (alert: Alert) => {
      // A pushed alert carries no city, so it is matched on the selected city's camera
      // names, and dropped while those have not loaded.
      if (!locationNamesRef.current?.has(alert.location_name)) return;
      const known =
        shownRef.current.includes(alert.alert_id) ||
        pendingRef.current.some((t) => t.id === alert.alert_id);
      if (known) return;
      pendingRef.current.push({
        id: alert.alert_id,
        text: alert.description || `Alert at ${alert.location_name}`,
        time: formatAlertTime(alert.timestamp),
      });
      if (pendingRef.current.length > MAX_PENDING_ALERTS) pendingRef.current.shift();
      if (!drainingRef.current) drain();
    },
    [drain],
  );
  useLiveAlerts(onAlert);

  return (
    <div className={`alert-stream${hidden ? " alert-stream--hidden" : ""}`}>
      {toasts.map((t) => (
        <div
          key={t.id}
          className={`alert-toast${t.exiting ? " alert-toast--exit" : ""}`}
        >
          <div className="alert-toast__body">
            <span className="alert-toast__text">{t.text}</span>
            <span className="alert-toast__time mono">{t.time}</span>
          </div>
        </div>
      ))}
    </div>
  );
});

export default function MapPanel() {
  const mode = useAppSelector(selectMode);
  const selectedMainLocationId = useAppSelector(selectMainLocationId);
  const dispatch = useAppDispatch();
  const { config } = useHotspotConfig();
  const locations = config.main_locations;
  const selectedIdx = Math.max(
    0,
    locations.findIndex((l) => l.id === selectedMainLocationId)
  );
  // The hotspot config always holds at least one location.
  const loc = locations[selectedIdx];
  const selectedCityLabel = locations[selectedIdx]?.label;
  const { mapData: cityMapData, loading: mapLoading } = useMapData(10_000, selectedCityLabel);
  const cityStreamCount = cityMapData?.cameras.length ?? 0;
  const cityLocationNames = useMemo(
    () => (cityMapData ? new Set(cityMapData.cameras.map((c) => c.location_name)) : undefined),
    [cityMapData],
  );
  const [tooltipOpen, setTooltipOpen] = useState(false);
  const [dropdownOpen, setDropdownOpen] = useState(false);
  const dropdownRef = useRef<HTMLDivElement>(null);
  const dropdownId = useId();

  useEffect(() => {
    if (!dropdownOpen) return;
    const handler = (e: MouseEvent) => {
      if (dropdownRef.current && !dropdownRef.current.contains(e.target as Node)) {
        setDropdownOpen(false);
      }
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, [dropdownOpen]);

  useEffect(() => {
    if (locations.length === 0) return;
    const exists = locations.some((location) =>
      location.id === selectedMainLocationId
    );
    if (!exists) {
      dispatch(setSelectedMainLocationId(locations[0].id));
    }
  }, [dispatch, locations, selectedMainLocationId]);


  return (
    <div className="map-panel">
      <div className="map-inner">
        <PureMapContainer
          center={loc.center}
          zoom={loc.zoom}
          zoomControl={false}
          attributionControl
          style={{ width: "100%", height: "100%" }}
        >
          <PureTileLayer
            attribution={MAP_TILE_ATTRIBUTION}
            url={MAP_TILE_URL}
            maxNativeZoom={MAP_TILE_MAX_NATIVE_ZOOM}
            maxZoom={20}
          />
          <MapInvalidator />
          <FlyTo center={loc.center} zoom={loc.zoom} />
          <HotspotMarkers onTooltipOpenChange={setTooltipOpen} />
        </PureMapContainer>
      </div>

      <div
        ref={dropdownRef}
        className={`map-city-select${dropdownOpen ? " map-city-select--open" : ""}`}
        role="combobox"
        aria-expanded={dropdownOpen}
        aria-haspopup="listbox"
        aria-controls={dropdownId}
        onClick={() => setDropdownOpen((o) => !o)}
      >
        <Place sx={{ fontSize: 13, color: "var(--text-muted)" }} />
        <span className="map-city-select__value">
          {locations[selectedIdx]?.label ?? "Select city"}
        </span>
        <span className={`map-city-select__chevron${dropdownOpen ? " map-city-select__chevron--open" : ""}`}>
          ▾
        </span>
        {dropdownOpen && (
          <ul
            id={dropdownId}
            className="map-city-select__menu"
            role="listbox"
          >
            {locations.map((l, i) => (
              <li
                key={l.id}
                role="option"
                aria-selected={i === selectedIdx}
                className={`map-city-select__option${i === selectedIdx ? " map-city-select__option--active" : ""}`}
                onClick={(e) => {
                  e.stopPropagation();
                  dispatch(setSelectedMainLocationId(l.id));
                  setDropdownOpen(false);
                }}
              >
                {l.label}
              </li>
            ))}
          </ul>
        )}
      </div>
      {mapLoading && (
        <div className="map-loading-overlay">
          <span className="map-loading-spinner" />
        </div>
      )}

      <div className="map-info-overlay">
        <span className="info-chip">
          {`Live City Map - ${cityStreamCount} Camera${cityStreamCount !== 1 ? "s" : ""}`}
        </span>
      </div>
      {mode === "ops" && (
        <AlertStream
          key={selectedMainLocationId}
          cityLocationNames={cityLocationNames}
          hidden={tooltipOpen}
        />
      )}
    </div>
  );
}
