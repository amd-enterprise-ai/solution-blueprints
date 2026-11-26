// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useState } from "react";
import { errMsg, fmtSpan, type Citation, type Video } from "../api";
import { Spinner } from "./ui";

type Exchange = { id: number; q: string; answer: string; started: boolean; citations: Citation[]; done: boolean };

type StreamEvent = { type?: string; citations?: Citation[]; text?: string; message?: string };

function CiteChip({ c, current, onSeek }: { c: Citation; current: Video; onSeek: (c: Citation) => void }) {
  const [imgOk, setImgOk] = useState(true);
  return (
    <div className="cite" onClick={() => onSeek(c)}>
      {imgOk && <img src={`/api/videos/${c.video_id}/keyframe/${c.segment_id}`} alt="" onError={() => setImgOk(false)} />}
      <span>
        {c.video_id === current.id ? "" : `${c.video} \u00b7 `}seg{c.segment_id} &middot; {fmtSpan(c.start, c.end)}
      </span>
    </div>
  );
}

// Chips are keyed by segment like the answer's citations; unused ones stay collapsed.
function Citations({ ex, current, onSeek }: { ex: Exchange; current: Video; onSeek: (c: Citation) => void }) {
  if (!ex.done || !ex.citations.length) return null;
  const refs = new Set((ex.answer.match(/seg\s*\d+/gi) || []).map((s) => parseInt(s.replace(/\D/g, ""), 10)));
  const cited = ex.citations.filter((c) => refs.has(c.segment_id));
  const rest = ex.citations.filter((c) => !refs.has(c.segment_id));
  const chip = (c: Citation, i: number) => <CiteChip key={`${c.video_id}-${c.segment_id}-${i}`} c={c} current={current} onSeek={onSeek} />;
  return (
    <>
      {cited.length > 0 && <div className="citations">{cited.map(chip)}</div>}
      {rest.length > 0 && (
        <details>
          <summary className="hint">
            {cited.length ? `${rest.length} other segments searched` : `${rest.length} segments searched`}
          </summary>
          <div className="citations">{rest.map(chip)}</div>
        </details>
      )}
    </>
  );
}

export default function AskPanel({ current, onSeek }: { current: Video; onSeek: (c: Citation) => void }) {
  const [question, setQuestion] = useState("");
  const [archive, setArchive] = useState(false);
  const [chat, setChat] = useState<Exchange[]>([]);

  const update = (id: number, patch: Partial<Exchange>) =>
    setChat((list) => list.map((ex) => (ex.id === id ? { ...ex, ...patch } : ex)));

  const ask = async () => {
    const q = question.trim();
    if (!q) return;
    setQuestion("");
    const id = Date.now();
    // Newest exchange at the top, right under the question box.
    setChat((list) => [{ id, q, answer: "", started: false, citations: [], done: false }, ...list]);
    let answer = "";
    let citations: Citation[] = [];
    let started = false;
    try {
      const resp = await fetch(`/api/videos/${current.id}/ask/stream`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ question: q, archive }),
      });
      if (!resp.ok || !resp.body) throw new Error("HTTP " + resp.status);
      const reader = resp.body.getReader();
      const dec = new TextDecoder();
      let buf = "";
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let nl: number;
        while ((nl = buf.indexOf("\n")) >= 0) {
          const line = buf.slice(0, nl);
          buf = buf.slice(nl + 1);
          if (!line.trim()) continue;
          let ev: StreamEvent;
          try {
            ev = JSON.parse(line) as StreamEvent;
          } catch {
            continue;
          }
          if (ev.type === "citations") citations = ev.citations || [];
          else if (ev.type === "token") {
            answer += ev.text || "";
            started = true;
            update(id, { answer, started });
          } else if (ev.type === "error") {
            answer = "Error: " + ev.message;
            started = true;
            update(id, { answer, started });
          }
        }
      }
      update(id, { answer: started ? answer : "(no answer)", started: true, citations, done: true });
    } catch (e) {
      update(id, { answer: "Error: " + errMsg(e), started: true, done: true });
    }
  };

  return (
    <div>
      <div className="row">
        <input
          type="text"
          value={question}
          placeholder="Ask anything about the video..."
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && ask()}
        />
        <button className="primary" onClick={ask}>Ask</button>
      </div>
      <label className="archive">
        <input type="checkbox" checked={archive} onChange={(e) => setArchive(e.target.checked)} /> Search across all videos
        (archive-wide)
      </label>
      <div className="hint">Answers are grounded in retrieved segments and cite the timestamps they rely on.</div>
      <div className="chat">
        {chat.map((ex, i) => (
          <div key={ex.id} className={"qa" + (i === 0 ? " latest" : "")}>
            <div className="q">
              <span className="qbadge">Q</span>
              {ex.q}
            </div>
            <div className="a">
              {ex.started ? ex.answer : <><Spinner />Retrieving segments...</>}
            </div>
            <Citations ex={ex} current={current} onSeek={onSeek} />
          </div>
        ))}
      </div>
    </div>
  );
}
