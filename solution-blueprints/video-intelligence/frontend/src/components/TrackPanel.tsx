// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { fmtSpan, type TrackData } from "../api";
import { Spinner } from "./ui";

type Props = {
  data: TrackData | null;
  objects: string;
  setObjects: (s: string) => void;
  busy: boolean;
  onTrack: () => void;
  onSeekTracked: (start: number) => void;
};

export default function TrackPanel({ data, objects, setObjects, busy, onTrack, onSeekTracked }: Props) {
  const tracks = data?.tracks || [];
  return (
    <div>
      <div className="hint" style={{ marginBottom: 10 }}>
        Detects and tracks objects across the video, draws boxes + IDs on a "Tracking overlay" copy, and makes the
        tracked objects queryable in Ask. Detection is open-vocabulary, so you can name anything, not just a fixed class
        list.
      </div>
      <label className="fld">
        Objects to track (comma-separated; leave blank to reuse the objects found while indexing)
      </label>
      <div className="row">
        <input
          type="text"
          value={objects}
          placeholder="e.g. screwdriver, cracked mug, forklift"
          onChange={(e) => setObjects(e.target.value)}
        />
        <button className="primary" disabled={busy} onClick={onTrack}>
          {busy ? <><Spinner />Tracking</> : "Track"}
        </button>
      </div>
      {data && !tracks.length && (
        <div className="hint" style={{ marginTop: 12 }}>No tracked objects yet. Choose objects and click Track.</div>
      )}
      {tracks.length > 0 && (
        <div className="card">
          <h2 className="card-title">Tracked objects: {(data?.objects || []).join(", ") || "none"}</h2>
          {(data?.events || []).map((e, i) => (
            <div key={i} className="cite event" onClick={() => onSeekTracked(e.start || 0)}>
              {(e.labels || []).join(" + ")} made contact &middot; {fmtSpan(e.start, e.end)}
            </div>
          ))}
          <div className="citations">
            {tracks.map((t) => (
              <div key={`${t.label}-${t.id}`} className="cite" onClick={() => onSeekTracked(t.start || 0)}>
                <span>{t.label} #{t.id} &middot; {fmtSpan(t.start, t.end)}</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
