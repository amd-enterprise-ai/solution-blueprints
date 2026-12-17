// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

export type Counts = Record<string, number>;

export type StockRow = {
  on_shelf: number;
  rejected?: number; // on the shelf, but set aside as bruised by the crate check
  reserved: number;
  available: number;
  shipped_total: number;
  lost_total?: number;
};

export type BoxQA = {
  verdict: "pass" | "mismatch" | "error";
  observed?: Counts;
  expected?: Counts;
  image_id?: string;
};

export type Order = {
  request_id: string;
  status: string;
  items: Counts;
  will_ship: Counts;
  packed: Counts;
  shortage: Counts;
  error?: string;
  box_qa?: BoxQA;
};

export type Station = { name: string; items: string[]; state: string };

export type AgentStatus = { configured: boolean; ready: boolean; model?: string; error?: string; busy: boolean };

export type VisionResult = {
  type: "box_inspected" | "spill_check" | "crate_check";
  sim_time?: number;
  summary?: string;
  // box_inspected
  request_id?: string;
  verdict?: string;
  expected?: Counts;
  observed?: Counts;
  truth?: Counts;
  model_correct?: boolean;
  image_id?: string;
  notes?: string;
  error?: string;
  // crate_check (before picking): fruit marked bruised by the model, compared with the simulator
  item?: string;
  shown?: number;
  flagged?: number;
  truth_bruised?: number;
  found?: number;
  false_flags?: number;
  missed?: number;
  // spill_check
  stations?: {
    station: string;
    truth_count: number;
    spilled?: boolean | null;
    count?: number;
    where?: string;
    agrees?: boolean | null;
    image_id: string;
    error?: string;
  }[];
};

export type State = {
  title: string;
  sim_time: number;
  items: string[];
  box_capacity: number;
  stock: Record<string, StockRow>;
  stations: Station[];
  orders: Order[];
  queue: string[];
  cameras: string[];
  camera: string;
  panel: boolean;
  auto: { enabled: boolean; interval_s: number };
  agent: AgentStatus;
  perception: { enabled: boolean; box_qa: boolean };
  vision: VisionResult[];
};

export type SimEvent = Record<string, unknown> & { type: string; sim_time?: number };

export type AgentStep = {
  type: "agent_step";
  run_id: string;
  kind: "user" | "tool_call" | "tool_result" | "answer";
  text?: string;
  thought?: string;
  tool?: string;
  args?: Record<string, unknown>;
  ok?: boolean;
  result?: unknown;
};

export class ApiError extends Error {}

export async function api<T = Record<string, unknown>>(path: string, body?: unknown): Promise<T> {
  const init: RequestInit = body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  };
  const res = await fetch(path, init);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError((data as { error?: string }).error || `HTTP ${res.status}`);
  return data as T;
}

export const imageUrl = (id: string) => `/api/images/${encodeURIComponent(id)}`;

export const ITEM_COLORS: Record<string, string> = {
  apple: "#cd1e1e",
  orange: "#ff8c14",
  kiwi: "#96703c",
  pear: "#aac83c",
};

export const fmtCounts = (c?: Counts) =>
  c && Object.keys(c).length ? Object.entries(c).map(([k, n]) => `${n} ${k}`).join(", ") : "–";
