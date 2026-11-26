// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useState, type RefObject } from "react";
import type { Citation, ProcessingParams, TrackData, Video } from "../api";
import AskPanel from "./AskPanel";
import SummaryPanel from "./SummaryPanel";
import TrackPanel from "./TrackPanel";
import { ProgressRing } from "./ui";

type Tab = "ask" | "summary" | "track";

type Props = {
  current: Video;
  selectNonce: number;
  clearNonce: number;
  status: string;
  indexPct: number | null;
  vpPending: ProcessingParams | null;
  player: RefObject<HTMLVideoElement>;
  tracked: RefObject<HTMLVideoElement>;
  trackOn: boolean;
  trackedSrc: string | null;
  trackData: TrackData | null;
  trackObjects: string;
  setTrackObjects: (s: string) => void;
  trackBusy: boolean;
  onToggleTracking: (on: boolean) => void;
  onTrack: () => void;
  onSeekTracked: (start: number) => void;
  onSeek: (c: Citation) => void;
  onReprocess: () => void;
  onOpenSegments: () => void;
  onOpenPrompt: () => void;
};

const BUSY_TITLE = "Available once processing finishes";

export default function Workspace(p: Props) {
  const [tab, setTab] = useState<Tab>("ask");
  const { current } = p;
  const indexing = p.indexPct !== null;
  const prompt = (current.video_prompt || "").trim();
  // Hidden until the video is indexed, since applying a change re-runs indexing.
  const showSegments = !!p.vpPending && !!current.chunk_seconds;

  return (
    <div>
      <div className="vhead">
        <div className="vtitle">{current.name}</div>
        <span className="hint status">{p.status}</span>
        <button
          className={"ghost" + (prompt ? " set" : "")}
          disabled={indexing}
          title={indexing ? BUSY_TITLE : prompt ? `Prompt for this video:\n${prompt}` : "Add a prompt for this video"}
          onClick={p.onOpenPrompt}
        >
          Video prompt
        </button>
        {showSegments && p.vpPending && (
          <button
            className="ghost"
            disabled={indexing}
            title={indexing ? BUSY_TITLE : "Segment length, and how many frames are described in each segment. Click to change."}
            onClick={p.onOpenSegments}
          >
            {Math.round(p.vpPending.chunk_seconds)}s &times; {p.vpPending.frames_per_chunk} frames
          </button>
        )}
        <button
          className="ghost"
          disabled={indexing}
          title="Re-caption every segment with the VLM and rebuild the index"
          onClick={p.onReprocess}
        >
          {indexing ? <ProgressRing pct={p.indexPct || 0} /> : "Reprocess (VLM)"}
        </button>
      </div>
      <video
        ref={p.player}
        className="player"
        controls
        src={`/api/videos/${current.id}/stream`}
        style={{ display: p.trackOn ? "none" : "block" }}
      />
      <video
        ref={p.tracked}
        className="player"
        controls
        preload="auto"
        src={p.trackedSrc ?? undefined}
        style={{ display: p.trackOn ? "block" : "none" }}
      />
      {p.trackData?.has_annotated && (
        <div className="view-toggle">
          <label className="switch">
            <input type="checkbox" checked={p.trackOn} onChange={(e) => p.onToggleTracking(e.target.checked)} />
            <span className="sw-track"><span className="sw-knob" /></span>
            <span>Tracking overlay: <b>{p.trackOn ? "ON" : "OFF"}</b></span>
          </label>
        </div>
      )}
      <div className="tabs">
        {(["ask", "summary", "track"] as Tab[]).map((t) => (
          <div key={t} className={"tab" + (tab === t ? " active" : "")} onClick={() => setTab(t)}>
            {t === "ask" ? "Ask" : t === "summary" ? "Summary" : "Track"}
          </div>
        ))}
      </div>
      <div style={{ display: tab === "ask" ? "block" : "none" }}>
        <AskPanel key={`${current.id}-${p.selectNonce}-${p.clearNonce}`} current={current} onSeek={p.onSeek} />
      </div>
      <div style={{ display: tab === "summary" ? "block" : "none" }}>
        <SummaryPanel key={`${current.id}-${p.selectNonce}`} videoId={current.id} clearSignal={p.clearNonce} />
      </div>
      <div style={{ display: tab === "track" ? "block" : "none" }}>
        <TrackPanel
          data={p.trackData}
          objects={p.trackObjects}
          setObjects={p.setTrackObjects}
          busy={p.trackBusy}
          onTrack={p.onTrack}
          onSeekTracked={p.onSeekTracked}
        />
      </div>
    </div>
  );
}
