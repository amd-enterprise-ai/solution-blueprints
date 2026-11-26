// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import type { DiagnosisSubgraphEdge, DiagnosisSubgraphNode } from "../types/api";

export interface ClusterBadge {
  parentCui: string;
  count: number;
}

/**
 * A layer2 node can have more than one layer2_edges entry (multiple layer1 parents
 * pointing at the same indirect concept). It's assigned to exactly one cluster for
 * positioning/badge-counting purposes -- its first-encountered parent, by edge array
 * order -- but computeVisibleLayer2 below still draws a DIFFERENT parent's own edge to
 * it independently once that other parent is expanded (no node duplication needed).
 */
export function resolveLayer2ParentMap(layer2Edges: DiagnosisSubgraphEdge[]): Map<string, string> {
  const parentMap = new Map<string, string>();
  for (const edge of layer2Edges) {
    if (!parentMap.has(edge.target_cui)) {
      parentMap.set(edge.target_cui, edge.source_cui);
    }
  }
  return parentMap;
}

export function computeClusterBadges(
  layer1ConnectedCuis: Set<string>,
  _layer2Edges: DiagnosisSubgraphEdge[],
  parentMap: Map<string, string>,
  expandedClusters: Set<string>,
): ClusterBadge[] {
  const countByParent = new Map<string, number>();
  for (const parentCui of parentMap.values()) {
    if (!layer1ConnectedCuis.has(parentCui)) continue;
    if (expandedClusters.has(parentCui)) continue;
    countByParent.set(parentCui, (countByParent.get(parentCui) ?? 0) + 1);
  }
  return Array.from(countByParent.entries()).map(([parentCui, count]) => ({ parentCui, count }));
}

/**
 * The mirror image of computeClusterBadges: that function returns collapsed-parent
 * "+N" badges for parents NOT in expandedClusters; this returns persistent "−"
 * collapse-affordance badges for parents that ARE expanded and still have layer2
 * children. Kept as a sibling function (not a branch inside computeClusterBadges)
 * so neither function's tested contract has to change to support the other's case --
 * see graphClustering.test.ts's disjointness test for why the two never overlap.
 */
export function computeCollapseBadges(
  expandedClusters: Set<string>,
  parentMap: Map<string, string>,
  layer1ConnectedCuis: Set<string>,
): ClusterBadge[] {
  const countByParent = new Map<string, number>();
  for (const parentCui of parentMap.values()) {
    countByParent.set(parentCui, (countByParent.get(parentCui) ?? 0) + 1);
  }
  return Array.from(expandedClusters)
    .filter((parentCui) => layer1ConnectedCuis.has(parentCui) && countByParent.has(parentCui))
    .map((parentCui) => ({ parentCui, count: countByParent.get(parentCui)! }));
}

export function computeVisibleLayer2(
  layer2Nodes: DiagnosisSubgraphNode[],
  layer2Edges: DiagnosisSubgraphEdge[],
  expandedClusters: Set<string>,
  layer1ConnectedCuis: Set<string>,
  enabledRelationshipTypes: Set<string>,
): { nodes: DiagnosisSubgraphNode[]; edges: DiagnosisSubgraphEdge[] } {
  const edges = layer2Edges.filter(
    (e) =>
      expandedClusters.has(e.source_cui) &&
      layer1ConnectedCuis.has(e.source_cui) &&
      enabledRelationshipTypes.has(e.relationship_type),
  );
  const visibleCuis = new Set(edges.map((e) => e.target_cui));
  const nodes = layer2Nodes.filter((n) => visibleCuis.has(n.cui));
  return { nodes, edges };
}

/**
 * Radius from a node's own positioning hub (the diagnosis for layer1 nodes and
 * badges representing layer1-level groups; the relevant parent for layer2 nodes
 * and badges representing layer2-level groups) -- paired with createSectorForce's
 * angle assignment in DiagnosisGraph.tsx to give every node a full, deterministic
 * 2D target rather than distance alone.
 */
export function computeSectorRadius(layer: 1 | 2, innerRing: number, outerRingDelta: number): number {
  return layer === 1 ? innerRing : outerRingDelta;
}

export interface Sectorable {
  id: string;
  sectorHubId?: string;
}

export interface SectorWedge {
  /** The node's own angle -- its wedge's midpoint. */
  angle: number;
  wedgeStart: number;
  wedgeWidth: number;
}

/**
 * Divides an angular range (the full circle by default) among `ids` proportional
 * to each one's weight (default 1, i.e. an even split) -- a node that itself
 * hosts a busy expanded subtree can be given a wider wedge than a childless
 * sibling, so a hub's own
 * angular footprint scales with how much it needs to fan its children into
 * later (see computeSectorTargets). Sorting by id keeps assignment deterministic
 * across renders regardless of the construction order of the node list passed
 * in (a fresh array every time graphData recomputes). With every weight equal,
 * this is an exact even split: sibling i of N sits at angle
 * `((i + 0.5) / N) * 2π`, where the "+0.5" centers each node in its slot.
 */
export function assignSectorWedges(
  ids: string[],
  weights: Map<string, number> = new Map(),
  rangeStart: number = 0,
  rangeWidth: number = 2 * Math.PI,
): Map<string, SectorWedge> {
  const sorted = [...ids].sort();
  const totalWeight = sorted.reduce((sum, id) => sum + (weights.get(id) ?? 1), 0);
  const result = new Map<string, SectorWedge>();
  let cursor = rangeStart;
  for (const id of sorted) {
    const weight = weights.get(id) ?? 1;
    const wedgeWidth = totalWeight > 0 ? (weight / totalWeight) * rangeWidth : 0;
    result.set(id, { angle: cursor + wedgeWidth / 2, wedgeStart: cursor, wedgeWidth });
    cursor += wedgeWidth;
  }
  return result;
}

/** The (dx, dy) offset from a hub's center at the given angle and radius. */
export function computeAngleOffset(angle: number, radius: number): { dx: number; dy: number } {
  return { dx: radius * Math.cos(angle), dy: radius * Math.sin(angle) };
}

interface SectorableWithLayer extends Sectorable {
  layer: 1 | 2;
}

/**
 * The full two-level sector layout: every layer1 node's own wedge is sized by
 * how much its own visible subtree needs (1 for itself, plus one per child
 * currently clustered around it), so a busy expanded parent gets more angular
 * room than a childless sibling -- avoiding the crowding/overlap that a flat,
 * evenly-divided circle produces once expanded parents' own children clouds
 * grow wider than the sliver of angle their parent happens to occupy. Layer1's
 * own ring radius is one shared value (computeDynamicRingRadius against the
 * NARROWEST wedge among all layer1 siblings) so layer1 nodes still visually
 * sit on one ring, just spaced unevenly around it; each layer1 parent's own
 * children are then fanned out ONLY within that parent's own wedge (not the
 * full circle) at a radius that grows with the parent's own child count AND
 * shrinks-forces-growth as that wedge narrows -- so one hub's children can
 * never land inside a neighboring hub's slice, however many nodes either has.
 * With no clusters expanded, every weight is 1 and layer1 nodes are spread
 * evenly around the full circle on a single ring.
 */
export function computeSectorTargets(
  nodes: SectorableWithLayer[],
  innerRing: number,
  outerRingDelta: number,
  minArcSpacing: number,
): Map<string, { angle: number; radius: number }> {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const diagnosisId = nodes.find((n) => !n.sectorHubId)?.id;

  const childrenByHub = new Map<string, string[]>();
  for (const n of nodes) {
    if (!n.sectorHubId) continue;
    const ids = childrenByHub.get(n.sectorHubId) ?? [];
    ids.push(n.id);
    childrenByHub.set(n.sectorHubId, ids);
  }

  const topLevelIds = diagnosisId ? (childrenByHub.get(diagnosisId) ?? []) : [];
  const topWeights = new Map<string, number>();
  for (const id of topLevelIds) topWeights.set(id, 1 + (childrenByHub.get(id)?.length ?? 0));
  const topWedges = assignSectorWedges(topLevelIds, topWeights);

  const topWidths = [...topWedges.values()].map((w) => w.wedgeWidth);
  const minTopWidth = topWidths.length > 0 ? Math.min(...topWidths) : 2 * Math.PI;
  const layer1Radius = computeDynamicRingRadius(innerRing, 1, minArcSpacing, minTopWidth);

  const result = new Map<string, { angle: number; radius: number }>();
  for (const id of topLevelIds) {
    const wedge = topWedges.get(id);
    if (wedge) result.set(id, { angle: wedge.angle, radius: layer1Radius });
  }

  for (const [hubId, childIds] of childrenByHub) {
    if (hubId === diagnosisId) continue;
    const parentWedge = topWedges.get(hubId);
    const rangeStart = parentWedge?.wedgeStart ?? 0;
    const rangeWidth = parentWedge?.wedgeWidth ?? 2 * Math.PI;
    const childWedges = assignSectorWedges(childIds, new Map(), rangeStart, rangeWidth);
    for (const childId of childIds) {
      const wedge = childWedges.get(childId);
      const child = byId.get(childId);
      if (!wedge || !child) continue;
      const baseRadius = computeSectorRadius(child.layer, innerRing, outerRingDelta);
      const radius = computeDynamicRingRadius(baseRadius, childIds.length, minArcSpacing, rangeWidth);
      result.set(childId, { angle: wedge.angle, radius });
    }
  }

  return result;
}

/** Below-this-many-total-children threshold for computeTypeGroups' passthrough
 * case, and (per-type) the minimum children a type needs to earn its own badge
 * instead of passing through flat. */
export const TYPE_GROUP_THRESHOLD = 6;

export interface TypeGroupBadge {
  hubCui: string;
  relationshipType: string;
  count: number;
  isExpanded: boolean;
}

/** Composite key for expandedTypeGroups membership -- one hub can have several
 * independently expandable type-groups, so the key must name both. */
export function typeGroupKey(hubCui: string, relationshipType: string): string {
  return `${hubCui}::${relationshipType}`;
}

/**
 * A second, orthogonal grouping axis alongside computeClusterBadges/computeCollapseBadges:
 * once a hub's visible children exceed `threshold`, partition them by relationship
 * type instead of showing them all flat. At or below the threshold, every child is
 * shown flat. childEdges must already be visibility-filtered by the caller
 * (e.g. only currently-enabled relationship types, only an already-expanded
 * parent's own children) -- this function only decides whether/how to group
 * what's already eligible to show.
 */
export function computeTypeGroups(
  hubCui: string,
  childEdges: { childCui: string; type: string }[],
  expandedTypeGroups: Set<string>,
  threshold: number = TYPE_GROUP_THRESHOLD,
): { visibleChildCuis: string[]; badges: TypeGroupBadge[] } {
  const typeByChild = new Map<string, string>(); // first-edge-wins per child, mirrors resolveLayer2ParentMap
  for (const e of childEdges) {
    if (!typeByChild.has(e.childCui)) typeByChild.set(e.childCui, e.type);
  }
  if (typeByChild.size <= threshold) {
    return { visibleChildCuis: Array.from(typeByChild.keys()), badges: [] };
  }
  const childrenByType = new Map<string, string[]>();
  for (const [childCui, type] of typeByChild) {
    const list = childrenByType.get(type) ?? [];
    list.push(childCui);
    childrenByType.set(type, list);
  }
  const visibleChildCuis: string[] = [];
  const badges: TypeGroupBadge[] = [];
  for (const [type, cuis] of childrenByType) {
    // A type with only one child gets no badge -- a badge standing in for exactly
    // one node replaces one visible dot with one visible (wider) badge, which adds
    // UI weight without reducing anything on screen. Its lone child passes through
    // as a real node instead, same as if it had been below the overall threshold.
    if (cuis.length < 2) {
      visibleChildCuis.push(...cuis);
      continue;
    }
    const isExpanded = expandedTypeGroups.has(typeGroupKey(hubCui, type));
    badges.push({ hubCui, relationshipType: type, count: cuis.length, isExpanded });
    if (isExpanded) visibleChildCuis.push(...cuis);
  }
  return { visibleChildCuis, badges };
}

/** Groups an edge list by its source_cui -- used to compute per-parent type-groups
 * for each currently-expanded parent independently. */
export function groupEdgesBySource(edges: DiagnosisSubgraphEdge[]): Map<string, DiagnosisSubgraphEdge[]> {
  const byParent = new Map<string, DiagnosisSubgraphEdge[]>();
  for (const e of edges) {
    const list = byParent.get(e.source_cui) ?? [];
    list.push(e);
    byParent.set(e.source_cui, list);
  }
  return byParent;
}

/**
 * Grows a hub's ring radius so that `siblingCount` nodes evenly spread across a
 * `wedgeWidth`-radian arc never end up closer together than `minArcSpacing`
 * (graph units) -- without this, a fixed radius means the arc-length between
 * adjacent siblings (radius*wedgeWidth/count) keeps shrinking as count grows,
 * however evenly assignSectorWedges already spread their angles. Narrowing
 * wedgeWidth (a busy neighbor claiming more of the circle, or a parent's own
 * wedge being a small slice of the whole) demands proportionally MORE radius
 * for the same spacing -- this is what stops one hub's children from
 * spreading into a neighboring hub's slice, in addition to the
 * siblingCount-driven growth. Passing the full circle (2*pi) gives the plain
 * siblingCount-only formula. Never returns less than `baseRadius`, so small
 * sibling counts / wide wedges keep the base radius unchanged.
 */
export function computeDynamicRingRadius(
  baseRadius: number,
  siblingCount: number,
  minArcSpacing: number,
  wedgeWidth: number,
): number {
  if (siblingCount <= 0 || wedgeWidth <= 0) return baseRadius;
  const neededRadius = (siblingCount * minArcSpacing) / wedgeWidth;
  return Math.max(baseRadius, neededRadius);
}
