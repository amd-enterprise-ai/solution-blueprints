// @vitest-environment jsdom
// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { afterEach, describe, expect, it, vi } from "vitest";
import { mount } from "../../test/dom";
import { Composer } from "./Composer";

vi.mock("../../lib/api", async (original) => ({ ...(await original<object>()), callTool: async () => ({}) }));

// The model list comes from the gateway; this test only needs the pending switch it reports.
const pending = { current: null as string | null };
vi.mock("../../lib/models", async (original) => ({
  ...(await original<object>()),
  useModels: () => ({ state: null, pending: pending.current, note: null, choose: () => {}, dismiss: () => {} }),
}));

const props = {
  value: "Design a BRD4 binder",
  onChange: () => {},
  onSend: () => true,
  onStop: () => {},
  busy: false,
  tools: [],
  theme: "light" as const,
  sessionId: "s-1",
  model: "gemma",
  defaultEffort: null,
};

const send = (root: Element) => root.querySelector('button[aria-label="Send"]') as HTMLButtonElement;
const describedBy = (element: Element) => document.getElementById(element.getAttribute("aria-describedby") ?? "")?.textContent;

describe("Send button", () => {
  afterEach(() => {
    pending.current = null;
  });

  it("says on screen why it is disabled when the agent is not connected", async () => {
    const view = await mount(<Composer {...props} connected={false} />);
    expect(send(view.container).disabled).toBe(true);
    expect(view.container.textContent).toContain("Not connected to the agent.");
    expect(describedBy(send(view.container))).toBe("Not connected to the agent.");
    await view.unmount();
  });

  it("says which model is still loading", async () => {
    pending.current = "gemma-4";
    const view = await mount(<Composer {...props} connected />);
    expect(send(view.container).disabled).toBe(true);
    expect(view.container.textContent).toContain("gemma-4 is still loading.");
    expect(describedBy(send(view.container))).toBe("gemma-4 is still loading.");
    await view.unmount();
  });

  it("says nothing while the agent is busy, where Stop replaces Send", async () => {
    const view = await mount(<Composer {...props} connected={false} busy />);
    expect(send(view.container)).toBeNull();
    expect(view.container.textContent).not.toContain("Not connected to the agent.");
    await view.unmount();
  });

  it("gives no reason when it can send", async () => {
    const view = await mount(<Composer {...props} connected />);
    expect(send(view.container).disabled).toBe(false);
    expect(send(view.container).getAttribute("aria-describedby")).toBeNull();
    expect(view.container.textContent).not.toContain("Not connected");
    await view.unmount();
  });
});
