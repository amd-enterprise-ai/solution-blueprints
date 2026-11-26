// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { describe, expect, it } from "vitest";
import { getRelationshipColor, hasSupportingGraph, RELATIONSHIP_TYPE_COLORS, RELATIONSHIP_TYPES } from "./diagnoses";
import type { Diagnosis } from "../types/api";

function makeDiagnosis(overrides: Partial<Diagnosis> = {}): Diagnosis {
  return {
    name: "Test diagnosis",
    confidence: 0.8,
    evidence: [],
    ...overrides,
  } as Diagnosis;
}

describe("hasSupportingGraph", () => {
  it("returns false when there is no supporting_subgraph at all", () => {
    expect(hasSupportingGraph(makeDiagnosis({ supporting_subgraph: undefined }))).toBe(false);
  });

  it("returns true when in_graph is true and at least one layer1 edge exists", () => {
    expect(
      hasSupportingGraph(
        makeDiagnosis({
          supporting_subgraph: {
            in_graph: true,
            layer1_nodes: [],
            layer1_edges: [{ source_cui: "A", target_cui: "B", relationship_type: "IS_A" }],
            layer2_nodes: [],
            layer2_edges: [],
            note_grounded: false,
          },
        }),
      ),
    ).toBe(true);
  });
});

describe("RELATIONSHIP_TYPE_COLORS", () => {
  it("has a color for every curated relationship type", () => {
    for (const type of RELATIONSHIP_TYPES) {
      expect(RELATIONSHIP_TYPE_COLORS[type]).toBeTruthy();
    }
  });
});

describe("getRelationshipColor", () => {
  it("returns the mapped color for a known type", () => {
    expect(getRelationshipColor("IS_A", "#fallback")).toBe(RELATIONSHIP_TYPE_COLORS.IS_A);
  });

  it("returns the fallback for an unrecognized type", () => {
    expect(getRelationshipColor("SOME_FUTURE_TYPE", "#fallback")).toBe("#fallback");
  });
});
