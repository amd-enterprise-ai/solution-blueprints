// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useEffect, useState } from "react";
import { api, errMsg, postJson, type DomainPrompt, type ProcessingParams } from "../api";
import { Modal } from "./ui";

// "General" takes the backend default once it is known, so choosing it matches having set
// no prompt at all. Wording changes how much detail the model volunteers, so a second
// general prompt would read the same and caption differently.
const PRESETS: Record<string, string> = {
  General: "",
  "Traffic & intersection safety":
    "You are a traffic-safety video analyst. Focus on vehicles, pedestrians, signals, and road markings. Identify right-of-way, violations, collisions, near-misses, and unsafe maneuvers, always noting timestamps and the vehicles or people involved.",
  "Retail & loss prevention":
    "You are a retail loss-prevention analyst. Focus on customers, staff, merchandise, shelves, and checkout areas. Note item handling, concealment, unattended items, queues, and any suspicious or unusual behavior, with timestamps.",
  "Warehouse & worker safety":
    "You are an industrial safety analyst. Focus on workers, forklifts, machinery, PPE, and restricted zones. Identify unsafe proximity, missing PPE, spills, blocked exits, and incidents, with timestamps.",
};

function matchPreset(text: string): string {
  for (const [name, val] of Object.entries(PRESETS)) if (val && val.trim() === text.trim()) return name;
  return "Custom";
}

type Toast = (msg: string) => void;

export function SettingsModal({ open, onClose, toast }: { open: boolean; onClose: () => void; toast: Toast }) {
  const [preset, setPreset] = useState("Custom");
  const [text, setText] = useState("");
  const [dflt, setDflt] = useState("");
  const [chunk, setChunk] = useState("");
  const [frames, setFrames] = useState("");

  useEffect(() => {
    if (!open) return;
    api<DomainPrompt>("/api/domain-prompt")
      .then((d) => {
        PRESETS.General = d.default || "";
        setDflt(d.default || "");
        setText(d.prompt || "");
        setPreset(matchPreset(d.prompt || ""));
      })
      .catch(() => setText(""));
    api<ProcessingParams>("/api/settings/processing")
      .then((p) => {
        setChunk(String(p.chunk_seconds));
        setFrames(String(p.frames_per_chunk));
      })
      .catch(() => {});
  }, [open]);

  const save = async () => {
    try {
      await postJson("/api/domain-prompt", { prompt: text.trim() });
      await postJson("/api/settings/processing", {
        chunk_seconds: parseFloat(chunk) || 20,
        frames_per_chunk: parseInt(frames) || 6,
      });
      toast("Settings saved");
      onClose();
    } catch (e) {
      toast("Save failed: " + errMsg(e));
    }
  };

  return (
    <Modal open={open} onClose={onClose}>
      <h2>Settings</h2>
      <p className="hint">Applies to every video's captions, summaries, and Q&amp;A. A video's own prompt is added to it.</p>
      <label className="fld">Preset</label>
      <select
        value={preset}
        onChange={(e) => {
          setPreset(e.target.value);
          if (e.target.value !== "Custom") setText(PRESETS[e.target.value]);
        }}
      >
        {[...Object.keys(PRESETS), "Custom"].map((n) => (
          <option key={n} value={n}>{n}</option>
        ))}
      </select>
      <label className="fld">Prompt</label>
      <textarea rows={7} value={text} onChange={(e) => setText(e.target.value)} />
      <label className="fld">Processing (what a newly uploaded video starts from; videos already added keep their own)</label>
      <SegmentFields chunk={chunk} frames={frames} setChunk={setChunk} setFrames={setFrames} />
      <div className="row modal-actions">
        <button
          className="ghost push-left"
          onClick={() => {
            setText(dflt);
            setPreset(matchPreset(dflt));
          }}
        >
          Reset to default
        </button>
        <button className="ghost" onClick={onClose}>Cancel</button>
        <button className="primary" onClick={save}>Save</button>
      </div>
    </Modal>
  );
}

type SegProps = { chunk: string; frames: string; setChunk: (s: string) => void; setFrames: (s: string) => void };

function SegmentFields({ chunk, frames, setChunk, setFrames }: SegProps) {
  return (
    <div className="row seg-fields">
      <div>
        <span className="hint">Segment length (seconds)</span>
        <input type="number" min={2} max={120} step={1} value={chunk} onChange={(e) => setChunk(e.target.value)} />
      </div>
      <div>
        <span className="hint">Frames per segment</span>
        <input type="number" min={1} max={16} step={1} value={frames} onChange={(e) => setFrames(e.target.value)} />
      </div>
    </div>
  );
}

type SegmentsProps = {
  open: boolean;
  params: ProcessingParams | null;
  onClose: () => void;
  onApply: (p: ProcessingParams) => void;
  toast: Toast;
};

export function SegmentsModal({ open, params, onClose, onApply, toast }: SegmentsProps) {
  const [chunk, setChunk] = useState("");
  const [frames, setFrames] = useState("");

  useEffect(() => {
    if (open && params) {
      setChunk(String(Math.round(params.chunk_seconds)));
      setFrames(String(params.frames_per_chunk));
    }
  }, [open, params]);

  // Copies today's global numbers into the fields; the video keeps its own copy from there.
  const useGlobal = async () => {
    try {
      const g = await api<ProcessingParams>("/api/settings/processing");
      setChunk(String(g.chunk_seconds));
      setFrames(String(g.frames_per_chunk));
    } catch (e) {
      toast("Could not read the global default: " + errMsg(e));
    }
  };

  const apply = () => {
    const c = parseFloat(chunk);
    const f = parseInt(frames);
    if (!isFinite(c) || !isFinite(f)) {
      toast("Enter a number for both fields");
      return;
    }
    onApply({ chunk_seconds: c, frames_per_chunk: f });
  };

  return (
    <Modal open={open} onClose={onClose}>
      <h2>Segment settings for this video</h2>
      <p className="hint">
        These settings belong to this video alone. Segment length is how much video each caption covers, and what answers
        cite. Frames per segment is how many frames the vision model describes in each segment: more catch brief moments
        but take longer. Applying re-captions the whole video.
      </p>
      <SegmentFields chunk={chunk} frames={frames} setChunk={setChunk} setFrames={setFrames} />
      <div className="row modal-actions">
        <button className="ghost push-left" onClick={useGlobal}>Use global default</button>
        <button className="ghost" onClick={onClose}>Cancel</button>
        <button className="primary" onClick={apply}>Apply</button>
      </div>
    </Modal>
  );
}
