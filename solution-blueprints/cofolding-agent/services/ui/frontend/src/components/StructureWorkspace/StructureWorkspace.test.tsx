// @vitest-environment jsdom
// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import type { InteractionsPanel, StructurePanel } from "../../types/api";
import type { Sourced } from "../../lib/artifacts";
import { click, mount } from "../../test/dom";
import { StructureWorkspace } from "./StructureWorkspace";

// The 3D view needs WebGL; these tests only use the bar around it.
vi.mock("../../lib/molstar", async (original) => ({ ...(await original<object>()), StructureView: { create: () => new Promise(() => {}) } }));
vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });

const PATH = "uploads/s-1/4ZC9.cif";
const structure: StructurePanel = { kind: "structure", tool: "upload", name: "4ZC9.cif", path: PATH, url: `/files/${PATH}`, format: "cif" };
const profile = (extra: Partial<InteractionsPanel> = {}): Sourced<InteractionsPanel> => ({
  tool: "profile_interactions",
  at: 0,
  item: { kind: "interactions", tool: "profile_interactions", name: "4zc9", structurePath: PATH, smiles: null, error: null, counts: {}, contacts: [], totalContacts: 43, ...extra },
});

const bar = (interactions: Sourced<InteractionsPanel>[]) =>
  renderToStaticMarkup(<StructureWorkspace structures={[{ item: structure, tool: "upload", at: 0 }]} active={structure} onSelect={() => {}} interactions={interactions} theme="light" onAsk={() => {}} />);

describe("profile button in the details bar", () => {
  it("offers to profile a structure that has no profile yet, with the details closed", () => {
    const html = bar([]);
    expect(html).toContain("Show details");
    expect(html).toMatch(/>Profile<\/button>/);
  });

  it("offers to profile again a structure that has a profile", () => {
    const html = bar([profile()]);
    expect(html).toContain("43 contacts");
    expect(html).toMatch(/>Profile again<\/button>/);
  });

  it("offers to profile a structure whose profile failed", () => {
    expect(bar([profile({ error: "could not parse structure" })])).toMatch(/>Profile<\/button>/);
  });
});

/** A button in the bar above the details drawer, by its label. */
const barButton = (root: Element, label: string) =>
  [...root.querySelectorAll('section[aria-label="Structure details"] > div:first-child button')].find((b) => b.textContent === label);

describe("profile button click", () => {
  it("asks the agent to profile the structure that is shown", async () => {
    const asked: string[] = [];
    const view = await mount(
      <StructureWorkspace structures={[{ item: structure, tool: "upload", at: 0 }]} active={structure} onSelect={() => {}} interactions={[]} theme="light" onAsk={(text) => asked.push(text)} />,
    );
    const button = barButton(view.container, "Profile");
    expect(button).toBeDefined();
    await click(button!);
    expect(asked).toEqual([`Profile the protein-ligand interactions of ${PATH}.`]);
    await view.unmount();
  });
});

describe("profile button visibility", () => {
  const mounted = async (interactions: Sourced<InteractionsPanel>[]) =>
    mount(<StructureWorkspace structures={[{ item: structure, tool: "upload", at: 0 }]} active={structure} onSelect={() => {}} interactions={interactions} theme="light" onAsk={() => {}} />);

  it("is hidden while the open Contacts tab offers the same request", async () => {
    const view = await mounted([]);
    expect(barButton(view.container, "Profile")).toBeDefined();
    await click(barButton(view.container, "Show details")!);
    expect(view.container.textContent).toContain("Ask the agent to profile it");
    expect(barButton(view.container, "Profile")).toBeUndefined();
    await view.unmount();
  });

  it("is not offered when the structure has no ligand", async () => {
    const view = await mounted([profile({ error: "ValueError: no ligand in this structure" })]);
    expect(barButton(view.container, "Profile")).toBeUndefined();
    expect(barButton(view.container, "Profile again")).toBeUndefined();
    await view.unmount();
  });
});
