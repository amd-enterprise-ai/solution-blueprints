// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { describe, expect, it } from "vitest";
import {
  assignSectorWedges,
  computeAngleOffset,
  computeClusterBadges,
  computeCollapseBadges,
  computeDynamicRingRadius,
  computeSectorRadius,
  computeSectorTargets,
  computeTypeGroups,
  computeVisibleLayer2,
  groupEdgesBySource,
  resolveLayer2ParentMap,
  TYPE_GROUP_THRESHOLD,
  typeGroupKey,
} from "./graphClustering";
import type { DiagnosisSubgraphEdge, DiagnosisSubgraphNode } from "../types/api";

const layer2Edges: DiagnosisSubgraphEdge[] = [
  { source_cui: "L1_A", target_cui: "L2_X", relationship_type: "IS_A" },
  { source_cui: "L1_B", target_cui: "L2_X", relationship_type: "ASSOCIATED_WITH" }, // multi-parent
  { source_cui: "L1_A", target_cui: "L2_Y", relationship_type: "DUE_TO" },
];
const layer2Nodes: DiagnosisSubgraphNode[] = [
  { cui: "L2_X", name: "X" },
  { cui: "L2_Y", name: "Y" },
];

describe("resolveLayer2ParentMap", () => {
  it("assigns each layer2 node its first-encountered parent by edge array order", () => {
    const parentMap = resolveLayer2ParentMap(layer2Edges);
    expect(parentMap.get("L2_X")).toBe("L1_A"); // first edge wins, not L1_B
    expect(parentMap.get("L2_Y")).toBe("L1_A");
  });
});

describe("computeClusterBadges", () => {
  const parentMap = resolveLayer2ParentMap(layer2Edges);

  it("creates one badge per layer1 parent with layer2 children, when nothing is expanded", () => {
    const badges = computeClusterBadges(new Set(["L1_A", "L1_B"]), layer2Edges, parentMap, new Set());
    const byParent = Object.fromEntries(badges.map((b) => [b.parentCui, b.count]));
    expect(byParent).toEqual({ L1_A: 2 }); // L1_B lost L2_X to L1_A via first-edge-wins, so 0 children -> no badge
  });

  it("omits a layer1 node with zero layer2 children entirely", () => {
    const badges = computeClusterBadges(new Set(["L1_C"]), layer2Edges, parentMap, new Set());
    expect(badges).toEqual([]);
  });

  it("omits a badge for a parent that is currently expanded", () => {
    const badges = computeClusterBadges(new Set(["L1_A"]), layer2Edges, parentMap, new Set(["L1_A"]));
    expect(badges).toEqual([]);
  });

  it("omits a badge for a parent that isn't itself currently connected/visible", () => {
    const badges = computeClusterBadges(new Set([]), layer2Edges, parentMap, new Set());
    expect(badges).toEqual([]);
  });
});

describe("computeCollapseBadges", () => {
  const parentMap = resolveLayer2ParentMap(layer2Edges);

  it("returns a badge for an expanded parent that has layer2 children", () => {
    const badges = computeCollapseBadges(new Set(["L1_A"]), parentMap, new Set(["L1_A", "L1_B"]));
    expect(badges).toEqual([{ parentCui: "L1_A", count: 2 }]);
  });

  it("returns nothing for a parent with zero layer2 children even if expanded", () => {
    const badges = computeCollapseBadges(new Set(["L1_C"]), parentMap, new Set(["L1_C"]));
    expect(badges).toEqual([]);
  });

  it("returns nothing for an expanded parent that isn't in layer1ConnectedCuis", () => {
    const badges = computeCollapseBadges(new Set(["L1_A"]), parentMap, new Set([]));
    expect(badges).toEqual([]);
  });

  it("returns nothing for a parent that isn't expanded (mirror-image sanity check)", () => {
    const badges = computeCollapseBadges(new Set([]), parentMap, new Set(["L1_A", "L1_B"]));
    expect(badges).toEqual([]);
  });

  it("produces a parent set disjoint from computeClusterBadges for the same inputs", () => {
    const layer1ConnectedCuis = new Set(["L1_A", "L1_B"]);
    const expandedClusters = new Set(["L1_A"]);
    const collapsedBadges = computeClusterBadges(layer1ConnectedCuis, layer2Edges, parentMap, expandedClusters);
    const collapseBadges = computeCollapseBadges(expandedClusters, parentMap, layer1ConnectedCuis);
    const collapsedParents = new Set(collapsedBadges.map((b) => b.parentCui));
    const collapseParents = new Set(collapseBadges.map((b) => b.parentCui));
    for (const parentCui of collapseParents) {
      expect(collapsedParents.has(parentCui)).toBe(false);
    }
  });
});

describe("computeVisibleLayer2", () => {
  const allTypes = new Set(["IS_A", "ASSOCIATED_WITH", "DUE_TO"]);

  it("shows nothing when no cluster is expanded", () => {
    const result = computeVisibleLayer2(layer2Nodes, layer2Edges, new Set(), new Set(["L1_A", "L1_B"]), allTypes);
    expect(result.nodes).toEqual([]);
    expect(result.edges).toEqual([]);
  });

  it("expanding the canonical (first-edge) parent reveals the node via that edge only", () => {
    const result = computeVisibleLayer2(layer2Nodes, layer2Edges, new Set(["L1_A"]), new Set(["L1_A", "L1_B"]), allTypes);
    expect(result.nodes.map((n) => n.cui).sort()).toEqual(["L2_X", "L2_Y"]);
    expect(result.edges).toEqual([
      { source_cui: "L1_A", target_cui: "L2_X", relationship_type: "IS_A" },
      { source_cui: "L1_A", target_cui: "L2_Y", relationship_type: "DUE_TO" },
    ]);
  });

  it("expanding a non-canonical parent still reveals the shared node via ITS OWN edge", () => {
    // L1_B -> L2_X exists in the raw data even though L2_X's canonical cluster is L1_A.
    const result = computeVisibleLayer2(layer2Nodes, layer2Edges, new Set(["L1_B"]), new Set(["L1_A", "L1_B"]), allTypes);
    expect(result.nodes.map((n) => n.cui)).toEqual(["L2_X"]);
    expect(result.edges).toEqual([{ source_cui: "L1_B", target_cui: "L2_X", relationship_type: "ASSOCIATED_WITH" }]);
  });

  it("hides an edge whose relationship type is filtered out even if its parent is expanded", () => {
    const result = computeVisibleLayer2(
      layer2Nodes,
      layer2Edges,
      new Set(["L1_A"]),
      new Set(["L1_A", "L1_B"]),
      new Set(["IS_A"]), // DUE_TO filtered out
    );
    expect(result.edges).toEqual([{ source_cui: "L1_A", target_cui: "L2_X", relationship_type: "IS_A" }]);
  });

  it("hides an edge whose parent isn't itself currently connected/visible, even if expanded", () => {
    const result = computeVisibleLayer2(layer2Nodes, layer2Edges, new Set(["L1_A"]), new Set([]), allTypes);
    expect(result.edges).toEqual([]);
  });

  it("expanding multiple parents reveals a shared node via all edges independently", () => {
    const result = computeVisibleLayer2(layer2Nodes, layer2Edges, new Set(["L1_A", "L1_B"]), new Set(["L1_A", "L1_B"]), allTypes);
    expect(result.nodes.map((n) => n.cui).sort()).toEqual(["L2_X", "L2_Y"]);
    expect(result.edges).toEqual([
      { source_cui: "L1_A", target_cui: "L2_X", relationship_type: "IS_A" },
      { source_cui: "L1_B", target_cui: "L2_X", relationship_type: "ASSOCIATED_WITH" },
      { source_cui: "L1_A", target_cui: "L2_Y", relationship_type: "DUE_TO" },
    ]);
  });
});

describe("computeSectorRadius", () => {
  it("places layer1 nodes and badges on the inner ring", () => {
    expect(computeSectorRadius(1, 100, 60)).toBe(100);
  });

  it("places layer2 nodes and badges at outerRingDelta from their local hub", () => {
    expect(computeSectorRadius(2, 100, 60)).toBe(60);
  });
});

describe("assignSectorWedges", () => {
  it("splits the full circle evenly when every weight is equal (default)", () => {
    const wedges = assignSectorWedges(["A", "B"]);
    expect(wedges.get("A")?.wedgeWidth).toBeCloseTo(Math.PI, 5);
    expect(wedges.get("B")?.wedgeWidth).toBeCloseTo(Math.PI, 5);
    expect(wedges.get("A")?.angle).toBeCloseTo(Math.PI / 2, 5);
    expect(wedges.get("B")?.angle).toBeCloseTo((3 * Math.PI) / 2, 5);
  });

  it("orders siblings deterministically by id, independent of input order", () => {
    const wedgesA = assignSectorWedges(["Z", "A"]);
    const wedgesB = assignSectorWedges(["A", "Z"]);
    expect(wedgesA).toEqual(wedgesB);
  });

  it("gives a heavier sibling a proportionally wider wedge", () => {
    const wedges = assignSectorWedges(["light", "heavy"], new Map([["heavy", 3]]));
    expect(wedges.get("heavy")?.wedgeWidth).toBeCloseTo((3 / 4) * 2 * Math.PI, 5);
    expect(wedges.get("light")?.wedgeWidth).toBeCloseTo((1 / 4) * 2 * Math.PI, 5);
  });

  it("places sibling i of N at ((i + 0.5) / N) * 2pi when all weights are equal", () => {
    const ids = ["A", "B", "C", "D"];
    const wedges = assignSectorWedges(ids);
    ids.forEach((id, i) => {
      expect(wedges.get(id)?.angle).toBeCloseTo(((i + 0.5) / ids.length) * 2 * Math.PI, 5);
    });
  });

  it("constrains wedges to a given angular range instead of the full circle", () => {
    const wedges = assignSectorWedges(["A", "B"], new Map(), Math.PI / 2, Math.PI);
    expect(wedges.get("A")?.wedgeStart).toBeCloseTo(Math.PI / 2, 5);
    expect(wedges.get("A")?.angle).toBeCloseTo(Math.PI / 2 + Math.PI / 4, 5);
    expect(wedges.get("B")?.angle).toBeCloseTo(Math.PI / 2 + (3 * Math.PI) / 4, 5);
    // both wedges' angles must stay within [rangeStart, rangeStart + rangeWidth]
    expect(wedges.get("B")!.angle).toBeLessThanOrEqual(Math.PI / 2 + Math.PI + 1e-9);
  });

  it("returns an empty map for an empty id list", () => {
    expect(assignSectorWedges([]).size).toBe(0);
  });
});

describe("computeAngleOffset", () => {
  it("places a node at distance radius, angle pi (due left of the hub)", () => {
    const radius = 42;
    const { dx, dy } = computeAngleOffset(Math.PI, radius);
    expect(Math.sqrt(dx * dx + dy * dy)).toBeCloseTo(radius, 5);
    expect(dx).toBeCloseTo(-radius, 5);
    expect(dy).toBeCloseTo(0, 5);
  });

  it("preserves the given radius in the resulting offset's magnitude", () => {
    const { dx, dy } = computeAngleOffset(1.2345, 50);
    expect(Math.sqrt(dx * dx + dy * dy)).toBeCloseTo(50, 5);
  });
});

describe("computeSectorTargets", () => {
  it("splits the circle evenly on the inner ring when no hub has any children (nothing expanded)", () => {
    const nodes = [
      { id: "DX", layer: 1 as const }, // diagnosis: no sectorHubId
      { id: "A", sectorHubId: "DX", layer: 1 as const },
      { id: "B", sectorHubId: "DX", layer: 1 as const },
    ];
    const targets = computeSectorTargets(nodes, 100, 60, 40);
    // Two equal-weight top-level siblings: an even split.
    expect(targets.get("A")?.angle).toBeCloseTo(Math.PI / 2, 5);
    expect(targets.get("B")?.angle).toBeCloseTo((3 * Math.PI) / 2, 5);
    expect(targets.get("A")?.radius).toBe(100);
    expect(targets.get("B")?.radius).toBe(100);
  });

  it("gives a hub with visible children a wider wedge than its childless siblings", () => {
    // With 3 equal-weight top-level siblings an even split puts each
    // exactly 2*pi/3 apart. Three siblings (not two -- with only two, any
    // split's midpoints are always exactly pi apart regardless of weight,
    // which can't distinguish weighted from unweighted) means a skewed
    // weight must show up as an uneven gap between adjacent siblings.
    const nodes = [
      { id: "DX", layer: 1 as const },
      { id: "busy", sectorHubId: "DX", layer: 1 as const },
      { id: "quiet1", sectorHubId: "DX", layer: 1 as const },
      { id: "quiet2", sectorHubId: "DX", layer: 1 as const },
      { id: "L2_1", sectorHubId: "busy", layer: 2 as const },
      { id: "L2_2", sectorHubId: "busy", layer: 2 as const },
    ];
    const targets = computeSectorTargets(nodes, 100, 60, 40);
    // "busy" has weight 3 (itself + 2 children); "quiet1"/"quiet2" have weight 1
    // each -- their gap (both childless) must shrink below the even-split 2*pi/3.
    const quiet1Angle = targets.get("quiet1")!.angle;
    const quiet2Angle = targets.get("quiet2")!.angle;
    expect(Math.abs(quiet2Angle - quiet1Angle)).toBeLessThan((2 * Math.PI) / 3);
  });

  it("confines a hub's children to that hub's own wedge, never a neighbor's", () => {
    const nodes = [
      { id: "DX", layer: 1 as const },
      { id: "P1", sectorHubId: "DX", layer: 1 as const },
      { id: "P2", sectorHubId: "DX", layer: 1 as const },
      { id: "P1_child", sectorHubId: "P1", layer: 2 as const },
      { id: "P2_child", sectorHubId: "P2", layer: 2 as const },
    ];
    const targets = computeSectorTargets(nodes, 100, 60, 40);
    const p1Wedge = assignSectorWedges(["P1", "P2"], new Map([["P1", 2], ["P2", 2]]));
    const p1Range = p1Wedge.get("P1")!;
    const p1ChildAngle = targets.get("P1_child")!.angle;
    // P1's own child's angle must fall within P1's own [wedgeStart, wedgeStart+wedgeWidth].
    expect(p1ChildAngle).toBeGreaterThanOrEqual(p1Range.wedgeStart - 1e-9);
    expect(p1ChildAngle).toBeLessThanOrEqual(p1Range.wedgeStart + p1Range.wedgeWidth + 1e-9);
  });

  it("grows a busy parent's children radius as its own wedge narrows", () => {
    // Many direct siblings squeeze every top-level wedge narrow; a parent with
    // several indirect children under a narrow wedge needs more radius than
    // the same parent would under a wide (few-sibling) wedge.
    const wideNodes = [
      { id: "DX", layer: 1 as const },
      { id: "P", sectorHubId: "DX", layer: 1 as const },
      { id: "C1", sectorHubId: "P", layer: 2 as const },
      { id: "C2", sectorHubId: "P", layer: 2 as const },
    ];
    const manySiblings = Array.from({ length: 20 }, (_, i) => ({
      id: `S${i}`,
      sectorHubId: "DX",
      layer: 1 as const,
    }));
    const narrowNodes = [{ id: "DX", layer: 1 as const }, ...manySiblings, ...wideNodes.slice(1)];
    const wideTargets = computeSectorTargets(wideNodes, 100, 60, 40);
    const narrowTargets = computeSectorTargets(narrowNodes, 100, 60, 40);
    expect(narrowTargets.get("C1")!.radius).toBeGreaterThan(wideTargets.get("C1")!.radius);
  });
});

describe("typeGroupKey", () => {
  it("combines hub and type into a stable composite key", () => {
    expect(typeGroupKey("HUB_1", "IS_A")).toBe("HUB_1::IS_A");
  });
});

describe("computeTypeGroups", () => {
  const manyChildren = [
    { childCui: "C1", type: "IS_A" },
    { childCui: "C2", type: "IS_A" },
    { childCui: "C3", type: "IS_A" },
    { childCui: "C4", type: "DUE_TO" },
    { childCui: "C5", type: "DUE_TO" },
    { childCui: "C6", type: "DUE_TO" },
    { childCui: "C7", type: "ASSOCIATED_WITH" },
  ];

  it("shows all children flat when at or below the threshold", () => {
    const fewChildren = manyChildren.slice(0, 3);
    const result = computeTypeGroups("HUB", fewChildren, new Set(), 6);
    expect(result.visibleChildCuis.sort()).toEqual(["C1", "C2", "C3"]);
    expect(result.badges).toEqual([]);
  });

  it("partitions into per-type badges when the threshold is exceeded, all collapsed by default -- except a type with only one child, which passes through flat", () => {
    const result = computeTypeGroups("HUB", manyChildren, new Set(), 6);
    // ASSOCIATED_WITH has exactly one child (C7) -- no badge for it, it's just visible.
    expect(result.visibleChildCuis).toEqual(["C7"]);
    const byType = Object.fromEntries(result.badges.map((b) => [b.relationshipType, b.count]));
    expect(byType).toEqual({ IS_A: 3, DUE_TO: 3 });
    expect(result.badges.every((b) => b.isExpanded === false)).toBe(true);
    expect(result.badges.every((b) => b.hubCui === "HUB")).toBe(true);
  });

  it("reveals a type's real children once that type's group is expanded, others stay collapsed (singleton types stay flat throughout)", () => {
    const result = computeTypeGroups("HUB", manyChildren, new Set([typeGroupKey("HUB", "IS_A")]), 6);
    // C7 (ASSOCIATED_WITH, a singleton type) is visible regardless of expansion.
    expect(result.visibleChildCuis.sort()).toEqual(["C1", "C2", "C3", "C7"]);
    const isaBadge = result.badges.find((b) => b.relationshipType === "IS_A");
    expect(isaBadge?.isExpanded).toBe(true);
    const dueToBadge = result.badges.find((b) => b.relationshipType === "DUE_TO");
    expect(dueToBadge?.isExpanded).toBe(false);
    expect(result.badges.find((b) => b.relationshipType === "ASSOCIATED_WITH")).toBeUndefined();
  });

  it("gives singleton types no badge while a larger type still gets one, all under the same hub", () => {
    const mixed = [
      { childCui: "S1", type: "RARE_TYPE_A" }, // singleton
      { childCui: "S2", type: "RARE_TYPE_B" }, // singleton
      { childCui: "M1", type: "COMMON_TYPE" },
      { childCui: "M2", type: "COMMON_TYPE" },
      { childCui: "M3", type: "COMMON_TYPE" },
      { childCui: "M4", type: "COMMON_TYPE" },
      { childCui: "M5", type: "COMMON_TYPE" },
      { childCui: "M6", type: "COMMON_TYPE" },
      { childCui: "M7", type: "COMMON_TYPE" },
    ]; // 9 total children, over the threshold of 6, COMMON_TYPE alone exceeds it
    const result = computeTypeGroups("HUB", mixed, new Set(), 6);
    expect(result.visibleChildCuis.sort()).toEqual(["S1", "S2"]);
    expect(result.badges).toEqual([{ hubCui: "HUB", relationshipType: "COMMON_TYPE", count: 7, isExpanded: false }]);
  });

  it("deduplicates a child that appears more than once, first-edge-wins on its type", () => {
    const dup = [
      { childCui: "C1", type: "IS_A" },
      { childCui: "C1", type: "DUE_TO" }, // should be ignored -- C1 already has a type
    ];
    const result = computeTypeGroups("HUB", dup, new Set(), 6);
    expect(result.visibleChildCuis).toEqual(["C1"]); // below threshold, shown flat regardless of type
  });

  it("returns nothing for an empty child list", () => {
    const result = computeTypeGroups("HUB", [], new Set(), 6);
    expect(result.visibleChildCuis).toEqual([]);
    expect(result.badges).toEqual([]);
  });

  it("uses the exported TYPE_GROUP_THRESHOLD as its default when threshold is omitted", () => {
    // TYPE_GROUP_THRESHOLD is 6: 7 children (manyChildren) must exceed it by default,
    // the same as when 6 is passed explicitly -- distinguishing "default applied" from
    // "some other default (e.g. no grouping at all)".
    const result = computeTypeGroups("HUB", manyChildren, new Set());
    expect(result.badges.length).toBeGreaterThan(0);
    expect(TYPE_GROUP_THRESHOLD).toBe(6);
  });

  it("shows children flat at exactly the threshold boundary (<=, not <)", () => {
    const atThreshold = manyChildren.slice(0, TYPE_GROUP_THRESHOLD); // 6 children total
    const result = computeTypeGroups("HUB", atThreshold, new Set());
    expect(result.visibleChildCuis.sort()).toEqual(["C1", "C2", "C3", "C4", "C5", "C6"]);
    expect(result.badges).toEqual([]);
  });
});

describe("groupEdgesBySource", () => {
  it("groups edges by their source_cui", () => {
    const edges: DiagnosisSubgraphEdge[] = [
      { source_cui: "P1", target_cui: "C1", relationship_type: "IS_A" },
      { source_cui: "P1", target_cui: "C2", relationship_type: "DUE_TO" },
      { source_cui: "P2", target_cui: "C3", relationship_type: "IS_A" },
    ];
    const grouped = groupEdgesBySource(edges);
    expect(grouped.get("P1")?.map((e) => e.target_cui)).toEqual(["C1", "C2"]);
    expect(grouped.get("P2")?.map((e) => e.target_cui)).toEqual(["C3"]);
  });

  it("returns an empty map for no edges", () => {
    expect(groupEdgesBySource([]).size).toBe(0);
  });
});

describe("computeDynamicRingRadius", () => {
  it("returns baseRadius when there are no siblings", () => {
    expect(computeDynamicRingRadius(100, 0, 40, 2 * Math.PI)).toBe(100);
  });

  it("returns baseRadius when it already comfortably accommodates the siblings", () => {
    expect(computeDynamicRingRadius(1000, 2, 40, 2 * Math.PI)).toBe(1000);
  });

  it("grows past baseRadius once siblings need more room than the full circle provides", () => {
    // 50 siblings * 40 spacing / (2*pi) ~= 318.3, well past a base of 100.
    const result = computeDynamicRingRadius(100, 50, 40, 2 * Math.PI);
    expect(result).toBeCloseTo((50 * 40) / (2 * Math.PI), 5);
    expect(result).toBeGreaterThan(100);
  });

  it("matches the exact needed-radius formula for a known input", () => {
    // 10 siblings at spacing = 2*pi*10 need exactly radius 100.
    const spacing = 2 * Math.PI * 10;
    expect(computeDynamicRingRadius(50, 10, spacing, 2 * Math.PI)).toBeCloseTo(100, 5);
  });

  it("needs proportionally more radius when confined to a narrower wedge", () => {
    // Same siblingCount/minArcSpacing as the full-circle case above, but squeezed
    // into a quarter circle -- needs 4x the radius for the same arc spacing.
    const fullCircle = computeDynamicRingRadius(100, 50, 40, 2 * Math.PI);
    const quarterCircle = computeDynamicRingRadius(100, 50, 40, Math.PI / 2);
    expect(quarterCircle).toBeCloseTo(fullCircle * 4, 5);
  });

  it("returns baseRadius for a degenerate zero-width wedge rather than dividing by zero", () => {
    expect(computeDynamicRingRadius(100, 5, 40, 0)).toBe(100);
  });
});
