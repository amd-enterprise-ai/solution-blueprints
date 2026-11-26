// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

export type Video = {
  id: string;
  name: string;
  filename: string;
  duration: number;
  size: number;
  created_at: number;
  chunk_seconds: number | null;
  frames_per_chunk: number | null;
  video_prompt?: string;
};

export type Health = {
  title?: string;
  vlm_model?: string;
  llm_model?: string;
  track_model?: string | null;
  samples_loading?: boolean;
};
export type Citation = { video_id: string; video?: string; segment_id: number; start: number; end: number };
export type Progress = { status?: string; current?: number; total?: number };
export type VideoProgress = { index?: Progress; analyze?: Progress };
export type Analysis = { markdown?: string; chunks?: { start: number; end: number; caption: string }[] };
export type Track = { id: number; label: string; start: number; end: number };
export type ContactEvent = { labels?: string[]; start: number; end: number };
export type TrackData = {
  tracks?: Track[];
  events?: ContactEvent[];
  objects?: string[];
  classes?: string[];
  vocabulary?: string[];
  has_annotated?: boolean;
};
export type ProcessingParams = { chunk_seconds: number; frames_per_chunk: number };
export type DomainPrompt = { prompt?: string; default?: string };

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(path, init);
  if (!r.ok) {
    const body = (await r.json().catch(() => ({}))) as { detail?: unknown };
    throw new Error(String(body.detail ?? r.status));
  }
  return r.json() as Promise<T>;
}

export function postJson<T>(path: string, body: unknown): Promise<T> {
  return api<T>(path, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
}

export const sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

// Clock time, so citations match the position shown by the player.
export function fmtTs(sec: number): string {
  const total = Math.max(0, Math.round(Number(sec) || 0));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const mm = String(m).padStart(2, "0");
  const ss = String(s).padStart(2, "0");
  return h ? `${h}:${mm}:${ss}` : `${m}:${ss}`;
}

export const fmtSpan = (a: number, b: number) => `${fmtTs(a)}-${fmtTs(b)}`;
export const lastPart = (s?: string | null) => (s ? s.split("/").pop() || s : "-");
export const errMsg = (e: unknown) => (e instanceof Error ? e.message : String(e));
