// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { describe, expect, it } from "vitest";
import { computeGridTemplate } from "./collapsedColumns";

const ALL_EXPANDED = { cases: false, note: false, results: false, graph: false };

describe("computeGridTemplate", () => {
  it("emits four tracks when the graph is shown", () => {
    expect(computeGridTemplate(ALL_EXPANDED)).toBe("280px 1fr 1fr 1fr");
  });

  it("drops the graph track when the graph is hidden, even if it was expanded", () => {
    expect(computeGridTemplate(ALL_EXPANDED, false)).toBe("280px 1fr 1fr");
  });

  it("lets Cases grow when it is the only expanded column and the graph is hidden", () => {
    const state = { cases: false, note: true, results: true, graph: false };
    expect(computeGridTemplate(state, false)).toBe("minmax(280px, 1fr) 40px 40px");
    expect(computeGridTemplate(state, true)).toBe("280px 40px 40px 1fr");
  });
});
