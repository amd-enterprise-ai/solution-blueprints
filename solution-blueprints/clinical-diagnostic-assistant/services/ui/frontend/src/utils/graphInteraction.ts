// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

/**
 * A click on the graph canvas means one of two different things depending on what
 * was hit: a synthetic cluster badge expands/collapses that parent's indirect
 * neighbors, while a real concept node opens its metadata popup. Keeping the
 * dispatch decision out of the canvas component makes it testable on its own.
 */
export function resolveNodeClickTarget(node: {
  id: string;
  isCluster?: boolean;
  clusterParentId?: string;
  isTypeGroup?: boolean;
  groupHubCui?: string;
  groupRelationshipType?: string;
}):
  | { type: "cluster"; parentCui: string }
  | { type: "typeGroup"; hubCui: string; relationshipType: string }
  | { type: "node"; cui: string } {
  if (node.isCluster && node.clusterParentId) {
    return { type: "cluster", parentCui: node.clusterParentId };
  }
  if (node.isTypeGroup && node.groupHubCui && node.groupRelationshipType) {
    return { type: "typeGroup", hubCui: node.groupHubCui, relationshipType: node.groupRelationshipType };
  }
  return { type: "node", cui: node.id };
}

/**
 * At low zoom, drawing every layer2 label at once turns the graph into an
 * unreadable smear of overlapping text. The diagnosis and its direct (layer1)
 * neighbors stay labeled at any zoom since there are few enough of them to
 * read; layer2 labels only appear once the user has zoomed in past the
 * threshold. A cluster badge never gets a text label of its own (it draws its
 * "+N"/"−" count instead) -- this check is defense-in-depth alongside the
 * early-return in DiagnosisGraph's nodeCanvasObject that never reaches the
 * label-drawing code for badges in the first place.
 */
export function shouldDrawNodeLabel(
  node: { isDiagnosis: boolean; layer: 1 | 2; isCluster?: boolean; isTypeGroup?: boolean },
  globalScale: number,
  threshold: number,
): boolean {
  if (node.isCluster || node.isTypeGroup) return false;
  if (node.isDiagnosis || node.layer === 1) return true;
  return globalScale > threshold;
}

/** Edge labels declutter the same way node labels do -- hidden until zoomed in past the threshold. */
export function shouldDrawEdgeLabel(globalScale: number, threshold: number): boolean {
  return globalScale > threshold;
}

/**
 * Find-node search: every concept whose name contains the query, case-insensitively.
 * Input order is preserved so the caller's next/prev cycling walks the same list in
 * the same order every time the query is re-evaluated. Whitespace-only queries match
 * nothing rather than everything, so clearing the box turns the highlight off.
 */
export function findMatchingCuis(nodes: { cui: string; name: string }[], query: string): string[] {
  const trimmed = query.trim().toLowerCase();
  if (!trimmed) return [];
  return nodes.filter((n) => n.name.toLowerCase().includes(trimmed)).map((n) => n.cui);
}

/** Keeps long concept names from overlapping neighboring labels on the canvas. */
export function truncateLabel(text: string, maxLen: number): string {
  if (text.length <= maxLen) return text;
  return `${text.slice(0, maxLen - 1)}…`;
}

/**
 * Which node CUIs fall inside a graph-space rectangle. Corners are order-
 * independent -- a drag can go in any direction, so x1/y1 need not be the
 * top-left corner.
 */
export function selectNodesInRect(
  nodes: { cui: string; x: number; y: number }[],
  rect: { x1: number; y1: number; x2: number; y2: number },
): string[] {
  const minX = Math.min(rect.x1, rect.x2);
  const maxX = Math.max(rect.x1, rect.x2);
  const minY = Math.min(rect.y1, rect.y2);
  const maxY = Math.max(rect.y1, rect.y2);
  return nodes
    .filter((n) => n.x >= minX && n.x <= maxX && n.y >= minY && n.y <= maxY)
    .map((n) => n.cui);
}
