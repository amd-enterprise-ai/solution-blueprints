// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

/** A [label, value] row as the analysis pipeline emits it. */
export type TableRow = string[];

export interface Region {
  x: number;
  y: number;
  w: number;
  h: number;
  /** Brighter or darker than the surrounding tissue. Absent on pre-0.4 results. */
  kind?: "hyperintense" | "hypointense";
}

export interface Findings {
  boxes: Region[];
  /** Pixel dimensions the boxes are relative to. */
  width: number;
  height: number;
}

export interface AnalysisResult {
  /** The 2x2 panel (original, enhanced, segmentation, anomaly overlay) as a PNG data URI. */
  visualization: string | null;
  /** The scan as sent to the model; echoed back on chat so follow-ups can reference it. */
  scan: string | null;
  /** Detected regions, in `scan` pixel coordinates. */
  findings: Findings | null;
  /** The LLM-generated draft report, in Markdown. */
  report: string;
  summary: TableRow[];
  tissue: TableRow[];
  anomaly: TableRow[];
}

export type JobState = "running" | "done" | "error" | "cancelled";

export interface JobStatus {
  state: JobState;
  /** Human-readable current step, e.g. "Segmenting tissue...". */
  step: string;
  result: AnalysisResult | null;
  error: string | null;
}

export interface HealthStatus {
  status: "ok" | "unavailable";
  /** The model id the AIM reported, or an error string when unavailable. */
  model: string;
}

export interface ChatMessage {
  role: "user" | "assistant";
  content: string;
}
