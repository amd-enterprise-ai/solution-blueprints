// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import type { AgentTurn, Campaign, ConversationEvent, ToolResultEvent, Turn, TurnBlock } from "../types/api";

/**
 * The conversation as the UI renders it, built from the gateway's events.
 *
 * The same function handles a live event and a replayed one, which is what
 * makes a reloaded page look exactly like the page that was closed.
 */
export interface Transcript {
  turns: Turn[];
  busy: boolean;
  /** Highest event number applied; sent back on reconnect. */
  lastSeq: number;
  /** The agent's campaign log as of the last campaign event; not part of any turn. */
  campaign: Campaign | null;
}

export const EMPTY_TRANSCRIPT: Transcript = { turns: [], busy: false, lastSeq: 0, campaign: null };

const time = (ts: string | undefined): number => (ts ? Date.parse(ts) : Date.now());

/** Apply one event. Events already applied (by number) are ignored. */
export function applyEvent(state: Transcript, event: ConversationEvent): Transcript {
  if (event.seq <= state.lastSeq) return state;
  const next = { ...state, lastSeq: event.seq };
  const at = time(event.ts);

  switch (event.type) {
    case "user_message":
      return {
        ...next,
        turns: [...closeOpenTurn(next.turns, at), { role: "user", id: `u-${event.seq}`, content: event.content, at }],
      };

    case "status":
      if (event.state === "busy") {
        return { ...next, busy: true, turns: [...next.turns, newAgentTurn(event.seq, at, event.auto === true)] };
      }
      return { ...next, busy: false, turns: closeOpenTurn(next.turns, at) };

    case "thinking":
      return withBlock(next, at, event.seq, { kind: "thinking", id: `t-${event.seq}`, content: event.content });

    case "tool_call":
      return withBlock(next, at, event.seq, {
        kind: "tool",
        id: event.id,
        name: event.name,
        arguments: event.arguments,
        at,
      });

    case "tool_result":
      return updateOpenTurn(next, at, event.seq, (turn) => {
        const index = findOpenToolCall(turn.blocks, event.id, event.name);
        if (index < 0) return turn;
        const blocks = [...turn.blocks];
        blocks[index] = { ...(blocks[index] as Extract<TurnBlock, { kind: "tool" }>), result: event };
        return { ...turn, blocks };
      });

    case "assistant_message":
      return updateOpenTurn(next, at, event.seq, (turn) => ({
        ...turn,
        blocks: [...turn.blocks, { kind: "text", id: `a-${event.seq}`, content: event.content }],
        tokens: { input: event.inputTokens, output: event.outputTokens },
      }));

    case "monitor_response":
      return withBlock(next, at, event.seq, { kind: "text", id: `m-${event.seq}`, content: event.content });

    case "monitor_alert":
      return withBlock(next, at, event.seq, { kind: "alert", id: `ma-${event.seq}`, alert: event.alert });

    case "cancelled":
      return withBlock(next, at, event.seq, { kind: "cancelled", id: `c-${event.seq}` });

    case "error":
      // Not the end of the turn: errors also arrive while the agent keeps
      // working. Only "status: idle" ends a turn.
      return withBlock(next, at, event.seq, { kind: "error", id: `e-${event.seq}`, message: event.message });

    case "campaign":
      return { ...next, campaign: event.campaign };

    default:
      // A kind of event this page does not know yet, from a newer gateway.
      return next;
  }
}

export function applyEvents(state: Transcript, events: ConversationEvent[]): Transcript {
  return events.reduce(applyEvent, state);
}

function newAgentTurn(seq: number, at: number, auto = false): AgentTurn {
  return { role: "agent", id: `turn-${seq}`, at, blocks: [], done: false, ...(auto ? { auto: true } : {}) };
}

function closeOpenTurn(turns: Turn[], at: number): Turn[] {
  const last = turns[turns.length - 1];
  if (last && last.role === "agent" && !last.done) {
    return [...turns.slice(0, -1), { ...last, done: true, endedAt: at }];
  }
  return turns;
}

/** Change the open agent turn, opening one when none is (an event outside a turn). */
function updateOpenTurn(state: Transcript, at: number, seq: number, change: (turn: AgentTurn) => AgentTurn): Transcript {
  const last = state.turns[state.turns.length - 1];
  if (last && last.role === "agent" && !last.done) {
    return { ...state, turns: [...state.turns.slice(0, -1), change(last)] };
  }
  const opened = change(newAgentTurn(seq, at));
  // Outside a turn there is no "idle" to come, so the block stands alone.
  return { ...state, turns: [...state.turns, { ...opened, done: !state.busy, endedAt: state.busy ? undefined : at }] };
}

function withBlock(state: Transcript, at: number, seq: number, block: TurnBlock): Transcript {
  return updateOpenTurn(state, at, seq, (turn) => ({ ...turn, blocks: [...turn.blocks, block] }));
}

/**
 * Find the tool block a result belongs to: by id, or failing that the last
 * unanswered call of the same name.
 */
function findOpenToolCall(blocks: TurnBlock[], id: string | null, name: string): number {
  if (id) {
    const byId = blocks.findIndex((block) => block.kind === "tool" && block.id === id);
    if (byId >= 0) return byId;
  }
  for (let index = blocks.length - 1; index >= 0; index -= 1) {
    const block = blocks[index];
    if (block.kind === "tool" && block.name === name && !block.result) return index;
  }
  return -1;
}

type ToolStep = Extract<TurnBlock, { kind: "tool" }>;

/** The tool steps of a turn, in order. */
export function toolSteps(turn: AgentTurn): ToolStep[] {
  return turn.blocks.filter((block): block is ToolStep => block.kind === "tool");
}

/** What the agent did, in order: its reasoning, its tool calls and the errors it hit. */
export type TraceEntry = Extract<TurnBlock, { kind: "thinking" | "tool" | "error" }>;

export function turnTrace(turn: AgentTurn): TraceEntry[] {
  return turn.blocks.filter((block): block is TraceEntry => block.kind === "thinking" || block.kind === "tool" || block.kind === "error");
}

export type StepState = "running" | "ok" | "failed";

export function stepState(step: ToolStep): StepState {
  if (!step.result) return "running";
  return stepError(step) === null ? "ok" : "failed";
}

const SCHEMA_TYPES = new Set(["string", "number", "integer", "boolean", "object", "array", "null"]);

/**
 * An argument as the MCP server reads it: a string that holds a JSON object
 * or array is decoded, and a `{"type": ..., "value": ...}` envelope gives its
 * value. The server also merges keys written beside an envelope's value; that
 * case is not handled here.
 */
function argumentValue(value: unknown): unknown {
  let decoded = value;
  if (typeof decoded === "string" && /^\s*[[{]/.test(decoded)) {
    try {
      decoded = JSON.parse(decoded);
    } catch {
      return value;
    }
  }
  if (decoded && typeof decoded === "object" && "type" in decoded && "value" in decoded && SCHEMA_TYPES.has(String(decoded.type))) return decoded.value;
  return decoded;
}

type Arguments = Record<string, unknown>;
const ttpOf = (args: Arguments) => args.ttp_id ?? (args.ttp as { id?: unknown } | undefined)?.id;
const jobOf = (args: Arguments) => args.job_id;

/** What a call acts on, for tools whose retry may change its other arguments. */
const CALL_TARGET: Record<string, (args: Arguments) => unknown> = {
  create_ttp: ttpOf,
  update_ttp: ttpOf,
  get_ttp: ttpOf,
  delete_ttp: ttpOf,
  run_optimization: ttpOf,
  get_optimization_status: jobOf,
  stop_optimization: jobOf,
  get_top_candidates: jobOf,
};

/** JSON with sorted object keys, so equal values give equal text. */
const canonical = (value: unknown) =>
  JSON.stringify(value ?? null, (_, v: unknown) => (v && typeof v === "object" && !Array.isArray(v) ? Object.fromEntries(Object.entries(v).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))) : v));

/** The flag the agent adds to every tool, which the model sets on a call that retries a failed one. */
const RETRY_FLAG = "retry";

/** The arguments the tool itself receives: without the agent's retry flag. A step stored with no arguments gives {}. */
export function toolArguments(args: Arguments | null | undefined): Arguments {
  if (!args) return {};
  if (!(RETRY_FLAG in args)) return args;
  return Object.fromEntries(Object.entries(args).filter(([key]) => key !== RETRY_FLAG));
}

function marksRetry(step: ToolStep): boolean {
  const flag = argumentValue(step.arguments?.[RETRY_FLAG]);
  return flag === true || (typeof flag === "string" && flag.trim().toLowerCase() === "true");
}

/** The call's target from CALL_TARGET, or else all its arguments. */
function callTarget(step: ToolStep): string {
  const args = Object.fromEntries(Object.entries(toolArguments(step.arguments)).map(([key, value]) => [key, argumentValue(value)]));
  return canonical(CALL_TARGET[step.name]?.(args) ?? args);
}

/** Why a failed step counts as recovered: a later call on the same target succeeded, or the model marked the next calls as retries. */
export type Recovery = "same-target" | "marked-retry";

/**
 * The failed steps that the agent recovered from, in the same turn, and why:
 * - "same-target": a later call of the same tool with the same target succeeded;
 * - "marked-retry": the later calls of the same tool that the model marked as retries
 *   reached a success. A later call of that tool without the mark ends the chain.
 *   The UI trusts the mark; it does not compare the arguments.
 */
export function recoveredSteps(steps: readonly ToolStep[]): Map<string, Recovery> {
  const recovered = new Map<string, Recovery>();
  steps.forEach((step, i) => {
    if (stepState(step) !== "failed") return;
    const later = steps.slice(i + 1).filter((other) => other.name === step.name);
    const target = callTarget(step);
    if (later.some((other) => stepState(other) === "ok" && callTarget(other) === target)) {
      recovered.set(step.id, "same-target");
      return;
    }
    for (const other of later) {
      if (!marksRetry(other)) break;
      if (stepState(other) === "ok") {
        recovered.set(step.id, "marked-retry");
        break;
      }
    }
  });
  return recovered;
}

/** Failed steps that the agent did not recover from. */
export function unrecoveredFailures(steps: readonly ToolStep[], recovered: ReadonlyMap<string, Recovery> = recoveredSteps(steps)): number {
  return steps.filter((step) => stepState(step) === "failed" && !recovered.has(step.id)).length;
}

const ERROR_CHARS = 200;
const errors = new WeakMap<ToolResultEvent, string | null>();

/**
 * Why a tool call failed, in one short line, or null when it did not.
 * Tools also fail by answering normally with an `{"error": ...}` payload
 * (run_optimization does), so those count too. Results never change once
 * received, so the answer is kept per result.
 */
export function stepError(step: ToolStep): string | null {
  const result = step.result;
  if (!result) return null;
  if (!errors.has(result)) errors.set(result, resultError(result));
  return errors.get(result) ?? null;
}

function resultError(result: ToolResultEvent): string | null {
  const text = result.result ?? "";
  const reported = payloadMessage(text);
  if (reported === null && !result.isError) return null;
  return short(reported ?? text) || "Failed";
}

/** The error a JSON payload reports, also from output cut for display. */
function payloadMessage(text: string): string | null {
  const start = text.trimStart();
  if (!start.startsWith("{")) return null;
  try {
    const parsed: unknown = JSON.parse(start);
    if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) return null;
    const payload = parsed as Record<string, unknown>;
    const error = payload.error;
    if (typeof error === "string" && error.trim()) return error;
    if (typeof error === "object" && error !== null && typeof (error as { message?: unknown }).message === "string") {
      return (error as { message: string }).message;
    }
    if (payload.ok === false || payload.success === false) {
      const message = payload.message ?? payload.detail;
      return typeof message === "string" && message.trim() ? message : "Failed";
    }
    return null;
  } catch {
    const match = /"error"\s*:\s*"((?:[^"\\]|\\.)*)/.exec(start);
    return match ? match[1].replace(/\\n/g, "\n").replace(/\\(.)/g, "$1") : null;
  }
}

function short(text: string): string {
  const line = text.split("\n").find((part) => part.trim()) ?? "";
  const trimmed = line.trim();
  return trimmed.length > ERROR_CHARS ? `${trimmed.slice(0, ERROR_CHARS - 1)}…` : trimmed;
}
