// @vitest-environment jsdom
// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { act } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { clearToolCache } from "../../lib/api";
import { focusRun } from "../../lib/workbenchBus";
import { click, deferred, gateway, job, mount, settle, tool } from "../../test/dom";
import { JobsPanel } from "./JobsPanel";

vi.mock("../../hooks/useSessions", () => {
  const owners = new Map<string, string>();
  return { refreshSessionList: () => undefined, useSessionRuns: () => null, useRunsKnown: () => true, useJobOwners: () => owners };
});

afterEach(() => {
  vi.unstubAllGlobals();
  clearToolCache();
  act(() => focusRun(null));
  document.body.replaceChildren();
});

const panel = (id: string) => {
  focusRun(id);
  return <JobsPanel theme="light" onAsk={() => undefined} />;
};
const button = (container: HTMLElement) => container.querySelector('button[aria-label="Refresh"]') as HTMLButtonElement;

describe("JobsPanel refresh", () => {
  it("asks the gateway again inside the cache window, stays busy for the whole reload and then shows when it finished", async () => {
    const hold = deferred();
    let structureCalls = 0;
    const gw = gateway(async (path) => {
      if (path.endsWith("/structures")) {
        structureCalls += 1;
        if (structureCalls > 1) await hold.promise;
        return [];
      }
      if (path.endsWith("/get_optimization_status")) return tool("get_optimization_status", job("run-a"));
      if (path.endsWith("/list_jobs")) return tool("list_jobs", [job("run-a")]);
      return tool("other", []);
    });
    const { container, unmount } = await mount(panel("run-a"));
    await settle();
    expect(gw.count("/list_jobs")).toBe(1);
    expect(container.textContent).not.toContain("Updated");

    await click(button(container));
    expect(button(container).getAttribute("aria-busy")).toBe("true");
    await settle();
    expect(gw.count("/list_jobs")).toBe(2);
    expect(gw.count("/get_optimization_status")).toBe(2);

    // The structures are still downloading: still busy, and a second click starts nothing.
    expect(button(container).getAttribute("aria-busy")).toBe("true");
    expect(button(container).disabled).toBe(false);
    await click(button(container));
    await settle();
    expect(gw.count("/list_jobs")).toBe(2);
    expect(structureCalls).toBe(2);

    hold.release();
    await settle();
    expect(button(container).getAttribute("aria-busy")).toBe("false");
    expect(container.textContent).toMatch(/Updated \d\d:\d\d:\d\d/);
    expect(container.querySelector('[role="status"]')?.textContent).toMatch(/^Updated/);
    await unmount();
  });

  it("shows a failed reload while the data stays on screen, and is not busy afterwards", async () => {
    let lists = 0;
    gateway((path) => {
      if (path.endsWith("/list_jobs")) {
        lists += 1;
        return lists === 1 ? tool("list_jobs", [job("run-b")]) : new Response("down", { status: 500, statusText: "Server Error" });
      }
      if (path.endsWith("/structures")) return [];
      return tool("other", job("run-b"));
    });
    const { container, unmount } = await mount(panel("run-b"));
    await settle();
    await click(button(container));
    await settle();
    expect(container.textContent).toContain("Could not refresh the jobs");
    expect(button(container).getAttribute("aria-busy")).toBe("false");
    expect(container.textContent).not.toContain("Updated");
    await unmount();
  });

  it("forces the structures download only for a manual reload, not each time a finished run is shown again", async () => {
    const gw = gateway((path) => {
      if (path.endsWith("/list_jobs")) return tool("list_jobs", [job("run-c"), { ...job("run-d"), created_at: "2025-01-01T00:00:00Z" }]);
      if (path.endsWith("/structures")) return [];
      return tool("other", job("run-c"));
    });
    const { container, unmount } = await mount(panel("run-c"));
    await settle();
    expect(gw.count("run-c/structures")).toBe(1);

    await click(button(container));
    await settle();
    expect(gw.count("run-c/structures")).toBe(2);

    await act(async () => focusRun("run-d"));
    await settle();
    await act(async () => focusRun("run-c"));
    await settle();
    expect(gw.count("run-d/structures")).toBe(1);
    expect(gw.count("run-c/structures")).toBe(2);
    await unmount();
  });
});

describe("JobsPanel run actions", () => {
  // Restart needs a TTP; without one the run flow cannot start again.
  const restartable = (state: string) => ({ ...job("run-a", state), ttp_id: "ttp-1" });
  const show = async (state: string) => {
    gateway(async (path) => {
      if (path.endsWith("/structures")) return [];
      if (path.endsWith("/get_optimization_status")) return tool("get_optimization_status", restartable(state));
      if (path.endsWith("/list_jobs")) return tool("list_jobs", [restartable(state)]);
      return tool("other", []);
    });
    const view = await mount(panel("run-a"));
    await settle();
    return view;
  };
  const named = (container: HTMLElement, text: string) => [...container.querySelectorAll("button")].find((b) => b.textContent?.trim().startsWith(text))!;

  it("marks the actions that start the run flow with the run colour", async () => {
    const { container, unmount } = await show("stopped");
    expect(named(container, "Restart").className).toContain("var(--color-run)");
    // A stopped run resumes from "Ask agent", so it starts the run flow too.
    expect(named(container, "Ask agent").className).toContain("var(--color-run)");
    expect(named(container, "Results").className).not.toContain("var(--color-run)");
    await unmount();
  });

  it("leaves Ask agent neutral while the run is going, where it asks for a review", async () => {
    const { container, unmount } = await show("running");
    expect(named(container, "Ask agent").className).not.toContain("var(--color-run)");
    expect(named(container, "Stop").className).toContain("text-accent");
    await unmount();
  });
});
