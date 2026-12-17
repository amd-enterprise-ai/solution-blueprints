// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import {
  memo,
  useRef,
  useCallback,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import Hls from "hls.js";
import { useAppSelector, useAppDispatch } from "../store";
import { selectMainLocationId, selectSeverityFilter } from "../features/app/appSelectors";
import { setSeverityFilter } from "../features/app/appSlice";
import type { Severity } from "../features/app/appSlice";
import { AnimatedNumber } from "../hooks/AnimatedNumber";
import { useHotspotConfig } from "../hooks/useHotspotConfig";
import { useMapData } from "../hooks/useMapData";
import { API_BASE } from "../lib/runtimeConfig";
import { LIVE, STARTING, statusNote } from "../lib/streamStatus";
import {
  HLS_CONFIG,
  ICE_SERVERS,
  VIDEO_TRANSPORT,
  hlsUrlFromWhep,
} from "../lib/videoTransport";
import "../styles/components/CameraPanel.css";

const STREAM_LIMIT = 100;

type StreamStats = {
  id: number;
  fps: number;
  latency_ms: number;
};

type CameraFeed = {
  streamId: number;
  name: string;
  personCount: number;
  severity: "SAFE" | "CRITICAL";
  whepUrl: string | null;
  fps: number | null;
  latencyMs: number | null;
  status: string;
};

const FILL_VIDEO: React.CSSProperties = {
  display: "block",
  width: "100%",
  height: "100%",
  objectFit: "cover",
};

// A detection-only stream carries one view, not two side by side, so it is letterboxed
// to fit the 2:1 tile.
const FIT_VIDEO: React.CSSProperties = { ...FILL_VIDEO, objectFit: "contain" };

// The dashboard API serves detection-only streams on the _detection path.
const DETECTION_ONLY_WHEP = /_detection\/whep$/;

// If WebRTC media has not connected within this window, fall back to HLS.
const WEBRTC_FALLBACK_MS = 4000;

// A visible tile whose video makes no progress for this long, or whose video element
// reports an error, is rebuilt from scratch. Retrying inside the player is not enough:
// MediaMTX ties a stream's media playlist to the session its master playlist request
// opens, so only a fresh load of the master playlist gets a stalled tile a new session.
const STALL_MS = 10_000;
const WATCHDOG_INTERVAL_MS = 2000;
const REBUILD_BACKOFF_MS = [2000, 5000, 10_000, 30_000];

// How long a tile stays connected after it scrolls out of view.
const DISCONNECT_AFTER_MS = 5000;

/**
 * Live stream player for a MediaMTX endpoint. Plays HLS over the gateway by default;
 * WebRTC (WHEP) with HLS fallback when VITE_VIDEO_TRANSPORT is "webrtc". Both serve the
 * same annotated stream.
 */
const WhepPlayer = memo(function WhepPlayer({
  whepUrl,
  style,
}: {
  whepUrl: string;
  style?: React.CSSProperties;
}) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const [generation, setGeneration] = useState(0);
  const rebuildsRef = useRef(0);

  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;

    let aborted = false;
    let rebuildTimer: number | null = null;
    const requestRebuild = () => {
      if (aborted || rebuildTimer !== null) return;
      const delay = REBUILD_BACKOFF_MS[Math.min(rebuildsRef.current, REBUILD_BACKOFF_MS.length - 1)];
      rebuildsRef.current += 1;
      rebuildTimer = window.setTimeout(() => {
        if (!aborted) setGeneration((g) => g + 1);
      }, delay);
    };

    // A hidden page pauses its videos, so time spent hidden does not count as a stall.
    let lastTime = video.currentTime;
    let lastProgressAt = performance.now();
    const watchdog = window.setInterval(() => {
      const now = performance.now();
      if (document.visibilityState !== "visible") {
        lastProgressAt = now;
        return;
      }
      if (video.currentTime !== lastTime) {
        // Only time moving forward is playback, and ends the backoff. Loading a new
        // source sets the time back to zero, which is a change without any video.
        if (video.currentTime > lastTime) rebuildsRef.current = 0;
        lastTime = video.currentTime;
        lastProgressAt = now;
        return;
      }
      if (video.paused && video.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA) {
        video.play().catch(() => {
          // Retried on the next tick; a tile that still cannot play is rebuilt below.
        });
      }
      if (video.error || now - lastProgressAt > STALL_MS) requestRebuild();
    }, WATCHDOG_INTERVAL_MS);
    const onVideoError = () => requestRebuild();
    video.addEventListener("error", onVideoError);
    const stopWatchdog = () => {
      window.clearInterval(watchdog);
      if (rebuildTimer !== null) window.clearTimeout(rebuildTimer);
      video.removeEventListener("error", onVideoError);
    };

    let hls: Hls | null = null;
    let usingHls = false;

    const startHls = () => {
      if (aborted || usingHls) return;
      usingHls = true;
      video.srcObject = null;
      const url = hlsUrlFromWhep(whepUrl);
      // Chromium browsers report native HLS support as well, so hls.js is tried first and
      // every browser that can run it gets HLS_CONFIG.
      if (!Hls.isSupported()) {
        if (video.canPlayType("application/vnd.apple.mpegurl")) video.src = url;
        return;
      }
      const inst = new Hls(HLS_CONFIG);
      // Fatal network and media errors get hls.js's own recovery first; anything left
      // stalled is rebuilt by the watchdog.
      inst.on(Hls.Events.ERROR, (_evt: unknown, data: { fatal: boolean; type: string }) => {
        if (aborted || !data.fatal) return;
        if (data.type === Hls.ErrorTypes.NETWORK_ERROR) {
          inst.startLoad();
        } else if (data.type === Hls.ErrorTypes.MEDIA_ERROR) {
          inst.recoverMediaError();
        } else {
          requestRebuild();
        }
      });
      inst.loadSource(url);
      inst.attachMedia(video);
      hls = inst;
    };

    if (VIDEO_TRANSPORT !== "webrtc") {
      startHls();
      return () => {
        aborted = true;
        stopWatchdog();
        if (hls) hls.destroy();
        video.srcObject = null;
        video.removeAttribute("src");
      };
    }

    const pc = new RTCPeerConnection({ iceServers: ICE_SERVERS });
    pc.addTransceiver("video", { direction: "recvonly" });
    pc.addTransceiver("audio", { direction: "recvonly" });
    pc.ontrack = (ev) => {
      if (video.srcObject !== ev.streams[0]) {
        video.srcObject = ev.streams[0];
      }
    };

    const startHlsFromWebrtc = () => {
      try {
        pc.close();
      } catch {
        // peer connection already closed
      }
      startHls();
    };

    pc.onconnectionstatechange = () => {
      if (pc.connectionState === "failed") {
        startHlsFromWebrtc();
      }
    };

    const fallbackTimer = window.setTimeout(() => {
      if (pc.connectionState !== "connected") startHlsFromWebrtc();
    }, WEBRTC_FALLBACK_MS);

    const url = new URL(whepUrl, window.location.origin).toString();
    (async () => {
      try {
        const offer = await pc.createOffer();
        await pc.setLocalDescription(offer);
        if (aborted) return;
        const res = await fetch(url, {
          method: "POST",
          headers: { "Content-Type": "application/sdp" },
          body: offer.sdp,
        });
        if (!res.ok || aborted) {
          startHlsFromWebrtc();
          return;
        }
        const answerSdp = await res.text();
        await pc.setRemoteDescription({ type: "answer", sdp: answerSdp });
      } catch {
        startHlsFromWebrtc();
      }
    })();

    return () => {
      aborted = true;
      stopWatchdog();
      window.clearTimeout(fallbackTimer);
      try {
        pc.close();
      } catch {
        // already closed
      }
      if (hls) hls.destroy();
      video.srcObject = null;
      video.removeAttribute("src");
    };
  }, [whepUrl, generation]);

  return <video ref={videoRef} autoPlay muted playsInline style={style} />;
});

const CamCard = memo(function CamCard({
  feed,
}: {
  feed: CameraFeed;
}) {
  // Only a live stream has video, a count and a severity to show.
  const live = feed.status === LIVE;
  const sev = feed.severity === "CRITICAL" ? "critical" : "safe";
  const count = feed.personCount;
  const sevLabel = sev === "critical" ? "CRITICAL" : "SAFE";
  const sevClass = live && sev === "critical" ? "sev-critical" : "";
  const detectionOnly = feed.whepUrl !== null && DETECTION_ONLY_WHEP.test(feed.whepUrl);
  const note = statusNote(feed.status);

  // Connect while the card is on screen, and disconnect once it has been off screen for
  // DISCONNECT_AFTER_MS. Every connected tile is a continuous video download, so only
  // the tiles in view stay connected. The delay keeps a tile that is scrolled past and
  // back from reconnecting.
  const cardRef = useRef<HTMLDivElement>(null);
  const [mounted, setMounted] = useState(false);
  useEffect(() => {
    const el = cardRef.current;
    if (!el) return;
    let disconnectTimer: number | null = null;
    const cancelDisconnect = () => {
      if (disconnectTimer !== null) {
        window.clearTimeout(disconnectTimer);
        disconnectTimer = null;
      }
    };
    const obs = new IntersectionObserver((entries) => {
      const entry = entries[entries.length - 1];
      if (!entry) return;
      if (entry.isIntersecting) {
        cancelDisconnect();
        setMounted(true);
      } else if (disconnectTimer === null) {
        disconnectTimer = window.setTimeout(() => {
          disconnectTimer = null;
          setMounted(false);
        }, DISCONNECT_AFTER_MS);
      }
    });
    obs.observe(el);
    return () => {
      obs.disconnect();
      cancelDisconnect();
    };
  }, []);

  if (!live) {
    return (
      <div ref={cardRef} className="cam-card">
        <div className="cam-card__videos">
          <div className="cam-card__note">
            {feed.status === STARTING && <span className="cam-loading__spinner" />}
            <span className="cam-card__note-label">{note.label}</span>
            <span className="cam-card__note-detail">{note.detail}</span>
          </div>
        </div>
        <div className="cam-card__data">
          <span className="cam-card__location">{feed.name}</span>
        </div>
      </div>
    );
  }

  return (
    <div ref={cardRef} className={`cam-card ${sevClass}`}>
      <div className="cam-card__videos">
        {feed.whepUrl && mounted ? (
          <WhepPlayer
            whepUrl={feed.whepUrl}
            style={detectionOnly ? FIT_VIDEO : FILL_VIDEO}
          />
        ) : (
          <div className="cam-card__unavailable">
            {feed.whepUrl ? "" : "Stream unavailable"}
          </div>
        )}
        <div
          className={`cam-card__panel-labels${detectionOnly ? " cam-card__panel-labels--single" : ""}`}
        >
          <span className="cam-card__panel-label">DETECTION</span>
          {!detectionOnly && <span className="cam-card__panel-label">DENSITY</span>}
        </div>
        <span className={`cam-card__sev-badge cam-card__sev-badge--${sev}`}>
          {sevLabel}
        </span>
      </div>
      <div className="cam-card__data">
        <span className="cam-card__location">{feed.name}</span>
        <AnimatedNumber value={count} className="cam-card__stat mono" />
        <span className="cam-card__stat mono">
          {feed.fps != null ? `${feed.fps.toFixed(1)} fps` : "-- fps"}
        </span>
        <span className="cam-card__stat mono">
          {feed.latencyMs != null ? `${Math.round(feed.latencyMs)} ms` : "-- ms"}
        </span>
        {sev === "critical" && <span className="cam-card__alert mono">ALERT</span>}
      </div>
    </div>
  );
});

const SEV_OPTIONS: {
  key: "all" | Severity;
  label: string;
  color?: string;
}[] = [
    { key: "all", label: "All" },
    { key: "critical", label: "Critical", color: "var(--sev-critical)" },
    { key: "safe", label: "Safe", color: "var(--sev-safe)" },
  ];

export default function CameraPanel() {
  const dispatch = useAppDispatch();
  const severityFilter = useAppSelector(selectSeverityFilter);
  const selectedMainLocationId = useAppSelector(selectMainLocationId);
  const { config } = useHotspotConfig();
  const selectedCityLabel = useMemo(
    () => config.main_locations.find((loc) => loc.id === selectedMainLocationId)?.label,
    [config.main_locations, selectedMainLocationId],
  );
  const { mapData, failed: mapFailed } = useMapData(10_000, selectedCityLabel);

  const [streamStatsById, setStreamStatsById] = useState<Record<number, StreamStats>>({});

  useEffect(() => {
    let cancelled = false;

    const fetchStreams = async () => {
      try {
        const res = await fetch(`${API_BASE}/api/v1/streams`);
        if (!res.ok) return;
        const data = (await res.json()) as StreamStats[];
        if (cancelled) return;
        const byId = data.reduce<Record<number, StreamStats>>((acc, item) => {
          acc[item.id] = item;
          return acc;
        }, {});
        setStreamStatsById(byId);
      } catch {
        // Keep last successful stats on transient backend/network failures.
      }
    };

    void fetchStreams();
    const id = window.setInterval(fetchStreams, 10_000);
    return () => {
      cancelled = true;
      window.clearInterval(id);
    };
  }, []);

  const cameras = mapData?.cameras;
  const allCameras = useMemo(
    () =>
      [...(cameras ?? [])]
        .sort((a, b) => a.stream_id - b.stream_id)
        .slice(0, STREAM_LIMIT),
    [cameras],
  );

  const handleSevClick = useCallback(
    (sev: "all" | Severity) => {
      dispatch(setSeverityFilter(severityFilter === sev ? "all" : sev));
    },
    [severityFilter, dispatch],
  );

  // A camera without live data has no severity, so it is listed under "All" only.
  const feeds = allCameras.map((camera) => {
    const stats = streamStatsById[camera.stream_id];
    const live = camera.stream_status === LIVE;
    const displaySev: Severity | null = !live
      ? null
      : camera.severity === "CRITICAL"
        ? "critical"
        : "safe";
    return {
      feed: {
        streamId: camera.stream_id,
        name: camera.location_name || `cam${camera.stream_id}`,
        personCount: camera.person_count,
        severity: camera.severity,
        whepUrl: camera.webrtc_whep_url ?? null,
        fps: stats?.fps ?? null,
        latencyMs: stats?.latency_ms ?? null,
        status: camera.stream_status,
      } satisfies CameraFeed,
      displaySev,
    };
  });

  const filtered = feeds.filter(
    ({ displaySev }) => severityFilter === "all" || displaySev === severityFilter,
  );

  const totalCritical = feeds.filter((f) => f.displaySev === "critical").length;
  const totalSafe = feeds.filter((f) => f.displaySev === "safe").length;

  let body: ReactNode;
  if (!mapData) {
    body = mapFailed ? (
      <div className="cam-empty">Camera data unavailable</div>
    ) : (
      <div className="cam-loading">
        <span className="cam-loading__spinner" />
        <span className="cam-loading__label">Loading feeds…</span>
      </div>
    );
  } else if (filtered.length === 0) {
    body = (
      <div className="cam-empty">
        {feeds.length === 0 ? "No cameras in this city" : "No cameras match this filter"}
      </div>
    );
  } else {
    body = (
      <div className="cam-grid" key={selectedMainLocationId}>
        {filtered.map(({ feed }) => (
          <CamCard key={feed.streamId} feed={feed} />
        ))}
      </div>
    );
  }

  return (
    <div className="cam-panel">
      <div className="cam-header">
        <span className="panel-title">Camera Feeds</span>
        <span style={{ flex: 1 }} />
        <div className="sev-chip-group">
          {SEV_OPTIONS.map((opt) => {
            const count =
              opt.key === "all"
                ? feeds.length
                : opt.key === "critical"
                  ? totalCritical
                  : totalSafe;
            const isActive = severityFilter === opt.key;
            return (
              <button
                key={opt.key}
                className={`sev-chip sev-chip--${opt.key} ${isActive ? "sev-chip--active" : ""}`}
                onClick={() => handleSevClick(opt.key)}
              >
                {opt.color && (
                  <span
                    className={`sev-chip__dot ${opt.key === "critical" ? "sev-chip__dot--pulse" : ""}`}
                    style={{ background: opt.color }}
                  />
                )}
                <span className="sev-chip__label">{opt.label}</span>
                <span className="sev-chip__count">{count}</span>
              </button>
            );
          })}
        </div>
      </div>

      <div className="cam-body">{body}</div>
    </div>
  );
}
