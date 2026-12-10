// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { describe, expect, it } from "vitest";
import { summarise } from "./format";

describe("summarise", () => {
  it("leaves out arguments set to null or left undefined", () => {
    expect(summarise({ ttp_id: "t1", learning_rate: null, termination: null, seed_smiles: undefined, max_steps: 50 })).toBe("ttp_id=t1  max_steps=50");
  });

  it("keeps false, zero and empty values, which say something", () => {
    expect(summarise({ force: false, step: 0, note: "" })).toBe("force=false  step=0  note=");
  });
});
