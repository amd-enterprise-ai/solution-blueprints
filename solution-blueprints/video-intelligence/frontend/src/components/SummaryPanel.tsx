// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { api, errMsg, postJson, sleep, type Analysis, type VideoProgress } from "../api";
import { ProgressRing } from "./ui";

export default function SummaryPanel({ videoId, clearSignal }: { videoId: string; clearSignal: number }) {
  const [prompt, setPrompt] = useState("Summarize the video's key events in chronological order, with timestamps.");
  const [analysis, setAnalysis] = useState<Analysis | null>(null);
  const [error, setError] = useState("");
  const [pct, setPct] = useState<number | null>(null);

  useEffect(() => {
    api<Analysis>(`/api/videos/${videoId}/analysis`).then(setAnalysis).catch(() => {});
  }, [videoId]);

  // A reprocess clears the shown analysis, which no longer matches the new captions.
  const firstSignal = useRef(clearSignal);
  useEffect(() => {
    if (clearSignal === firstSignal.current) return;
    setAnalysis(null);
    setError("");
  }, [clearSignal]);

  const analyze = async () => {
    const stop = { done: false };
    setPct(0);
    setAnalysis(null);
    setError("");
    const poll = (async () => {
      while (!stop.done) {
        try {
          const p = (await api<VideoProgress>(`/api/videos/${videoId}/progress`)).analyze || {};
          if (!stop.done && (p.total || 0) > 0) setPct((100 * (p.current || 0)) / (p.total || 1));
        } catch {
          /* keep polling */
        }
        if (stop.done) break;
        await sleep(1000);
      }
    })();
    try {
      const r = await postJson<Analysis>(`/api/videos/${videoId}/analyze`, { prompt: prompt.trim() });
      stop.done = true;
      setPct(100);
      setAnalysis(r);
    } catch (e) {
      stop.done = true;
      setError("Error: " + errMsg(e));
    }
    await poll;
    setPct(null);
  };

  return (
    <div>
      <label className="fld">Summarization prompt</label>
      <textarea rows={3} value={prompt} onChange={(e) => setPrompt(e.target.value)} />
      <button className="primary" disabled={pct !== null} onClick={analyze}>
        {pct !== null ? <ProgressRing pct={pct} /> : "Analyze video"}
      </button>
      <div className="hint">
        Builds a timestamped analysis (overview, timeline, key observations) via recursive summarization.
      </div>
      {error && <div className="card">{error}</div>}
      {analysis?.markdown && (
        <>
          <div className="card md">
            <ReactMarkdown remarkPlugins={[remarkGfm]}>{analysis.markdown}</ReactMarkdown>
          </div>
          {!!analysis.chunks?.length && (
            <div className="card">
              <h2 className="card-title">Segment timeline</h2>
              {analysis.chunks.map((c, i) => (
                <div key={i} className="chunk">
                  <span className="ts">[{c.start}-{c.end}s]</span>
                  {c.caption}
                </div>
              ))}
            </div>
          )}
        </>
      )}
    </div>
  );
}
