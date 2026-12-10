// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import type { AgentTurn, ToolResultEvent } from "../../types/api";
import type { TraceEntry } from "../../lib/transcript";
import { AgentTurnView, AnswerBlock, TraceList } from "./AgentTurnView";

const result = (name: string, extra: Partial<ToolResultEvent> = {}): ToolResultEvent => ({
  type: "tool_result",
  seq: 1,
  ts: "",
  id: name,
  name,
  result: "{}",
  truncated: false,
  isError: false,
  panels: [],
  elapsedMs: 1000,
  ...extra,
});

const tool = (name: string, done?: Partial<ToolResultEvent>): TraceEntry => ({
  kind: "tool",
  id: name,
  name,
  arguments: {},
  at: 0,
  result: done ? result(name, done) : undefined,
});

describe("TraceList", () => {
  it("shows reasoning and steps in order, with each step's state", () => {
    const html = renderToStaticMarkup(
      <TraceList
        follow
        entries={[
          { kind: "thinking", id: "t1", content: "Check the target first." },
          tool("fetch_target_info", {}),
          tool("run_optimization", { result: JSON.stringify({ error: "TTP 'x' not found" }) }),
          { kind: "thinking", id: "t2", content: "Retry with a valid TTP." },
          tool("get_ttp"),
          { kind: "error", id: "e1", message: "Boltz timed out\nTraceback ..." },
        ]}
      />,
    );

    const order = ["Check the target first.", "fetch_target_info", "run_optimization", "Retry with a valid TTP.", "get_ttp", "Boltz timed out"];
    const positions = order.map((text) => html.indexOf(text));
    expect(positions.every((position) => position >= 0)).toBe(true);
    expect(positions).toEqual([...positions].sort((a, b) => a - b));

    expect(html).toContain('aria-label="Done"');
    expect(html).toContain('aria-label="Failed"');
    expect(html).toContain('aria-label="Running"');
    expect(html).toContain("TTP &#x27;x&#x27; not found");
    expect(html).not.toContain("Traceback");
    // Consecutive steps share one box.
    expect(html.match(/<ol/g)).toHaveLength(2);
  });

  it("says so when there is nothing yet", () => {
    expect(renderToStaticMarkup(<TraceList follow entries={[]} />)).toContain("Nothing yet.");
  });
});

const JQ1 = "CC1=C(SC2=C1C(=N[C@H](C3=NN=C(N32)C)CC(=O)OC(C)(C)C)C4=CC=C(C=C4)Cl)C";

const answer = (content: string, linkResidues = false) =>
  renderToStaticMarkup(<AnswerBlock content={content} linkResidues={linkResidues} structures="" />);

describe("AnswerBlock", () => {
  it("shows a SMILES whose bracket atom looks like a Markdown link as written, and keeps real links", () => {
    const html = answer(`JQ1 is ${JQ1}. See [RCSB](https://www.rcsb.org/structure/4ZC9), [the run](/api/runs/1) and [top](#results).`);

    expect(html).toContain(JQ1);
    expect(html).not.toContain('href="C3');
    expect(html).toContain('<a href="https://www.rcsb.org/structure/4ZC9"');
    expect(html).toContain('<a href="/api/runs/1"');
    expect(html).toContain('<a href="#results"');
  });

  it("keeps the SMILES intact when residues are linked too", () => {
    expect(answer(`Ranked first: ${JQ1}`, true)).toContain(JQ1);
  });

  it("shows an image whose source is not a URL as written, and keeps real images", () => {
    const html = answer("Pose ![C@H](C3=NN) here and ![logo](https://example.org/a.png)");

    expect(html).toContain("Pose ![C@H](C3=NN) here");
    expect(html).toContain('<img src="https://example.org/a.png" alt="logo"/>');
  });

  it("shows a reference whose definition is not a URL as written, and keeps real references", () => {
    const html = answer("Atom [C@H][x] and [the docs][d]\n\n[x]: C3=NN\n[d]: https://example.org/docs");

    expect(html).toContain("Atom [C@H][x] and ");
    expect(html).toContain('<a href="https://example.org/docs"');
  });
});

describe("AgentTurnView step summary", () => {
  const call = (id: string, name: string, args: Record<string, unknown>, outcome: string): AgentTurn["blocks"][number] => ({
    kind: "tool",
    id,
    name,
    arguments: args,
    at: 0,
    result: result(name, { id, result: outcome }),
  });
  const summary = (blocks: AgentTurn["blocks"]) =>
    renderToStaticMarkup(
      <AgentTurnView
        turn={{ role: "agent", id: "a1", at: 0, endedAt: 1000, done: true, blocks: [...blocks, { kind: "text", id: "x", content: "Done." }] }}
        theme="light"
        openStructurePath={null}
        onOpenMolecule={() => {}}
        onShowProperties={() => {}}
        linkResidues={false}
      />,
    );
  const FAIL = JSON.stringify({ error: "validation failed" });
  const OK = JSON.stringify({ ok: true });

  it("does not report failed steps that a retry recovered", () => {
    const html = summary([call("c1", "update_ttp", { ttp_id: "t1" }, FAIL), call("c2", "update_ttp", { ttp_id: "t1" }, FAIL), call("c3", "update_ttp", { ttp_id: "t1" }, OK)]);
    expect(html).toContain("3 steps");
    expect(html).not.toMatch(/· \d+ failed/);
  });

  it("reports a failed step that nothing recovered", () => {
    expect(summary([call("c1", "update_ttp", { ttp_id: "t1" }, FAIL), call("c2", "get_ttp", { ttp_id: "t1" }, OK)])).toMatch(/· 1 failed/);
  });

  it("does not report a failure that the model retried with a corrected argument", () => {
    const html = summary([call("c1", "fetch_compound", { name: "asprinn" }, FAIL), call("c2", "fetch_compound", { name: "aspirin", retry: true }, OK)]);
    expect(html).toContain("2 steps");
    expect(html).not.toMatch(/· \d+ failed/);
  });
});

describe("step arguments", () => {
  it("hide the retry mark in the one-line summary only", () => {
    const html = renderToStaticMarkup(
      <TraceList follow={false} entries={[{ kind: "tool", id: "c1", name: "fetch_compound", arguments: { name: "aspirin", retry: true }, at: 0, result: result("fetch_compound") }]} />,
    );
    expect(html).toContain("name=aspirin");
    expect(html).not.toContain("retry=");
  });

  it("show a stored step that has no arguments", () => {
    const html = renderToStaticMarkup(
      <TraceList follow={false} entries={[{ kind: "tool", id: "c1", name: "list_jobs", arguments: null as unknown as Record<string, unknown>, at: 0, result: result("list_jobs") }]} />,
    );
    expect(html).toContain("list_jobs");
  });
});

describe("recovered steps", () => {
  const step = (id: string, name: string, args: Record<string, unknown>, outcome: string): TraceEntry => ({
    kind: "tool",
    id,
    name,
    arguments: args,
    at: 0,
    result: result(name, { id, result: outcome }),
  });
  const FAIL = JSON.stringify({ error: "validation failed" });
  const OK = JSON.stringify({ ok: true });

  it("marks a failed step that a later retry fixed as recovered, and keeps other failures red", () => {
    const html = renderToStaticMarkup(
      <TraceList
        follow={false}
        entries={[step("c1", "update_ttp", { ttp_id: "t1" }, FAIL), step("c2", "get_ttp", { ttp_id: "t1" }, FAIL), step("c3", "update_ttp", { ttp_id: "t1" }, OK)]}
      />,
    );
    expect(html.match(/aria-label="Failed, recovered"/g)).toHaveLength(1);
    expect(html.match(/aria-label="Failed"/g)).toHaveLength(1);
    expect(html).toContain("Recovered by a later call on the same target: validation failed");
    expect(html.indexOf('aria-label="Failed, recovered"')).toBeLessThan(html.indexOf("get_ttp"));
  });

  it("says when the agent marked the retry itself", () => {
    const html = renderToStaticMarkup(
      <TraceList follow={false} entries={[step("c1", "fetch_compound", { name: "asprinn" }, FAIL), step("c2", "fetch_compound", { name: "aspirin", retry: true }, OK)]} />,
    );
    expect(html).toContain("Recovered: the agent marked its next call as a retry, and it succeeded: validation failed");
    expect(html).toContain('title="This step failed. Recovered: the agent marked its next call as a retry, and it succeeded."');
  });
});
