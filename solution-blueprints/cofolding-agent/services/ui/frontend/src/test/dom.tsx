// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import type { ReactNode } from "react";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { vi } from "vitest";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

/** Render into the document; call `unmount` when done. */
export async function mount(node: ReactNode) {
  const container = document.createElement("div");
  document.body.append(container);
  const root = createRoot(container);
  await act(async () => root.render(node));
  return {
    container,
    unmount: async () => {
      await act(async () => root.unmount());
      container.remove();
    },
  };
}

/** Let pending promises and timers run. */
export async function settle() {
  for (let i = 0; i < 4; i += 1) await act(async () => new Promise((resolve) => setTimeout(resolve, 0)));
}

export const click = (element: Element) => act(async () => (element as HTMLElement).click());

export const job = (id: string, state = "stopped") => ({
  job_id: id,
  state,
  job_type: "optimization",
  created_at: "2026-01-01T00:00:00Z",
  csv_path: "results_1.csv",
  max_steps: 100,
});

/** A fetch stand-in: `answer` returns a Response, a JSON value or a promise of either. */
export function gateway(answer: (path: string) => unknown) {
  const fetcher = vi.fn(async (path: string) => {
    const reply = await answer(path);
    return reply instanceof Response ? reply : new Response(JSON.stringify(reply), { status: 200 });
  });
  vi.stubGlobal("fetch", fetcher);
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  return {
    /** How many requests went to paths containing `part`. */
    count: (part: string) => fetcher.mock.calls.filter(([path]) => path.includes(part)).length,
  };
}

export const tool = (name: string, result: unknown) => ({ name, result, panels: [] });

export function deferred() {
  let release: () => void = () => undefined;
  const promise = new Promise<void>((resolve) => {
    release = resolve;
  });
  return { promise, release };
}
