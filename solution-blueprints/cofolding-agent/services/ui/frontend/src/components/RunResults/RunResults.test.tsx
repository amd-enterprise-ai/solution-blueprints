// @vitest-environment jsdom
// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { act } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { clearToolCache, download } from "../../lib/api";
import { focusRun } from "../../lib/workbenchBus";
import { click, deferred, gateway, job, mount, settle, tool } from "../../test/dom";
import { RunResults } from "./RunResults";

vi.mock("../../lib/api", async (original) => ({ ...(await original<typeof import("../../lib/api")>()), download: vi.fn() }));

vi.mock("../../lib/rdkit", async (original) => ({
  ...(await original<typeof import("../../lib/rdkit")>()),
  loadRDKit: async () => ({}),
  withMol: (_rdkit: unknown, smiles: string, read: (mol: { get_molblock: () => string }) => unknown) => read({ get_molblock: () => `${smiles}\n  mock\n\nM  END` }),
}));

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
  return <RunResults artifacts={{ structures: [], molecules: [], tables: [], properties: [], interactions: [], steps: [] }} theme="light" sessionId={null} />;
};
const button = (container: HTMLElement) => container.querySelector('button[aria-label="Reload"]') as HTMLButtonElement;

describe("RunResults reload", () => {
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

  it("announces a failure, not the earlier success, when a later reload fails", async () => {
    let lists = 0;
    gateway((path) => {
      if (path.includes("/files/")) return new Response("", { status: 404 });
      lists += 1;
      return lists <= 2 ? tool("list_jobs", [job("run-b")]) : new Response("down", { status: 500, statusText: "Server Error" });
    });
    const { container, unmount } = await mount(panel("run-b"));
    await settle();
    await click(button(container));
    await settle();
    const status = () => container.querySelector('[role="status"]')?.textContent;
    expect(status()).toMatch(/^Updated \d\d:\d\d:\d\d$/);
    await click(button(container));
    await settle();
    expect(container.querySelector('[role="alert"]')?.textContent).toContain("Could not read the runs");
    expect(status()).toBe("Reload failed");
    expect(container.textContent).toContain("Reload failed");
    expect(container.textContent).not.toContain("Updated");
    await unmount();
  });
});

const RESULTS = ["SMILES,total_score,SMILES_state,QED,Step", "CCO,0.71,1,0.4,0", "CCN,0.52,1,0.5,0", "CCC,0.33,1,0.44,1"].join("\n");
const WITH_FAILURE = `${RESULTS}\nC1CC,0,0,0,1`;

async function showResults(id: string, csv: string) {
  gateway((path) => (path.includes("/files/") ? new Response(csv, { status: 200 }) : tool("list_jobs", [job(id)])));
  const mounted = await mount(panel(id));
  await settle();
  return mounted;
}
const textButton = (container: HTMLElement, text: string) => [...container.querySelectorAll("button")].find((b) => b.textContent?.trim().startsWith(text)) as HTMLButtonElement;
/** Type into a controlled input the way a user does. */
async function typeInto(input: HTMLInputElement, value: string) {
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await settle();
}
/** The text of the element that describes `element`, for assistive technology. */
const describedBy = (element: Element) => {
  const id = element.getAttribute("aria-describedby");
  return id ? document.getElementById(id)?.textContent : null;
};
const toggle = (container: HTMLElement, text: string) =>
  [...container.querySelectorAll("label")].find((l) => l.textContent?.trim().startsWith(text))!.querySelector("input") as HTMLInputElement;

describe("RunResults export", () => {
  it("writes only the selected rows to the CSV, and every row shown when none is selected", async () => {
    vi.mocked(download).mockClear();
    const { container, unmount } = await showResults("run-csv", RESULTS);
    await click(textButton(container, "CSV"));
    expect(vi.mocked(download).mock.calls[0][1].trim().split("\n")).toHaveLength(4);

    await click(container.querySelector('input[aria-label="Select row 2"]')!);
    expect(textButton(container, "CSV").title).toBe("Download the 1 selected row as CSV");
    await click(textButton(container, "CSV"));
    const lines = vi.mocked(download).mock.calls[1][1].trim().split("\n");
    expect(lines).toHaveLength(2);
    expect(lines[1]).toContain("CCN");
    await unmount();
  });
});

describe("RunResults export of a filtered selection", () => {
  it("counts only the selected rows that the filters show", async () => {
    vi.mocked(download).mockClear();
    const { container, unmount } = await showResults("run-sel", RESULTS);
    for (const row of [1, 2, 3]) await click(container.querySelector(`input[aria-label="Select row ${row}"]`)!);
    expect(textButton(container, "SDF").textContent).toContain("(3)");

    await typeInto(container.querySelector('input[aria-label="Minimum score"]')!, "0.5");
    expect(textButton(container, "SDF").textContent).toContain("(2)");
    expect(textButton(container, "SDF").title).toBe("Download the 2 selected molecules as an SD file");
    expect(textButton(container, "CSV").title).toBe("Download the 2 selected rows as CSV");
    await click(textButton(container, "CSV"));
    expect(vi.mocked(download).mock.calls[0][1].trim().split("\n")).toHaveLength(3);
    await unmount();
  });

  it("disables CSV, Copy and SDF with one reason when the filters hide every selected row", async () => {
    const { container, unmount } = await showResults("run-hidden", RESULTS);
    await click(container.querySelector('input[aria-label="Select row 3"]')!);
    await typeInto(container.querySelector('input[aria-label="Minimum score"]')!, "0.5");
    const reason = "The filters hide all the selected rows. Change the filters or the selection.";
    for (const name of ["CSV", "Copy", "SDF"]) {
      expect(textButton(container, name).disabled).toBe(true);
      expect(textButton(container, name).title).toBe(reason);
      // The description is text the user can see, not a hidden-only label.
      expect(describedBy(textButton(container, name))).toBe(reason);
      expect(document.getElementById(textButton(container, name).getAttribute("aria-describedby")!)!.className).not.toContain("sr-only");
    }
    expect(container.textContent).toContain(reason);
    await unmount();
  });
});

describe("RunResults without a table", () => {
  it("says nothing about exports when the results file cannot be read", async () => {
    gateway((path) => (path.includes("/files/") ? new Response("nope", { status: 404 }) : tool("list_jobs", [job("run-404")])));
    const { container, unmount } = await mount(panel("run-404"));
    await settle();
    expect(container.textContent).not.toContain("No rows are shown.");
    await unmount();
  });
});

describe("RunResults filters", () => {
  it("disables the Failed filter when no row failed", async () => {
    const { container, unmount } = await showResults("run-ok", RESULTS);
    const failed = toggle(container, "Failed");
    expect(failed.disabled).toBe(true);
    expect(failed.checked).toBe(false);
    // The reason is beside the toggle, not inside its label: it describes the checkbox, it does not name it.
    expect(failed.closest("label")!.textContent!.trim()).toBe("Failed");
    expect(failed.closest("label")!.title).toBe("This run has no failed rows.");
    expect(describedBy(failed)).toBe("none failed");
    expect(failed.closest("label")!.contains(document.getElementById(failed.getAttribute("aria-describedby")!))).toBe(false);
    expect(toggle(container, "Unique").closest("label")!.title).toContain("highest total score");
    await unmount();
  });

  it("keeps the Failed filter on when rows failed, and hides them when it is cleared", async () => {
    const { container, unmount } = await showResults("run-bad", WITH_FAILURE);
    const failed = toggle(container, "Failed");
    expect(failed.disabled).toBe(false);
    expect(failed.getAttribute("aria-describedby")).toBeNull();
    expect(failed.checked).toBe(true);
    expect(container.textContent).toContain("4 molecules");
    await click(failed);
    expect(container.textContent).toContain("3 of 4 molecules");
    await unmount();
  });
});

describe("RunResults SD file", () => {
  it("writes the selected rows that the filters show, named for the selection", async () => {
    vi.mocked(download).mockClear();
    const { container, unmount } = await showResults("run-sdf", RESULTS);
    for (const row of [1, 2, 3]) await click(container.querySelector(`input[aria-label="Select row ${row}"]`)!);
    await typeInto(container.querySelector('input[aria-label="Minimum score"]')!, "0.5");
    await click(textButton(container, "SDF"));
    await settle();
    const [name, sdf] = vi.mocked(download).mock.calls[0];
    expect(name).toBe("run-sdf-selected.sdf");
    expect(sdf.match(/\$\$\$\$/g)).toHaveLength(2);
    expect(sdf).toContain("run-sdf step 0 row 1");
    expect(sdf).toContain("run-sdf step 0 row 2");
    expect(sdf).not.toContain("row 3");

    await click(textButton(container, "CSV"));
    expect(vi.mocked(download).mock.calls[1][0]).toBe("run-sdf-selected.csv");
    await unmount();
  });

  it("writes the top rows without a failure when nothing is selected", async () => {
    vi.mocked(download).mockClear();
    const { container, unmount } = await showResults("run-top", WITH_FAILURE);
    await click(textButton(container, "SDF"));
    await settle();
    const [name, sdf] = vi.mocked(download).mock.calls[0];
    expect(name).toBe("run-top-top-3.sdf");
    expect(sdf.match(/\$\$\$\$/g)).toHaveLength(3);
    expect(sdf).not.toContain("C1CC");
    await click(textButton(container, "CSV"));
    expect(vi.mocked(download).mock.calls[1][0]).toBe("run-top-results.csv");
    await unmount();
  });
});

describe("RunResults hidden selection", () => {
  it("says how many selected rows the filters hide, and clears the selection", async () => {
    const { container, unmount } = await showResults("run-hint", RESULTS);
    for (const row of [1, 3]) await click(container.querySelector(`input[aria-label="Select row ${row}"]`)!);
    expect(container.textContent).not.toContain("The filters hide");
    await typeInto(container.querySelector('input[aria-label="Minimum score"]')!, "0.5");
    expect(container.textContent).toContain("The filters hide 1 selected row. Exports do not include them.");
    expect(textButton(container, "SDF").textContent).toContain("(1)");

    await click(textButton(container, "Clear selection"));
    expect(container.textContent).not.toContain("The filters hide");
    expect(textButton(container, "SDF").textContent).toContain("top");
    await unmount();
  });
});

describe("RunResults labels", () => {
  it("names every cause of a failed row and says what Unique keeps", async () => {
    const { container, unmount } = await showResults("run-tips", WITH_FAILURE);
    expect(toggle(container, "Failed").closest("label")!.title).toBe("Show the failed rows: invalid SMILES, duplicates, no total score, or a score component with no value.");
    expect(toggle(container, "Unique").closest("label")!.title).toBe("Show one row for each SMILES: the highest total score among the rows that the other filters show.");
    await unmount();
  });

  it("counts one molecule in the singular", async () => {
    const { container, unmount } = await showResults("run-one", "SMILES,total_score,SMILES_state,Step\nCCO,0.7,1,0");
    expect(container.textContent).toContain("1 molecule");
    expect(container.textContent).not.toContain("1 molecules");
    await unmount();
  });
});
