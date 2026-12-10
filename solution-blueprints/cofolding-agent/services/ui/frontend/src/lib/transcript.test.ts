// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { describe, expect, it } from "vitest";
import type { AgentTurn, ConversationEvent } from "../types/api";
import { applyEvents, EMPTY_TRANSCRIPT, stepError, stepState, recoveredSteps, toolSteps, turnTrace, unrecoveredFailures } from "./transcript";

type Unnumbered = ConversationEvent extends infer E ? (E extends ConversationEvent ? Omit<E, "seq" | "ts"> : never) : never;

let seq = 0;
const ts = (s: number) => new Date(Date.UTC(2026, 9, 26, 12, 0, s)).toISOString();

/** Number events in order, the way the gateway does. */
function events(...partial: Unnumbered[]): ConversationEvent[] {
  return partial.map((event) => {
    seq += 1;
    return { ...event, seq, ts: ts(seq) } as ConversationEvent;
  });
}

const turn = (...partial: Unnumbered[]) => {
  seq = 0;
  return events(
    { type: "user_message", content: "Score JQ1" },
    { type: "status", state: "busy" },
    ...partial,
  );
};

const result = (id: string, name: string, extra: object = {}) => ({
  type: "tool_result" as const,
  id,
  name,
  result: "{}",
  truncated: false,
  isError: false,
  panels: [],
  elapsedMs: 1200,
  ...extra,
});

describe("applyEvents", () => {
  it("builds a question and a finished answer", () => {
    const state = applyEvents(
      EMPTY_TRANSCRIPT,
      turn(
        { type: "thinking", content: "Need Boltz." },
        { type: "tool_call", id: "c1", name: "score_molecules", arguments: { smiles: ["C"] } },
        result("c1", "score_molecules"),
        { type: "assistant_message", content: "Done.", inputTokens: 10, outputTokens: 5 },
        { type: "status", state: "idle" },
      ),
    );

    expect(state.busy).toBe(false);
    expect(state.lastSeq).toBe(7);
    expect(state.turns.map((t) => t.role)).toEqual(["user", "agent"]);
    const agent = state.turns[1] as AgentTurn;
    expect(agent.done).toBe(true);
    expect(agent.endedAt).toBe(Date.parse(ts(7)));
    expect(agent.tokens).toEqual({ input: 10, output: 5 });
    expect(agent.blocks.map((b) => b.kind)).toEqual(["thinking", "tool", "text"]);
    expect(toolSteps(agent)[0].result?.elapsedMs).toBe(1200);
  });

  it("keeps a turn open until idle, also after an error", () => {
    const state = applyEvents(EMPTY_TRANSCRIPT, turn({ type: "error", message: "Boltz timed out" }));
    expect(state.busy).toBe(true);
    const agent = state.turns[1] as AgentTurn;
    expect(agent.done).toBe(false);
    expect(agent.blocks[0]).toMatchObject({ kind: "error", message: "Boltz timed out" });
  });

  it("ignores events it has already applied, so a replay is harmless", () => {
    const all = turn(
      { type: "tool_call", id: "c1", name: "list_jobs", arguments: {} },
      result("c1", "list_jobs"),
      { type: "status", state: "idle" },
    );
    const once = applyEvents(EMPTY_TRANSCRIPT, all);
    const twice = applyEvents(once, all);
    expect(twice).toBe(once);

    const resumed = applyEvents(applyEvents(EMPTY_TRANSCRIPT, all.slice(0, 3)), all);
    expect(resumed).toEqual(once);
  });

  it("matches a result to its call by name when the id is missing", () => {
    const state = applyEvents(
      EMPTY_TRANSCRIPT,
      turn(
        { type: "tool_call", id: "c1", name: "get_ttp", arguments: {} },
        { type: "tool_call", id: "c2", name: "list_jobs", arguments: {} },
        result("c2", "list_jobs"),
        { ...result("x", "get_ttp"), id: null },
      ),
    );
    const steps = toolSteps(state.turns[1] as AgentTurn);
    expect(steps.map((step) => Boolean(step.result))).toEqual([true, true]);
  });

  it("records a cancelled turn", () => {
    const state = applyEvents(EMPTY_TRANSCRIPT, turn({ type: "cancelled" }, { type: "status", state: "idle" }));
    const agent = state.turns[1] as AgentTurn;
    expect(agent.done).toBe(true);
    expect(agent.blocks).toEqual([{ kind: "cancelled", id: "c-3" }]);
  });

  it("starts a new agent turn for every question", () => {
    const first = turn({ type: "status", state: "idle" });
    const second = events(
      { type: "user_message", content: "Again" },
      { type: "status", state: "busy" },
      { type: "assistant_message", content: "Ok", inputTokens: 1, outputTokens: 1 },
      { type: "status", state: "idle" },
    );
    const state = applyEvents(EMPTY_TRANSCRIPT, [...first, ...second]);
    expect(state.turns.map((t) => t.role)).toEqual(["user", "agent", "user", "agent"]);
    expect(state.turns.every((t) => t.role === "user" || t.done)).toBe(true);
  });

  it("traces reasoning, tool calls and errors in the order they happened", () => {
    const state = applyEvents(
      EMPTY_TRANSCRIPT,
      turn(
        { type: "thinking", content: "Plan" },
        { type: "tool_call", id: "c1", name: "list_jobs", arguments: {} },
        { type: "thinking", content: "Next" },
        { type: "error", message: "Boltz timed out" },
        result("c1", "list_jobs"),
        { type: "assistant_message", content: "Done.", inputTokens: 1, outputTokens: 1 },
      ),
    );
    const trace = turnTrace(state.turns[1] as AgentTurn);
    expect(trace.map((entry) => entry.kind)).toEqual(["thinking", "tool", "thinking", "error"]);
    expect(trace[1]).toMatchObject({ kind: "tool", result: { name: "list_jobs" } });
  });

  it("keeps the campaign log out of the chat, inside a turn and between turns", () => {
    const log = (next: string) => ({ goal: "Beat JQ1", findings: [{ ts: ts(1), text: "Methyl helps" }], next, updated: ts(1) });
    const plain = turn(
      { type: "tool_call", id: "c1", name: "score_molecules", arguments: {} },
      result("c1", "score_molecules"),
      { type: "assistant_message", content: "Done.", inputTokens: 1, outputTokens: 1 },
      { type: "status", state: "idle" },
    );
    seq = 0;
    const logged = events(
      { type: "user_message", content: "Score JQ1" },
      { type: "status", state: "busy" },
      { type: "tool_call", id: "c1", name: "score_molecules", arguments: {} },
      { type: "campaign", campaign: log("Dock it") },
      result("c1", "score_molecules"),
      { type: "assistant_message", content: "Done.", inputTokens: 1, outputTokens: 1 },
      { type: "status", state: "idle" },
      { type: "campaign", campaign: log("Cofold it") },
    );

    const without = applyEvents(EMPTY_TRANSCRIPT, plain);
    const withLog = applyEvents(EMPTY_TRANSCRIPT, logged);
    const ids = (state: typeof without) => state.turns.map((t) => (t.role === "agent" ? t.blocks.map((b) => b.kind) : t.role));
    expect(ids(withLog)).toEqual(ids(without));
    expect(withLog.turns).toHaveLength(2);
    expect((withLog.turns[1] as AgentTurn).done).toBe(true);
    expect(toolSteps(withLog.turns[1] as AgentTurn)[0].result).toBeDefined();
    expect(withLog.busy).toBe(false);
    expect(withLog.lastSeq).toBe(8);
    expect(withLog.campaign?.next).toBe("Cofold it");
    expect(without.campaign).toBeNull();
  });

  it("does not open a turn for a campaign event on its own", () => {
    seq = 0;
    const state = applyEvents(EMPTY_TRANSCRIPT, events({ type: "campaign", campaign: { goal: "x", findings: [], next: null, updated: null } }));
    expect(state.turns).toEqual([]);
    expect(state.campaign?.goal).toBe("x");
  });

  it("ignores an event type it does not know", () => {
    seq = 0;
    const state = applyEvents(EMPTY_TRANSCRIPT, events({ type: "something_new" } as unknown as Unnumbered));
    expect(state.turns).toEqual([]);
    expect(state.lastSeq).toBe(1);
  });

  it("shows a monitor alert outside a turn as its own finished block", () => {
    seq = 0;
    const state = applyEvents(EMPTY_TRANSCRIPT, events({ type: "monitor_alert", alert: { job: "ab12" } }));
    const agent = state.turns[0] as AgentTurn;
    expect(agent.done).toBe(true);
    expect(agent.blocks[0].kind).toBe("alert");
  });
});

describe("step failures", () => {
  const step = (extra?: object) => {
    const state = applyEvents(
      EMPTY_TRANSCRIPT,
      turn(
        { type: "tool_call", id: "c1", name: "run_optimization", arguments: {} },
        ...(extra ? [result("c1", "run_optimization", extra)] : []),
      ),
    );
    return toolSteps(state.turns[1] as AgentTurn)[0];
  };

  it("tells running, done and failed apart", () => {
    expect(stepState(step())).toBe("running");
    expect(stepError(step())).toBeNull();
    expect(stepState(step({ result: '{"job_id": "ab12"}' }))).toBe("ok");
    expect(stepState(step({ result: "Tool crashed\nTraceback ...", isError: true }))).toBe("failed");
  });

  it("gives the first line of a failed result", () => {
    expect(stepError(step({ result: "\nTool crashed\nTraceback ...", isError: true }))).toBe("Tool crashed");
    expect(stepError(step({ result: "", isError: true }))).toBe("Failed");
  });

  it("counts an error payload as a failure even when the call itself succeeded", () => {
    const failed = step({ result: JSON.stringify({ error: "TTP 'x' not found", job_id: null }) });
    expect(stepState(failed)).toBe("failed");
    expect(stepError(failed)).toBe("TTP 'x' not found");
    expect(stepError(step({ result: JSON.stringify({ error: { message: "bad config" } }) }))).toBe("bad config");
    expect(stepError(step({ result: JSON.stringify({ ok: false, detail: "queue full" }) }))).toBe("queue full");
    expect(stepState(step({ result: JSON.stringify({ error: null, ok: true }) }))).toBe("ok");
  });

  it("reads the error from output cut for display", () => {
    const cut = `{"error": "config \\"x\\" invalid", "log": "${"a".repeat(50)}`;
    expect(stepError(step({ result: cut, truncated: true }))).toBe('config "x" invalid');
  });

  it("keeps the message short", () => {
    const message = stepError(step({ result: "x".repeat(500), isError: true }));
    expect(message?.length).toBe(200);
    expect(message?.endsWith("…")).toBe(true);
  });
});

describe("unrecovered failures", () => {
  const FAIL = { result: JSON.stringify({ error: "validation failed" }) };
  const OK = { result: JSON.stringify({ ok: true }) };
  /** Steps from [tool, arguments, result] triples; a null result is a call still running. */
  const steps = (...calls: [string, Record<string, unknown>, object | null][]) => {
    const state = applyEvents(
      EMPTY_TRANSCRIPT,
      turn(
        ...calls.flatMap(([name, args, done], i): Unnumbered[] => [
          { type: "tool_call", id: `c${i}`, name, arguments: args },
          ...(done ? [result(`c${i}`, name, done)] : []),
        ]),
      ),
    );
    return toolSteps(state.turns[1] as AgentTurn);
  };

  it("does not count a failure that a later call of the same tool fixed", () => {
    const all = steps(["update_ttp", { ttp_id: "t1" }, FAIL], ["update_ttp", { ttp_id: "t1" }, FAIL], ["update_ttp", { ttp_id: "t1" }, OK], ["run_optimization", { ttp_id: "t1" }, OK]);
    expect(all.filter((s) => stepState(s) === "failed")).toHaveLength(2);
    expect(unrecoveredFailures(all)).toBe(0);
  });

  it("counts a failure with no later success of that tool on that TTP or job", () => {
    expect(unrecoveredFailures(steps(["update_ttp", { ttp_id: "t1" }, FAIL], ["get_ttp", { ttp_id: "t1" }, OK]))).toBe(1);
    expect(unrecoveredFailures(steps(["update_ttp", { ttp_id: "t1" }, FAIL], ["update_ttp", { ttp_id: "t2" }, OK]))).toBe(1);
    expect(unrecoveredFailures(steps(["update_ttp", { ttp_id: "t1" }, OK], ["update_ttp", { ttp_id: "t1" }, FAIL]))).toBe(1);
    expect(unrecoveredFailures(steps(["update_ttp", { ttp_id: "t1" }, FAIL], ["update_ttp", { ttp_id: "t1" }, null]))).toBe(1);
  });

  it("matches the job, not only the tool", () => {
    expect(unrecoveredFailures(steps(["get_optimization_status", { job_id: "j1" }, FAIL], ["get_optimization_status", { job_id: "j1" }, OK]))).toBe(0);
    expect(unrecoveredFailures(steps(["get_optimization_status", { job_id: "j1" }, FAIL], ["get_optimization_status", { job_id: "j2" }, OK]))).toBe(1);
  });

  it("treats a missing target the same on both sides", () => {
    expect(unrecoveredFailures(steps(["list_jobs", {}, FAIL], ["list_jobs", {}, OK]))).toBe(0);
    expect(unrecoveredFailures(steps(["update_ttp", { ttp_id: undefined }, FAIL], ["update_ttp", {}, OK]))).toBe(0);
    expect(unrecoveredFailures(steps(["run_optimization", {}, FAIL], ["run_optimization", { ttp_id: "t1" }, OK]))).toBe(1);
    expect(unrecoveredFailures(steps(["run_optimization", { ttp_id: "t1" }, FAIL], ["run_optimization", {}, OK]))).toBe(1);
  });

  it("reads an id that the model wrapped as {type, value}", () => {
    const wrapped = { type: "string", value: "t1" };
    expect(unrecoveredFailures(steps(["update_ttp", { ttp_id: wrapped }, FAIL], ["update_ttp", { ttp_id: "t1" }, OK]))).toBe(0);
    expect(unrecoveredFailures(steps(["update_ttp", { ttp_id: "t1" }, FAIL], ["update_ttp", { ttp_id: { ...wrapped } }, OK]))).toBe(0);
    expect(unrecoveredFailures(steps(["update_ttp", { ttp_id: { type: "string", value: "t2" } }, FAIL], ["update_ttp", { ttp_id: "t1" }, OK]))).toBe(1);
  });

  it("needs the same arguments for a tool with no TTP or job", () => {
    expect(unrecoveredFailures(steps(["fetch_compound", { name: "JQ1" }, FAIL], ["fetch_compound", { name: "aspirin" }, OK]))).toBe(1);
    expect(unrecoveredFailures(steps(["fetch_compound", { name: "JQ1" }, FAIL], ["fetch_compound", { name: "JQ1" }, OK]))).toBe(0);
    expect(unrecoveredFailures(steps(["prepare_structure", { pdb_id: "4ZC9", chain: "A" }, FAIL], ["prepare_structure", { chain: "A", pdb_id: "4ZC9" }, OK]))).toBe(0);
    expect(unrecoveredFailures(steps(["predict_admet", { smiles: ["CCO"] }, FAIL], ["predict_admet", { smiles: '["CCO"]' }, OK]))).toBe(0);
  });

  it("identifies a TTP that create_ttp or run_optimization gets in full by its id", () => {
    const ttp = (id: string, weight: number) => ({ id, scoring: { weight } });
    expect(unrecoveredFailures(steps(["create_ttp", { ttp: ttp("a", 1) }, FAIL], ["create_ttp", { ttp: ttp("a", 2) }, OK]))).toBe(0);
    expect(unrecoveredFailures(steps(["create_ttp", { ttp: ttp("a", 1) }, FAIL], ["create_ttp", { ttp: ttp("b", 1) }, OK]))).toBe(1);
    expect(unrecoveredFailures(steps(["run_optimization", { ttp_id: "a", max_steps: 50 }, FAIL], ["run_optimization", { ttp_id: "a", max_steps: 20 }, OK]))).toBe(0);
    expect(unrecoveredFailures(steps(["run_optimization", { ttp: ttp("a", 1) }, FAIL], ["run_optimization", { ttp_id: "a" }, OK]))).toBe(0);
  });

  it("counts a call that the model marked as a retry as recovering the failure before it", () => {
    expect(unrecoveredFailures(steps(["fetch_compound", { name: "asprinn" }, FAIL], ["fetch_compound", { name: "aspirin", retry: true }, OK]))).toBe(0);
    expect(unrecoveredFailures(steps(["fetch_compound", { name: "asprinn" }, FAIL], ["fetch_compound", { name: "aspirin" }, OK]))).toBe(1);
    expect(unrecoveredFailures(steps(["fetch_compound", { name: "asprinn" }, FAIL], ["fetch_compound", { name: "aspirin", retry: false }, OK]))).toBe(1);
  });

  it("reads the retry mark as the model writes it", () => {
    expect(unrecoveredFailures(steps(["fetch_compound", { name: "x" }, FAIL], ["fetch_compound", { name: "y", retry: "true" }, OK]))).toBe(0);
    expect(unrecoveredFailures(steps(["fetch_compound", { name: "x" }, FAIL], ["fetch_compound", { name: "y", retry: { type: "boolean", value: true } }, OK]))).toBe(0);
  });

  it("follows a chain of marked retries to its success, and stops at an unmarked call", () => {
    const chain = steps(["fetch_compound", { name: "a" }, FAIL], ["fetch_target_info", { query: "BRD4" }, OK], ["fetch_compound", { name: "b", retry: true }, FAIL], ["fetch_compound", { name: "c", retry: true }, OK]);
    expect(unrecoveredFailures(chain)).toBe(0);
    expect(unrecoveredFailures(steps(["fetch_compound", { name: "a" }, FAIL], ["fetch_compound", { name: "b" }, OK], ["fetch_compound", { name: "c", retry: true }, OK]))).toBe(1);
    expect(unrecoveredFailures(steps(["fetch_compound", { name: "a" }, FAIL], ["fetch_compound", { name: "b", retry: true }, null]))).toBe(1);
  });

  it("lets a marked retry that adds the missing TTP id recover the failure", () => {
    expect(unrecoveredFailures(steps(["run_optimization", {}, FAIL], ["run_optimization", { ttp_id: "t1", retry: true }, OK]))).toBe(0);
    expect(unrecoveredFailures(steps(["run_optimization", {}, FAIL], ["run_optimization", { ttp_id: "t1" }, OK]))).toBe(1);
  });

  it("trusts the retry mark on a success that acts on another target, and says so", () => {
    const all = steps(["update_ttp", { ttp_id: "t1" }, FAIL], ["update_ttp", { ttp_id: "t2", retry: true }, OK]);
    expect(unrecoveredFailures(all)).toBe(0);
    expect(recoveredSteps(all).get(all[0].id)).toBe("marked-retry");
  });

  it("does nothing with a retry mark on the first call", () => {
    expect(unrecoveredFailures(steps(["fetch_compound", { name: "a", retry: true }, FAIL], ["fetch_compound", { name: "b" }, OK]))).toBe(1);
    expect(recoveredSteps(steps(["fetch_compound", { name: "a", retry: true }, OK])).size).toBe(0);
  });

  it("handles a stored step with no arguments", () => {
    const all = steps(["list_jobs", null as unknown as Record<string, unknown>, FAIL], ["list_jobs", {}, OK]);
    expect(() => recoveredSteps(all)).not.toThrow();
    expect(unrecoveredFailures(all)).toBe(0);
  });

  it("does not let the retry mark of another tool recover a failure", () => {
    expect(unrecoveredFailures(steps(["fetch_compound", { name: "a" }, FAIL], ["fetch_target_info", { query: "a", retry: true }, OK]))).toBe(1);
  });

  it("leaves the retry mark out when it compares the arguments", () => {
    expect(unrecoveredFailures(steps(["fetch_compound", { name: "JQ1", retry: true }, FAIL], ["fetch_compound", { name: "JQ1" }, OK]))).toBe(0);
  });

  it("names the recovered steps", () => {
    const all = steps(["update_ttp", { ttp_id: "t1" }, FAIL], ["get_ttp", {}, FAIL], ["update_ttp", { ttp_id: "t1" }, OK]);
    expect([...recoveredSteps(all)]).toEqual([[all[0].id, "same-target"]]);
  });
});
