// @vitest-environment jsdom
// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { afterEach, describe, expect, it, vi } from "vitest";
import { click, mount } from "../../test/dom";
import { RefreshButton } from "./RefreshButton";

afterEach(() => document.body.replaceChildren());

const render = (busy: boolean, onClick: () => void = () => undefined, updatedAt: number | null = null, failed = false) =>
  mount(<RefreshButton onClick={onClick} busy={busy} updatedAt={updatedAt} failed={failed} label="Reload" />);

describe("RefreshButton", () => {
  it("is a named button that calls back when clicked", async () => {
    const onClick = vi.fn();
    const { container } = await render(false, onClick);
    const button = container.querySelector("button") as HTMLButtonElement;
    expect(button.type).toBe("button");
    expect(button.getAttribute("aria-label")).toBe("Reload");
    expect(button.getAttribute("aria-disabled")).toBe("false");
    await click(button);
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it("turns the arrow, stays focusable and ignores clicks while busy, and announces the reload", async () => {
    const onClick = vi.fn();
    const { container } = await render(true, onClick);
    const button = container.querySelector("button") as HTMLButtonElement;
    button.focus();
    expect(button.disabled).toBe(false);
    expect(document.activeElement).toBe(button);
    expect(button.getAttribute("aria-disabled")).toBe("true");
    expect(button.getAttribute("aria-busy")).toBe("true");
    expect(container.querySelector("svg")?.getAttribute("class")).toContain("animate-spin");
    await click(button);
    expect(onClick).not.toHaveBeenCalled();
    expect(container.querySelector('[role="status"]')?.textContent).toBe("Reloading");
  });

  it("shows when the data was last read, and announces it", async () => {
    const { container } = await render(false, undefined, new Date(2026, 0, 2, 3, 4, 5).getTime());
    expect(container.textContent).toContain("Updated 03:04:05");
    expect(container.querySelector('[role="status"]')?.textContent).toBe("Updated 03:04:05");
  });

  it("says the reload failed, and not that it was updated, after an earlier success", async () => {
    const { container } = await render(false, undefined, new Date(2026, 0, 2, 3, 4, 5).getTime(), true);
    expect(container.querySelector('[role="status"]')?.textContent).toBe("Reload failed");
    expect(container.textContent).toContain("Reload failed");
    expect(container.textContent).not.toContain("Updated");
  });
});
