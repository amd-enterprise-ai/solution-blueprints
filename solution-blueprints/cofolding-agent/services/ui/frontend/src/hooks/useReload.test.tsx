// @vitest-environment jsdom
// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { act, useEffect } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { mount } from "../test/dom";
import { RELOAD_TIMEOUT_MS, useReload } from "./useReload";

type Hook = ReturnType<typeof useReload>;

/** Mount the hook; `latest()` is its current value, and each tick's effect runs `work`. */
async function setup(work: () => Promise<boolean | void>) {
  let current: Hook | undefined;
  function Probe() {
    const hook = useReload();
    current = hook;
    const { tick, track } = hook;
    // eslint-disable-next-line react-hooks/exhaustive-deps
    useEffect(() => track(tick, work()), [tick]);
    return null;
  }
  const view = await mount(<Probe />);
  return { ...view, latest: () => current as Hook };
}
afterEach(() => {
  vi.useRealTimers();
  document.body.replaceChildren();
});

describe("useReload", () => {
  it("clears busy and marks the reload failed when a request never settles", async () => {
    vi.useFakeTimers();
    let calls = 0;
    const { latest, unmount } = await setup(() => (++calls === 1 ? Promise.resolve() : new Promise<void>(() => undefined)));
    await act(async () => latest().reload());
    expect(latest().reloading).toBe(true);
    await act(async () => vi.advanceTimersByTimeAsync(RELOAD_TIMEOUT_MS - 1));
    expect(latest().reloading).toBe(true);
    await act(async () => vi.advanceTimersByTimeAsync(1));
    expect(latest().reloading).toBe(false);
    expect(latest().failed).toBe(true);
    expect(latest().updatedAt).toBeNull();
    await unmount();
  });

  it("can reload again after a timeout and ignores the late answer of the hung request", async () => {
    vi.useFakeTimers();
    const hung: Array<() => void> = [];
    let calls = 0;
    const { latest, unmount } = await setup(() =>
      ++calls === 2 ? new Promise<void>((resolve) => hung.push(resolve)) : Promise.resolve(),
    );
    await act(async () => latest().reload());
    await act(async () => vi.advanceTimersByTimeAsync(RELOAD_TIMEOUT_MS));
    expect(latest().failed).toBe(true);
    await act(async () => latest().reload());
    await act(async () => vi.advanceTimersByTimeAsync(0));
    expect(latest().reloading).toBe(false);
    expect(latest().failed).toBe(false);
    expect(latest().updatedAt).not.toBeNull();
    hung.forEach((release) => release());
    await act(async () => vi.advanceTimersByTimeAsync(0));
    expect(latest().failed).toBe(false);
    await unmount();
  });
});
