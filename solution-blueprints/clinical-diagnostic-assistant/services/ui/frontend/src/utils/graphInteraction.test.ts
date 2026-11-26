// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { describe, expect, it } from "vitest";
import {
  findMatchingCuis,
  resolveNodeClickTarget,
  selectNodesInRect,
  shouldDrawEdgeLabel,
  shouldDrawNodeLabel,
  truncateLabel,
} from "./graphInteraction";

describe("resolveNodeClickTarget", () => {
  it("routes a cluster-badge click to its parent CUI", () => {
    expect(resolveNodeClickTarget({ id: "cluster:L1_A", isCluster: true, clusterParentId: "L1_A" })).toEqual({
      type: "cluster",
      parentCui: "L1_A",
    });
  });

  it("routes a real node click to its own CUI", () => {
    expect(resolveNodeClickTarget({ id: "L1_A" })).toEqual({ type: "node", cui: "L1_A" });
  });

  it("routes a type-group badge click to its hub and relationship type", () => {
    expect(
      resolveNodeClickTarget({
        id: "HUB::IS_A",
        isTypeGroup: true,
        groupHubCui: "HUB",
        groupRelationshipType: "IS_A",
      }),
    ).toEqual({ type: "typeGroup", hubCui: "HUB", relationshipType: "IS_A" });
  });
});

describe("shouldDrawNodeLabel", () => {
  it("always draws the diagnosis label regardless of zoom", () => {
    expect(shouldDrawNodeLabel({ isDiagnosis: true, layer: 1 }, 0.1, 1.5)).toBe(true);
  });

  it("always draws layer1 labels regardless of zoom", () => {
    expect(shouldDrawNodeLabel({ isDiagnosis: false, layer: 1 }, 0.1, 1.5)).toBe(true);
  });

  it("hides layer2 labels below the zoom threshold", () => {
    expect(shouldDrawNodeLabel({ isDiagnosis: false, layer: 2 }, 1.0, 1.5)).toBe(false);
  });

  it("shows layer2 labels above the zoom threshold", () => {
    expect(shouldDrawNodeLabel({ isDiagnosis: false, layer: 2 }, 2.0, 1.5)).toBe(true);
  });

  it("never draws a label for a cluster badge, regardless of zoom", () => {
    expect(shouldDrawNodeLabel({ isDiagnosis: false, layer: 2, isCluster: true }, 5.0, 1.5)).toBe(false);
  });

  it("never draws a label for a type-group badge, regardless of zoom", () => {
    expect(shouldDrawNodeLabel({ isDiagnosis: false, layer: 1, isTypeGroup: true }, 5.0, 1.5)).toBe(false);
  });
});

describe("shouldDrawEdgeLabel", () => {
  it("hides edge labels below the threshold", () => {
    expect(shouldDrawEdgeLabel(1.0, 1.5)).toBe(false);
  });

  it("shows edge labels above the threshold", () => {
    expect(shouldDrawEdgeLabel(2.0, 1.5)).toBe(true);
  });
});

describe("findMatchingCuis", () => {
  const nodes = [
    { cui: "A", name: "Diabetes mellitus" },
    { cui: "B", name: "Diabetic nephropathy" },
    { cui: "C", name: "Hypertension" },
  ];

  it("matches case-insensitively on substring", () => {
    expect(findMatchingCuis(nodes, "diabet")).toEqual(["A", "B"]);
  });

  it("matches regardless of the query's own casing or surrounding whitespace", () => {
    expect(findMatchingCuis(nodes, "  HYPERTENSION ")).toEqual(["C"]);
  });

  it("returns an empty array for an empty query", () => {
    expect(findMatchingCuis(nodes, "")).toEqual([]);
  });

  it("returns an empty array for a whitespace-only query", () => {
    expect(findMatchingCuis(nodes, "   ")).toEqual([]);
  });

  it("returns an empty array when nothing matches", () => {
    expect(findMatchingCuis(nodes, "xyz")).toEqual([]);
  });

  it("preserves the input node order so match cycling is stable", () => {
    expect(findMatchingCuis([...nodes].reverse(), "diabet")).toEqual(["B", "A"]);
  });
});

describe("truncateLabel", () => {
  it("returns short text unchanged", () => {
    expect(truncateLabel("short", 20)).toBe("short");
  });

  it("truncates long text with an ellipsis", () => {
    expect(truncateLabel("a very long node name that exceeds the limit", 20)).toBe("a very long node na…");
  });
});

describe("selectNodesInRect", () => {
  const nodes = [
    { cui: "A", x: 0, y: 0 },
    { cui: "B", x: 50, y: 50 },
    { cui: "C", x: 100, y: 100 },
    { cui: "D", x: -50, y: -50 },
  ];

  it("selects nodes strictly inside the rectangle", () => {
    expect(selectNodesInRect(nodes, { x1: -10, y1: -10, x2: 60, y2: 60 }).sort()).toEqual(["A", "B"]);
  });

  it("excludes nodes outside the rectangle", () => {
    expect(selectNodesInRect(nodes, { x1: 200, y1: 200, x2: 300, y2: 300 })).toEqual([]);
  });

  it("includes a node exactly on the rectangle's boundary", () => {
    expect(selectNodesInRect(nodes, { x1: 0, y1: 0, x2: 0, y2: 0 })).toEqual(["A"]);
  });

  it("works regardless of which corner order the rectangle is given in", () => {
    const forward = selectNodesInRect(nodes, { x1: -10, y1: -10, x2: 60, y2: 60 });
    const reversed = selectNodesInRect(nodes, { x1: 60, y1: 60, x2: -10, y2: -10 });
    expect(forward.sort()).toEqual(reversed.sort());
  });

  it("returns an empty array for an empty node list", () => {
    expect(selectNodesInRect([], { x1: 0, y1: 0, x2: 100, y2: 100 })).toEqual([]);
  });
});
