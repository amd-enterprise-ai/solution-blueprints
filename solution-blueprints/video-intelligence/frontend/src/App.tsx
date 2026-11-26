// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useCallback, useEffect, useRef, useState } from "react";
import { api, errMsg, postJson, sleep, type Citation, type Health, type ProcessingParams, type TrackData, type Video, type VideoProgress } from "./api";
import Library from "./components/Library";
import Topbar from "./components/Topbar";
import Workspace from "./components/Workspace";
import { SegmentsModal, SettingsModal } from "./components/SettingsModals";
import VideoPromptModal from "./components/VideoPromptModal";

const nextFrame = () => new Promise<void>((r) => requestAnimationFrame(() => r()));

export default function App() {
  const [videos, setVideos] = useState<Video[]>([]);
  const [current, setCurrentState] = useState<Video | null>(null);
  const currentRef = useRef<Video | null>(null);
  const setCurrent = (v: Video | null) => {
    currentRef.current = v;
    setCurrentState(v);
  };
  const isCurrent = (id: string) => currentRef.current?.id === id;

  const [selectNonce, setSelectNonce] = useState(0);
  const [clearNonce, setClearNonce] = useState(0);
  const [toastMsg, setToastMsg] = useState("");
  const toastTimer = useRef<number>();
  const toast = useCallback((msg: string) => {
    setToastMsg(msg);
    window.clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => setToastMsg(""), 3000);
  }, []);

  // null: not indexing. Otherwise the percentage shown on the Reprocess button.
  const [indexPct, setIndexPct] = useState<number | null>(null);
  const [status, setStatus] = useState("");
  const [vpPending, setVpPending] = useState<ProcessingParams | null>(null);

  const [settingsOpen, setSettingsOpen] = useState(false);
  const [segmentsOpen, setSegmentsOpen] = useState(false);
  const [promptOpen, setPromptOpen] = useState(false);

  const player = useRef<HTMLVideoElement>(null);
  const tracked = useRef<HTMLVideoElement>(null);
  const [trackOn, setTrackOnState] = useState(false);
  const trackOnRef = useRef(false);
  const [trackedSrc, setTrackedSrc] = useState<string | null>(null);
  const [trackedReload, setTrackedReload] = useState(0);
  const [trackData, setTrackData] = useState<TrackData | null>(null);
  const [trackObjects, setTrackObjects] = useState("");
  const [trackBusy, setTrackBusy] = useState(false);

  const pollTimer = useRef<number | null>(null);
  const watching = useRef(new Set<string>());

  // The URL is the same every run, so reload explicitly; the server revalidates and only
  // resends once tracking has rewritten the file. Preloading makes the switch instant.
  useEffect(() => {
    tracked.current?.load();
  }, [trackedSrc, trackedReload]);

  const loadVideos = useCallback(async (): Promise<Video[]> => {
    const { videos: list } = await api<{ videos: Video[] }>("/api/videos");
    setVideos(list);
    const pending = list.some((v) => !v.chunk_seconds);
    if (pending && pollTimer.current === null) {
      pollTimer.current = window.setInterval(() => loadVideos().catch(() => {}), 8000);
    } else if (!pending && pollTimer.current !== null) {
      window.clearInterval(pollTimer.current);
      pollTimer.current = null;
    }
    return list;
  }, []);

  const loadVideoParams = async (id: string) => {
    try {
      setVpPending(await api<ProcessingParams>(`/api/videos/${id}/settings/processing`));
    } catch {
      setVpPending(null);
    }
  };

  const watchIndexing = async (id: string) => {
    if (watching.current.has(id)) return;
    watching.current.add(id);
    let st = "";
    let empty = 0;
    let total = 0;
    try {
      for (let i = 0; i < 3600; i++) {
        let p: { status?: string; current?: number; total?: number } = {};
        try {
          p = (await api<VideoProgress>(`/api/videos/${id}/progress`)).index || {};
        } catch {
          /* retry */
        }
        st = p.status || "";
        total = p.total || total;
        if (isCurrent(id) && (p.total || 0) > 0) setIndexPct((100 * (p.current || 0)) / (p.total || 1));
        if (st === "done" || st === "error") break;
        if (!st) {
          empty++;
          try {
            const vv = await api<Video>(`/api/videos/${id}`);
            if (vv.chunk_seconds) {
              st = "done";
              break;
            }
          } catch {
            /* retry */
          }
          if (empty > 5) break;
        } else empty = 0;
        await sleep(1000);
      }
    } finally {
      watching.current.delete(id);
    }
    try {
      const v = await api<Video>(`/api/videos/${id}`);
      if (isCurrent(id)) {
        setCurrent(v);
        setStatus(v.chunk_seconds && v.frames_per_chunk ? "" : st === "error" ? "indexing failed" : "not processed yet");
        loadVideoParams(id);
        setIndexPct(null);
      }
      // Names the video, because indexing keeps running while you look at another one.
      if (st === "done") toast(`${v.name}: indexed ${total} segments`);
    } catch {
      /* ignore */
    }
    loadVideos().catch(() => {});
    if (st === "error" && isCurrent(id)) toast("Indexing failed");
  };

  const attachIfIndexing = async (id: string) => {
    try {
      const p = (await api<VideoProgress>(`/api/videos/${id}/progress`)).index || {};
      if (p.status === "running" || p.status === "starting") {
        if (isCurrent(id)) setIndexPct((p.total || 0) > 0 ? (100 * (p.current || 0)) / (p.total || 1) : 0);
        watchIndexing(id);
      }
    } catch {
      /* ignore */
    }
  };

  const setTrackOn = (on: boolean) => {
    trackOnRef.current = on;
    setTrackOnState(on);
  };

  // Swap between two preloaded video elements (no src change), so there is no reload flash.
  const setTracking = (on: boolean) => {
    if (on === trackOnRef.current) return;
    const a = player.current;
    const b = tracked.current;
    if (!a || !b) return;
    const cur = on ? a : b;
    const nxt = on ? b : a;
    try {
      nxt.currentTime = cur.currentTime || 0;
    } catch {
      /* not seekable yet */
    }
    const wasPlaying = !cur.paused && !cur.ended;
    cur.pause();
    setTrackOn(on);
    if (wasPlaying) nxt.play().catch(() => {});
  };

  const showTracks = (d: TrackData) => {
    setTrackData(d);
    if (d.has_annotated && currentRef.current) {
      setTrackedSrc(`/api/videos/${currentRef.current.id}/tracked`);
      setTrackedReload((n) => n + 1);
    }
  };

  const loadTracks = async (id: string) => {
    try {
      const d = await api<TrackData>(`/api/videos/${id}/tracks`);
      // Show the vocabulary that ran, so a run left blank comes back filled in and editable.
      const vocab = d.classes?.length ? d.classes : d.vocabulary || [];
      if (vocab.length) setTrackObjects(vocab.join(", "));
      if (d.has_annotated && isCurrent(id)) showTracks(d);
    } catch {
      /* ignore */
    }
  };

  const selectVideo = (v: Video) => {
    // Keep both sources when reopening the same video so it is not downloaded again.
    const same = isCurrent(v.id);
    setCurrent(v);
    setSegmentsOpen(false);
    setPromptOpen(false);
    setIndexPct(null);
    loadVideoParams(v.id);
    if (v.chunk_seconds && v.frames_per_chunk) {
      setStatus("");
      // A reprocess started earlier may still be running, so pick its progress back up.
      attachIfIndexing(v.id);
    } else {
      setStatus("Indexing\u2026");
      setIndexPct(0);
      watchIndexing(v.id);
    }
    if (!same) setTrackedSrc(null);
    setTrackOn(false);
    setTrackData(null);
    setSelectNonce((n) => n + 1);
    loadTracks(v.id);
    loadVideos().catch(() => {});
  };

  const seekTo = async (c: { video_id: string; start: number }) => {
    if (!isCurrent(c.video_id)) {
      try {
        selectVideo(await api<Video>(`/api/videos/${c.video_id}`));
      } catch {
        return;
      }
      await nextFrame();
      await nextFrame();
    }
    // Seek whichever player is visible; with the overlay on, the main player is hidden.
    const p = trackOnRef.current && tracked.current?.getAttribute("src") ? tracked.current : player.current;
    if (!p) return;
    const seek = () => {
      p.currentTime = c.start;
      p.play().catch(() => {});
    };
    if (p.readyState >= 1) seek();
    else p.addEventListener("loadedmetadata", seek, { once: true });
    p.scrollIntoView({ behavior: "smooth", block: "center" });
  };

  // Indexing runs on the server and outlives this page, so this only starts it and follows
  // the progress endpoint. Leaving the video, or the page, does not stop it.
  const reprocess = async (id: string) => {
    try {
      await postJson(`/api/videos/${id}/index`, {});
    } catch (e) {
      toast("Reprocess failed: " + errMsg(e));
      return;
    }
    if (isCurrent(id)) {
      setClearNonce((n) => n + 1);
      setIndexPct(0);
    }
    await watchIndexing(id);
  };

  const download = (v: Video) => {
    // Download the tracking-overlay copy when the switch is on for the open video; else the original.
    const isTracked = isCurrent(v.id) && trackOnRef.current;
    const a = document.createElement("a");
    a.href = `/api/videos/${v.id}/${isTracked ? "tracked" : "stream"}`;
    a.download = `${v.name}${isTracked ? "-tracked" : ""}.mp4`;
    document.body.appendChild(a);
    a.click();
    a.remove();
  };

  const rename = async (v: Video) => {
    const name = window.prompt("Rename video", v.name);
    if (name === null) return;
    const trimmed = name.trim();
    if (!trimmed || trimmed === v.name) return;
    try {
      const rec = await api<Video>(`/api/videos/${v.id}`, {
        method: "PATCH",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ name: trimmed }),
      });
      if (isCurrent(v.id)) setCurrent(rec);
      toast("Renamed");
      await loadVideos();
    } catch (e) {
      toast("Rename failed: " + errMsg(e));
    }
  };

  const remove = async (v: Video) => {
    if (!window.confirm(`Delete "${v.name}"? This removes the video and its analysis.`)) return;
    try {
      await api(`/api/videos/${v.id}`, { method: "DELETE" });
      if (isCurrent(v.id)) setCurrent(null);
      toast("Deleted");
      await loadVideos();
    } catch (e) {
      toast("Delete failed: " + errMsg(e));
    }
  };

  const runTracking = async () => {
    const v = currentRef.current;
    if (!v) {
      toast("Select a video first");
      return;
    }
    setTrackBusy(true);
    toast("Tracking started; this can take a little while...");
    const classes = trackObjects.split(",").map((s) => s.trim()).filter(Boolean);
    try {
      const r = await postJson<TrackData>(`/api/videos/${v.id}/track`, { classes });
      showTracks(r);
      await nextFrame();
      setTracking(true);
      toast(`Tracked ${(r.tracks || []).length} objects`);
    } catch (e) {
      toast("Tracking failed: " + errMsg(e));
    }
    setTrackBusy(false);
  };

  const seekTracked = (start: number) => {
    const v = currentRef.current;
    if (!v) return;
    setTracking(true);
    seekTo({ video_id: v.id, start });
  };

  const confirmReprocess = () => {
    const v = currentRef.current;
    if (!v) return;
    if (!window.confirm(`Re-process "${v.name}" with the VLM? This re-captions every segment and rebuilds its index.`)) return;
    reprocess(v.id);
  };

  const applySegments = async (p: ProcessingParams) => {
    const v = currentRef.current;
    if (!v) return;
    try {
      setVpPending(await postJson<ProcessingParams>(`/api/videos/${v.id}/settings/processing`, p));
    } catch (e) {
      toast("Could not save: " + errMsg(e));
      return;
    }
    setSegmentsOpen(false);
    await reprocess(v.id);
  };

  const promptSaved = async (id: string, prompt: string) => {
    // The save can finish after another video was opened, so only the saved one is updated.
    const v = currentRef.current;
    if (v && v.id === id) {
      setCurrent({ ...v, video_prompt: prompt });
      setPromptOpen(false);
    }
    toast(prompt ? "Prompt saved; re-captioning the video" : "Prompt cleared; re-captioning the video");
    await reprocess(id);
  };

  const initDone = useRef(false);
  useEffect(() => {
    if (initDone.current) return;
    initDone.current = true;
    // Open on the top video (a preloaded sample on a fresh install) instead of an empty workspace.
    // The server adds the samples just after it starts, so wait for that before picking one.
    (async () => {
      await loadVideos().catch(() => {});
      for (let i = 0; i < 60; i++) {
        try {
          if (!(await api<Health>("/api/health")).samples_loading) break;
        } catch {
          /* server still starting */
        }
        await sleep(1000);
      }
      const vs = await loadVideos().catch(() => [] as Video[]);
      if (!currentRef.current && vs.length) selectVideo(vs[0]);
    })();
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      setSettingsOpen(false);
      setSegmentsOpen(false);
      setPromptOpen(false);
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      if (pollTimer.current !== null) window.clearInterval(pollTimer.current);
    };
    // Runs once on mount.
  }, []);

  return (
    <div className="app-shell">
      <Topbar onSettings={() => setSettingsOpen(true)} />
      <div className="workspace">
        <Library
          videos={videos}
          currentId={current?.id ?? null}
          onSelect={selectVideo}
          onDownload={download}
          onRename={rename}
          onDelete={remove}
          onUploaded={(rec) => {
            loadVideos().catch(() => {});
            if (rec) selectVideo(rec);
          }}
          toast={toast}
        />
        <main className="main">
          {!current ? (
            <div className="empty welcome">Upload a video and select it to ask questions or generate a timestamped analysis.</div>
          ) : (
            <Workspace
              current={current}
              selectNonce={selectNonce}
              clearNonce={clearNonce}
              status={status}
              indexPct={indexPct}
              vpPending={vpPending}
              player={player}
              tracked={tracked}
              trackOn={trackOn}
              trackedSrc={trackedSrc}
              trackData={trackData}
              trackObjects={trackObjects}
              setTrackObjects={setTrackObjects}
              trackBusy={trackBusy}
              onToggleTracking={setTracking}
              onTrack={runTracking}
              onSeekTracked={seekTracked}
              onSeek={(c: Citation) => seekTo(c)}
              onReprocess={confirmReprocess}
              onOpenSegments={() => setSegmentsOpen(true)}
              onOpenPrompt={() => setPromptOpen(true)}
            />
          )}
        </main>
      </div>
      <SettingsModal open={settingsOpen} onClose={() => setSettingsOpen(false)} toast={toast} />
      <SegmentsModal open={segmentsOpen} params={vpPending} onClose={() => setSegmentsOpen(false)} onApply={applySegments} toast={toast} />
      {current && (
        <VideoPromptModal
          open={promptOpen}
          video={current}
          onClose={() => setPromptOpen(false)}
          onSaved={promptSaved}
          onFresh={(prompt) => {
            const v = currentRef.current;
            if (v) setCurrent({ ...v, video_prompt: prompt });
          }}
          toast={toast}
        />
      )}
      <div className={"toast" + (toastMsg ? " show" : "")}>{toastMsg}</div>
    </div>
  );
}
