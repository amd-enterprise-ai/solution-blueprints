// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { describe, expect, it } from "vitest";
import { toggleClusterInSet } from "./clusterState";

describe("toggleClusterInSet", () => {
  it("adds a CUI that isn't currently in the set", () => {
    const result = toggleClusterInSet(new Set(["A"]), "B");
    expect(Array.from(result).sort()).toEqual(["A", "B"]);
  });

  it("removes a CUI that's currently in the set", () => {
    const result = toggleClusterInSet(new Set(["A", "B"]), "B");
    expect(Array.from(result)).toEqual(["A"]);
  });

  it("never mutates the input set", () => {
    const input = new Set(["A"]);
    toggleClusterInSet(input, "B");
    expect(Array.from(input)).toEqual(["A"]);
  });
});
