// @vitest-environment jsdom
// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { afterEach, describe, expect, it, vi } from "vitest";
import { gateway, mount, settle } from "../test/dom";
import { DEFAULT_TITLE, useAppTitle } from "./useAppTitle";

function Title() {
  return <span data-testid="title">{useAppTitle()}</span>;
}

async function shown() {
  const view = await mount(<Title />);
  await settle();
  const text = view.container.textContent;
  await view.unmount();
  return text;
}

afterEach(() => {
  vi.unstubAllGlobals();
  document.body.replaceChildren();
});

describe("useAppTitle", () => {
  it("shows the title the gateway reports", async () => {
    gateway(() => ({ title: "My Agent" }));
    expect(await shown()).toBe("My Agent");
  });

  it("keeps the default when the gateway reports none", async () => {
    gateway(() => ({ model: "m" }));
    expect(await shown()).toBe(DEFAULT_TITLE);
  });

  it("keeps the default when the request fails", async () => {
    gateway(() => new Response("{}", { status: 503 }));
    expect(await shown()).toBe(DEFAULT_TITLE);
  });
});
