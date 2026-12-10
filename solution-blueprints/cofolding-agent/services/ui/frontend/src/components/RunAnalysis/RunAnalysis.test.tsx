// @vitest-environment jsdom
// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { act } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { clearToolCache } from "../../lib/api";
import { focusRun } from "../../lib/workbenchBus";
import { click, deferred, gateway, job, mount, settle, tool } from "../../test/dom";
import { RunAnalysis } from "./RunAnalysis";

vi.mock("../../hooks/useSessions", () => {
  const owners = new Map<string, string>();
  return { useSessionRuns: () => null, useRunsKnown: () => true, useJobOwners: () => owners };
});

afterEach(() => {
  vi.unstubAllGlobals();
  clearToolCache();
  act(() => focusRun(null));
  document.body.replaceChildren();
});

const panel = (id: string) => {
  focusRun(id);
  return <RunAnalysis sessionId={null} theme="light" />;
};
const button = (container: HTMLElement) => container.querySelector('button[aria-label="Reload"]') as HTMLButtonElement;

describe("RunAnalysis reload", () => {
  it("asks the gateway again inside the cache window, stays busy until the results are in and then shows when it finished", async () => {
    const hold = deferred();
    let files = 0;
    const gw = gateway(async (path) => {
      if (path.includes("/files/")) {
        files += 1;
        if (files > 1) await hold.promise;
        return new Response("", { status: 404 });
      }
      return tool("list_jobs", [job("run-a")]);
    });
    const { container, unmount } = await mount(panel("run-a"));
    await settle();
    expect(gw.count("/list_jobs")).toBe(1);
    expect(container.textContent).not.toContain("Updated");

    await click(button(container));
    expect(button(container).getAttribute("aria-busy")).toBe("true");
    await settle();
    expect(gw.count("/list_jobs")).toBe(2);
    expect(button(container).getAttribute("aria-busy")).toBe("true");

    hold.release();
    await settle();
    expect(button(container).getAttribute("aria-busy")).toBe("false");
    expect(container.textContent).toMatch(/Updated \d\d:\d\d:\d\d/);
    await unmount();
  });

  it("shows a failed reload while the data stays on screen", async () => {
    let lists = 0;
    gateway((path) => {
      if (path.includes("/files/")) return new Response("", { status: 404 });
      lists += 1;
      return lists === 1 ? tool("list_jobs", [job("run-b")]) : new Response("down", { status: 500, statusText: "Server Error" });
    });
    const { container, unmount } = await mount(panel("run-b"));
    await settle();
    await click(button(container));
    await settle();
    expect(container.querySelector('[role="alert"]')?.textContent).toContain("Could not read the runs");
    expect(button(container).getAttribute("aria-busy")).toBe("false");
    expect(container.textContent).not.toContain("Updated");
    expect(container.textContent).toContain("Reload failed");
    await unmount();
  });
});
