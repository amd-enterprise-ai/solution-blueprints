// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { forwardRef, useEffect, useImperativeHandle, useMemo, useRef, useState } from "react";
import ForceGraph2D, { type ForceGraphMethods, type NodeObject, type LinkObject } from "react-force-graph-2d";
import styles from "./DiagnosisGraph.module.css";
import { useTheme } from "../../hooks/useTheme";
import { getRelationshipColor } from "../../utils/diagnoses";
import {
  computeClusterBadges,
  computeCollapseBadges,
  computeSectorTargets,
  computeAngleOffset,
  computeTypeGroups,
  computeVisibleLayer2,
  groupEdgesBySource,
  resolveLayer2ParentMap,
  typeGroupKey,
  type TypeGroupBadge,
} from "../../utils/graphClustering";
import {
  resolveNodeClickTarget,
  selectNodesInRect,
  shouldDrawEdgeLabel,
  shouldDrawNodeLabel,
  truncateLabel,
} from "../../utils/graphInteraction";
import type { DiagnosisSubgraph } from "../../types/api";

interface DiagnosisGraphProps {
  subgraph: DiagnosisSubgraph;
  diagnosisCui: string;
  enabledRelationshipTypes: Set<string>;
  showDirect: boolean;
  expandedClusters: Set<string>;
  /**
   * Composite `hubCui::relationshipType` keys (see graphClustering's typeGroupKey)
   * of the relationship-type groups the user has expanded. A group not in this set
   * is drawn as a single collapsed badge standing in for all its children.
   */
  expandedTypeGroups: Set<string>;
  /**
   * CUIs of nodes matching the active find-node query, computed once by the parent
   * (which owns both the query text and the graphInteraction.ts matcher) -- matching
   * nodes get a ring, non-matching ones are dimmed. Passing the resolved set rather
   * than the raw query string keeps this component from running its own separate
   * substring match, which could silently diverge from graphInteraction's
   * findMatchingCuis (e.g. by matching on node.label instead of node.name).
   * Empty or omitted means no search is active -- nothing is highlighted or dimmed.
   */
  matchingCuis?: Set<string>;
  /** Whether the rectangle-selection overlay should currently intercept pointer
   * events (vs. passing them through to the canvas underneath for normal pan/
   * zoom/click/drag). True while the toolbar's selection-mode toggle is on --
   * Shift-held is handled internally, see isShiftHeld below. */
  isSelectionModeOn: boolean;
  /** CUIs to keep visible while a focus is active; every other real (non-badge,
   * non-diagnosis) node and any link touching a non-focused, non-exempt endpoint
   * is hidden entirely (not dimmed) via ForceGraph2D's nodeVisibility/linkVisibility
   * accessors -- so a hidden node is also unclickable and undraggable, and the graph
   * data itself is never touched (no rescatter). Empty/undefined means no focus is
   * active -- nothing is hidden, mirroring matchingCuis's convention. */
  focusedCuis?: Set<string>;
  /**
   * Manually-dragged node positions, keyed by CUI. Owned by useGraphPanelState
   * rather than by this component: the docked<->fullscreen shell swap unmounts and
   * remounts DiagnosisGraph, so a ref local to it would silently drop every pin on
   * each toggle. A ref (not state) so a drag never re-renders on every frame --
   * onNodeDragEnd mutates it directly, and the graphData memo reads it (via
   * applyPin) only when it happens to recompute for some OTHER reason.
   */
  pinnedPositions: React.MutableRefObject<Map<string, { x: number; y: number }>>;
  /** Reports the result of a completed rectangle selection (CUIs of real nodes
   * found inside the drawn box). Called with an empty set if the drag produced
   * no matches. */
  onSelectionChange: (cuis: Set<string>) => void;
  onNodeClick?: (cui: string) => void;
  onToggleCluster: (parentCui: string) => void;
  /** Single relationship-type group expand/collapse, driven by a badge click inside the graph. */
  onToggleTypeGroup: (hubCui: string, relationshipType: string) => void;
  /**
   * Forwarded straight to ForceGraph2D. The parent uses it to learn when the
   * simulation has given a just-revealed node real coordinates to center on, and
   * to keep the camera glued to that node while the layout is still moving it.
   */
  onEngineTick?: () => void;
  /**
   * Forwarded straight to ForceGraph2D. Fires once per cooldown, when the
   * simulation stops ticking -- the parent's signal that positions are final.
   */
  onEngineStop?: () => void;
}

/** Options for {@link DiagnosisGraphHandle.centerOnNode}. */
export interface CenterOnNodeOptions {
  /**
   * Animate the pan (default true). Pass false while TRACKING a node the
   * simulation is still moving: an animated pan leaves a tween running that
   * would keep overwriting the camera with interpolated values toward an
   * already-stale target on every subsequent tick.
   */
  animatePan?: boolean;
  /**
   * Also animate the zoom to the match zoom level (default true). Pass false on
   * every tick after the first of a tracking sequence -- re-issuing the zoom
   * would restart its tween each tick, so it would never actually arrive.
   */
  zoom?: boolean;
}

/** The imperative surface DiagnosisGraph exposes to its parent via `ref`. */
export interface DiagnosisGraphHandle {
  /**
   * Move the camera onto a concept. Returns the node's live simulation position,
   * or null (having done nothing) when that CUI isn't currently in the rendered
   * graph, or is there but has no simulation-assigned position yet -- which is
   * exactly the state a node revealed by a just-expanded cluster is in, so
   * callers can retry on the next engine tick instead of guessing at a timeout.
   * The returned position lets a caller tell a still-moving node from a settled
   * one without reaching into the simulation itself.
   */
  centerOnNode: (cui: string, options?: CenterOnNodeOptions) => { x: number; y: number } | null;
  /** Clears every manually-dragged pin and lets the layout re-settle from scratch. */
  resetPositions: () => void;
}

interface GraphNode {
  id: string;
  label: string;
  isDiagnosis: boolean;
  layer: 1 | 2;
  /** true for a synthetic "+N"/"−" badge node, not a real KG concept. */
  isCluster?: boolean;
  /** The layer1 node this badge, or this layer2 node, is positioned around. */
  clusterParentId?: string;
  /** How many collapsed layer2 children this badge stands for. */
  clusterCount?: number;
  /** true for a synthetic relationship-type group badge, not a real KG concept. */
  isTypeGroup?: boolean;
  /** The hub (diagnosis CUI, or a parent's CUI) this type-group belongs to. */
  groupHubCui?: string;
  /** Which relationship type this group represents. */
  groupRelationshipType?: string;
  /** How many children (of this type, under this hub) this group stands for. */
  groupCount?: number;
  /**
   * The CUI of the node this one is positioned relative to -- the diagnosis for
   * layer1 nodes and badges representing a layer1-level group, or a parent's CUI
   * for that parent's layer2 nodes and badges. Undefined only for the diagnosis
   * itself, which createSectorForce leaves untouched (it stays at the origin via
   * force-graph's own default center force).
   */
  sectorHubId?: string;
}

/**
 * The x/y/vx/vy the force simulation writes onto our node objects in place.
 * `GraphNode` deliberately doesn't declare them -- they're simulation output,
 * not something this component constructs.
 */
type SimNode = GraphNode & {
  x?: number;
  y?: number;
  vx?: number;
  vy?: number;
  fx?: number;
  fy?: number;
};

interface GraphLink {
  source: string;
  target: string;
  label: string;
  layer: 1 | 2;
}

/** Ring geometry, as a fraction of the smaller container dimension. */
const INNER_RING_FACTOR = 0.28;
const OUTER_RING_DELTA_FACTOR = 0.18;
/** Minimum graph-unit gap between adjacent siblings on the same ring. */
const MIN_ARC_SPACING = 40;
/** Per-tick pull strength toward each node's assigned sector target. */
const RADIAL_STRENGTH = 0.6;
/** Short/strong link so a badge stays pinned beside its parent. */
const CLUSTER_LINK_DISTANCE = 20;
/** d3-force's own forceLink default, restated so real KG edges keep d3's default spacing. */
const DEFAULT_LINK_DISTANCE = 30;
/** Below this zoom level, layer2 node labels and all edge labels are hidden to avoid clutter. */
const LABEL_ZOOM_THRESHOLD = 1.5;
/** Longest label drawn on the canvas before it's truncated with an ellipsis. */
const NODE_LABEL_MAX_LEN = 20;
/** How faded a node that doesn't match the active search is drawn. */
const SEARCH_DIM_ALPHA = 0.35;
/** Camera animation duration (ms) for centerAt/zoom when jumping to a search match. */
const CENTER_ANIMATION_MS = 400;
/** Zoom level the camera settles at once it has arrived at a search match. */
const CENTER_ZOOM = 3;

/**
 * Badge links (cluster badges and relationship-type group badges alike) are the only
 * links built with an empty relationship type -- real KG edges always name one -- so an
 * empty label is a reliable marker without carrying a separate boolean field through the
 * library's own link objects. Both kinds want the same short/strong distance, keeping a
 * badge pinned beside the hub it stands for, so one predicate covers both.
 */
function isClusterLink(link: LinkObject<GraphNode, GraphLink>): boolean {
  return (link as GraphLink).label === "";
}

/**
 * Nodes focus mode never hides: badges (which stand in for collapsed children and
 * would otherwise leave an expanded hub looking childless) and the diagnosis itself,
 * so an isolated selection far from the root doesn't read as a disconnected,
 * context-less cluster.
 */
function isFocusExempt(node: NodeObject<GraphNode>): boolean {
  return Boolean(node.isDiagnosis || node.isCluster || node.isTypeGroup);
}

/**
 * Whether a link exists at all while a focus is active -- both endpoints must be
 * either exempt or in the focused set, mirroring nodeVisibility's own per-node rule
 * so a link can never outlive the node it points at. Fed straight to ForceGraph2D's
 * `linkVisibility` accessor, which suppresses the line, its arrowhead and its label
 * together (a `linkCanvasObject` early return could only ever suppress the label:
 * linkCanvasObjectMode is "after", so the library has already drawn the line by then).
 *
 * An unresolved (still-string) endpoint means the simulation hasn't linked yet;
 * treat that frame as visible rather than blink the whole graph out.
 */
function isLinkVisibleUnderFocus(
  link: LinkObject<GraphNode, GraphLink>,
  focusedCuis: Set<string> | undefined,
): boolean {
  if ((focusedCuis?.size ?? 0) === 0) return true;
  const start = link.source as unknown as NodeObject<GraphNode> | string;
  const end = link.target as unknown as NodeObject<GraphNode> | string;
  if (typeof start !== "object" || typeof end !== "object") return true;
  const endpointOk = (n: NodeObject<GraphNode>): boolean =>
    isFocusExempt(n) || Boolean(focusedCuis?.has(n.id as unknown as string));
  return endpointOk(start) && endpointOk(end);
}

/**
 * Seeds a node's initial position from a prior manual drag, if one exists for its
 * CUI. Setting BOTH x/y (the initial value, avoiding a one-frame flash at the
 * wrong seed position) AND fx/fy (the actual pin, respected by d3's own tick loop)
 * is what makes a drag survive a graphData rebuild -- without this, a fresh node
 * object built by the memo below would have no memory of where the user put it.
 */
function applyPin<T extends { id: string }>(
  node: T,
  pins: Map<string, { x: number; y: number }>,
): T & { x?: number; y?: number; fx?: number; fy?: number } {
  const pin = pins.get(node.id);
  return pin ? { ...node, x: pin.x, y: pin.y, fx: pin.x, fy: pin.y } : node;
}

/**
 * The relationship-type palette (getRelationshipColor) was designed as a categorical
 * accent palette, not a background one -- some of its colors (bright yellow, mid
 * gray) are too light for a near-white dark-theme text color to stay legible on top
 * of. Standard relative-luminance formula on the fill's RGB; above the threshold the
 * fill reads as "light" and gets a dark label instead of the caller's fallback.
 */
function pickContrastingTextColor(hexColor: string, fallback: string): string {
  const hex = hexColor.replace("#", "");
  if (hex.length !== 6) return fallback;
  const r = parseInt(hex.slice(0, 2), 16);
  const g = parseInt(hex.slice(2, 4), 16);
  const b = parseInt(hex.slice(4, 6), 16);
  const luminance = 0.299 * r + 0.587 * g + 0.114 * b;
  return luminance > 150 ? "#1a1a1a" : fallback;
}

/**
 * The label text and rounded-rect box geometry for a type-group badge, shared
 * between nodeCanvasObject (visible paint) and nodePointerAreaPaint (click hit-area)
 * so the two can never drift apart -- the hit area has to match what's actually
 * drawn, not be recomputed separately and risk disagreeing with it.
 */
function computeTypeGroupBadgeGeometry(
  node: NodeObject<GraphNode>,
  ctx: CanvasRenderingContext2D,
  globalScale: number,
  expandedTypeGroups: Set<string>,
): { label: string; x: number; y: number; boxWidth: number; boxHeight: number; cornerRadius: number } {
  const isExpanded =
    node.groupHubCui !== undefined &&
    node.groupRelationshipType !== undefined &&
    expandedTypeGroups.has(typeGroupKey(node.groupHubCui, node.groupRelationshipType));
  const label = isExpanded
    ? `${node.groupRelationshipType} −`
    : `${node.groupRelationshipType} ×${node.groupCount ?? 0}`;
  const fontSize = 11 / globalScale;
  ctx.font = `${fontSize}px sans-serif`;
  const textWidth = ctx.measureText(label).width;
  const paddingX = 6 / globalScale;
  const paddingY = 4 / globalScale;
  const boxWidth = textWidth + paddingX * 2;
  const boxHeight = fontSize + paddingY * 2;
  const x = (node.x ?? 0) - boxWidth / 2;
  const y = (node.y ?? 0) - boxHeight / 2;
  const cornerRadius = 4 / globalScale;
  return { label, x, y, boxWidth, boxHeight, cornerRadius };
}

/**
 * Assigns every non-diagnosis node a deterministic (angle, radius) target relative
 * to its own positioning hub, and pulls toward it every tick. d3's built-in
 * `forceRadial` doesn't fit: it constrains distance only (never an ANGLE, so
 * siblings can settle colinear or stacked on one side of their hub), and it can't
 * take a per-node centre at all, since d3-force v3's radial.js does `x = +_` on its
 * centre setters.
 *
 * The per-tick velocity increment below is d3's own positioning-force form,
 * `node.vx += (targetX - node.x) * strength * alpha` (see d3-force/src/x.js),
 * applied to a full 2D target. It has to be recomputed every tick rather
 * than baked in once because a hub (an expanded layer1 parent) is itself being moved
 * by the simulation, so its children's targets move with it.
 *
 * Angle AND radius both come from `computeSectorTargets`, which allocates each
 * layer1 node its own angular WEDGE sized by how much its own visible subtree
 * needs, and fans a parent's children out only within that parent's own wedge --
 * not the full circle. A flat, evenly-divided circle would let one busy expanded
 * parent's growing children-radius bleed into a neighboring parent's territory
 * even though each parent's own children were internally well-spaced; wedge
 * allocation makes that structurally impossible,
 * however many nodes either hub has.
 */
function createSectorForce(
  getNodes: () => SimNode[],
  innerRing: number,
  outerRingDelta: number,
  minArcSpacing: number,
  strength: number,
) {
  return (alpha: number) => {
    const nodes = getNodes();
    const byId = new Map(nodes.map((n) => [n.id, n]));
    const targets = computeSectorTargets(nodes, innerRing, outerRingDelta, minArcSpacing);
    for (const node of nodes) {
      // A manually-dragged-and-pinned node must not be pulled back toward
      // its computed sector target -- d3's own tick loop already gives fx/fy
      // absolute priority over any force's velocity, so skipping here is purely to
      // avoid wasted computation, not for positional correctness.
      if (node.fx !== undefined && node.fy !== undefined) continue;
      // The diagnosis has no sectorHubId -- nothing positions it, it stays at
      // the origin via force-graph's own default center force.
      if (!node.sectorHubId) continue;
      const hub = byId.get(node.sectorHubId);
      // A freshly revealed node's hub can lack coordinates for a frame or two
      // before the simulation settles; skipping it beats feeding NaN into vx/vy.
      if (!hub || hub.x === undefined || hub.y === undefined) continue;
      const target = targets.get(node.id);
      if (!target) continue;
      const { dx, dy } = computeAngleOffset(target.angle, target.radius);
      const targetX = hub.x + dx;
      const targetY = hub.y + dy;
      const nodeX = node.x ?? hub.x;
      const nodeY = node.y ?? hub.y;
      node.vx = (node.vx ?? 0) + (targetX - nodeX) * strength * alpha;
      node.vy = (node.vy ?? 0) + (targetY - nodeY) * strength * alpha;
    }
  };
}

// react-force-graph-2d renders to <canvas>, which can't inherit CSS custom properties
// the way DOM elements do -- read the actual resolved theme colors once so the graph
// stays consistent with the app's theme instead of hardcoding colors that might clash.
function readThemeColors() {
  const style = getComputedStyle(document.documentElement);
  const read = (name: string, fallback: string) => style.getPropertyValue(name).trim() || fallback;
  return {
    text: read("--text", "#e6e6e6"),
    border: read("--border", "#3a3a3a"),
    diagnosis: read("--green", "#12b76a"),
    layer1: read("--amber", "#f79009"),
    layer2: read("--purple", "#a78bfa"),
  };
}

export const DiagnosisGraph = forwardRef<DiagnosisGraphHandle, DiagnosisGraphProps>(function DiagnosisGraph(
  {
    subgraph,
    diagnosisCui,
    enabledRelationshipTypes,
    showDirect,
    expandedClusters,
    expandedTypeGroups,
    matchingCuis,
    isSelectionModeOn,
    focusedCuis,
    pinnedPositions,
    onSelectionChange,
    onNodeClick,
    onToggleCluster,
    onToggleTypeGroup,
    onEngineTick,
    onEngineStop,
  }: DiagnosisGraphProps,
  ref,
) {
  const containerRef = useRef<HTMLDivElement>(null);
  const fgRef = useRef<ForceGraphMethods<GraphNode, GraphLink> | undefined>(undefined);
  // The force accessors below run per tick, long after the render that registered
  // them -- they must read the CURRENT node list (a new array every render, growing
  // as clusters expand), not the one captured when the force was first installed.
  const nodesRef = useRef<SimNode[]>([]);
  const [width, setWidth] = useState(0);
  const [height, setHeight] = useState(0);
  // Rectangle-selection overlay state. Shift-held is a second, transient way to
  // arm the overlay without leaving the toolbar toggle on; drag start/current are
  // in overlay-local pixels (see the overlay's own pointer handlers).
  const [isShiftHeld, setIsShiftHeld] = useState(false);
  const [dragStart, setDragStart] = useState<{ x: number; y: number } | null>(null);
  const [dragCurrent, setDragCurrent] = useState<{ x: number; y: number } | null>(null);

  // Shared teardown for every way a rectangle drag can end. Only onPointerUp's
  // success path reports a selection; the cancellation paths (pointercancel from a
  // touch-cancel, lostpointercapture from any browser-initiated capture loss) just
  // drop the marquee, which would otherwise be stranded on screen with no way out.
  const endDrag = () => {
    setDragStart(null);
    setDragCurrent(null);
  };

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Shift") setIsShiftHeld(true);
    };
    const onKeyUp = (e: KeyboardEvent) => {
      if (e.key === "Shift") setIsShiftHeld(false);
    };
    // Alt-tabbing away while Shift is held means the keyup never reaches us, which
    // would leave the overlay armed indefinitely -- swallowing every pointer event
    // (pan, zoom, node click) with no obvious way for the user to recover.
    const onBlur = () => setIsShiftHeld(false);
    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("keyup", onKeyUp);
    window.addEventListener("blur", onBlur);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("keyup", onKeyUp);
      window.removeEventListener("blur", onBlur);
    };
  }, []);
  // The canvas can't react to CSS variable changes on its own -- re-reading
  // colors is keyed on `theme` (not just called every render) so the graph
  // actually repaints when the user toggles light/dark, not just whenever
  // some unrelated prop happens to re-render this component.
  const { theme } = useTheme();
  // `theme` isn't referenced inside readThemeColors() itself, but its return
  // value depends on the `data-theme` DOM attribute that `theme` drives (see
  // useTheme.tsx) -- a dependency the linter can't see through getComputedStyle.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const colors = useMemo(() => readThemeColors(), [theme]);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const observer = new ResizeObserver((entries) => {
      const entry = entries[0];
      if (entry) {
        setWidth(entry.contentRect.width);
        setHeight(entry.contentRect.height);
      }
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  // Memoized on exactly the inputs that change what's IN the graph. react-kapsule
  // re-sets ForceGraph2D's `graphData` whenever the object identity changes (it
  // diffs props by reference), and force-graph's own graphData handler pauses the
  // simulation and re-runs d3's node initialization -- brand-new node objects have
  // no x/y, so the whole layout is thrown away and rebuilt. Without this memo,
  // every keystroke in the find-node box (which only changes how nodes are
  // PAINTED) would visibly scatter and re-settle the graph.
  const graphData = useMemo(() => {
    const allLayer1Links: GraphLink[] = subgraph.layer1_edges.map(
      (e): GraphLink => ({ source: e.source_cui, target: e.target_cui, label: e.relationship_type, layer: 1 }),
    );

    // A node stays visible if it's the diagnosis itself, or has at least one edge
    // whose relationship type is still enabled AND whose layer is currently shown --
    // hidden only when ALL its edges become hidden (not "hidden if ANY edge is
    // hidden"). Layer-1 edges depend only on showDirect + the type filter.
    const visibleLayer1Links = showDirect ? allLayer1Links.filter((l) => enabledRelationshipTypes.has(l.label)) : [];

    // Relationship-type grouping for direct nodes: below threshold, every direct
    // node passing the filters above stays visible; above it, only nodes whose
    // type is currently expanded are.
    const directChildEdges = visibleLayer1Links
      .filter((l) => l.source === diagnosisCui)
      .map((l) => ({ childCui: l.target, type: l.label }));
    const directGroups = computeTypeGroups(diagnosisCui, directChildEdges, expandedTypeGroups);
    const visibleDirectCuis = new Set(directGroups.visibleChildCuis);

    // Every downstream computation (layer1ConnectedCuis, indirect-node visibility,
    // the rendered links) uses this grouped-aware link set, not the raw one above --
    // a layer1 node hidden behind a type-group badge must not still have its edge
    // to the diagnosis drawn, and computeVisibleLayer2's existing
    // layer1ConnectedCuis-based gating must treat it as NOT connected either, so
    // its own indirect children stay hidden along with it.
    const groupedLayer1Links = visibleLayer1Links.filter((l) => visibleDirectCuis.has(l.target));

    const layer1ConnectedCuis = new Set<string>();
    groupedLayer1Links.forEach((l) => {
      layer1ConnectedCuis.add(l.source);
      layer1ConnectedCuis.add(l.target);
    });

    // Indirect neighbors are collapsed behind a per-parent badge by default; only an
    // expanded parent contributes real layer2 nodes/edges. Both rules ("the parent
    // must itself still be visible", "the edge's type must still be enabled") live
    // inside computeVisibleLayer2.
    const parentMap = resolveLayer2ParentMap(subgraph.layer2_edges);
    const clusterBadges = computeClusterBadges(layer1ConnectedCuis, subgraph.layer2_edges, parentMap, expandedClusters);
    // computeClusterBadges deliberately excludes already-expanded parents (the
    // bulk expand-all depends on that exclusion to compute the full eligible set) -- so the
    // persistent "-" collapse control is synthesized separately by its
    // mirror-image function, computeCollapseBadges, for exactly the parents computeClusterBadges
    // leaves out. clusterBadges (collapsed parents) and collapseBadges (expanded parents) are
    // disjoint by construction -- a parentCui can't be in and not in expandedClusters at once --
    // so there's no id collision risk between the two lists below (see graphClustering.test.ts's
    // disjointness test for the property this depends on).
    const collapseBadges = computeCollapseBadges(expandedClusters, parentMap, layer1ConnectedCuis);
    const allBadges = [...clusterBadges, ...collapseBadges];
    const { nodes: visibleLayer2Nodes, edges: visibleLayer2Edges } = computeVisibleLayer2(
      subgraph.layer2_nodes,
      subgraph.layer2_edges,
      expandedClusters,
      layer1ConnectedCuis,
      enabledRelationshipTypes,
    );

    // Relationship-type grouping for each currently-expanded parent's own
    // children, independently -- a busy parent's children group by type the same
    // way the diagnosis's direct children do, above the same threshold. A
    // below-threshold parent's children all come back in visibleChildCuis
    // unchanged (computeTypeGroups' passthrough case), so this loop also
    // correctly handles parents that never need grouping at all.
    const edgesByParent = groupEdgesBySource(visibleLayer2Edges);
    const indirectTypeBadges: TypeGroupBadge[] = [];
    const visibleIndirectCuis = new Set<string>();
    // Tracks visibility per (parentCui, childCui) PAIR, not just per child -- a
    // layer2 child can be visible via one parent (e.g. that parent is below
    // threshold) while a DIFFERENT parent still has it collapsed behind its own
    // type-group badge. visibleIndirectCuis (the union across all parents) is
    // right for NODE visibility -- the node just needs to show via any parent --
    // but the EDGE from a specific parent must only be drawn if THAT parent's own
    // grouping says this child is showing.
    const visibleIndirectPairs = new Set<string>();
    for (const [parentCui, edges] of edgesByParent) {
      const childEdges = edges.map((e) => ({ childCui: e.target_cui, type: e.relationship_type }));
      const groups = computeTypeGroups(parentCui, childEdges, expandedTypeGroups);
      indirectTypeBadges.push(...groups.badges);
      groups.visibleChildCuis.forEach((cui) => {
        visibleIndirectCuis.add(cui);
        visibleIndirectPairs.add(`${parentCui}::${cui}`);
      });
    }
    const groupedLayer2Edges = visibleLayer2Edges.filter((e) =>
      visibleIndirectPairs.has(`${e.source_cui}::${e.target_cui}`),
    );
    const groupedLayer2Links: GraphLink[] = groupedLayer2Edges.map(
      (e): GraphLink => ({ source: e.source_cui, target: e.target_cui, label: e.relationship_type, layer: 2 }),
    );

    // Cluster badges get their own short/strong link to their parent so they stay
    // visually anchored beside it (see the link-distance override below); type-group
    // badges get the same treatment relative to THEIR hub (the diagnosis, or a parent).
    const clusterLinks: GraphLink[] = allBadges.map(
      (b): GraphLink => ({ source: b.parentCui, target: `cluster:${b.parentCui}`, label: "", layer: 2 }),
    );
    const allTypeBadges = [...directGroups.badges, ...indirectTypeBadges];
    const typeGroupLinks: GraphLink[] = allTypeBadges.map(
      (b): GraphLink => ({
        source: b.hubCui,
        target: typeGroupKey(b.hubCui, b.relationshipType),
        label: "",
        layer: b.hubCui === diagnosisCui ? 1 : 2,
      }),
    );

    const visibleLinks = [...groupedLayer1Links, ...groupedLayer2Links, ...clusterLinks, ...typeGroupLinks];

    const connectedCuis = new Set<string>();
    visibleLinks.forEach((l) => {
      connectedCuis.add(l.source);
      connectedCuis.add(l.target);
    });

    const allNodes: GraphNode[] = [
      ...subgraph.layer1_nodes
        .filter((n) => n.cui === diagnosisCui || visibleDirectCuis.has(n.cui))
        .map(
          (n): GraphNode => ({
            id: n.cui,
            label: n.name,
            isDiagnosis: n.cui === diagnosisCui,
            layer: 1,
            sectorHubId: n.cui === diagnosisCui ? undefined : diagnosisCui,
          }),
        ),
      ...visibleLayer2Nodes
        .filter((n) => visibleIndirectCuis.has(n.cui))
        .map(
          (n): GraphNode => ({
            id: n.cui,
            label: n.name,
            isDiagnosis: false,
            layer: 2,
            clusterParentId: parentMap.get(n.cui),
            sectorHubId: parentMap.get(n.cui),
          }),
        ),
      ...allBadges.map(
        (b): GraphNode => ({
          id: `cluster:${b.parentCui}`,
          label: "",
          isDiagnosis: false,
          layer: 2,
          isCluster: true,
          clusterParentId: b.parentCui,
          clusterCount: b.count,
          sectorHubId: b.parentCui,
        }),
      ),
      ...allTypeBadges.map(
        (b): GraphNode => ({
          id: typeGroupKey(b.hubCui, b.relationshipType),
          label: "",
          isDiagnosis: false,
          layer: b.hubCui === diagnosisCui ? 1 : 2,
          isTypeGroup: true,
          groupHubCui: b.hubCui,
          groupRelationshipType: b.relationshipType,
          groupCount: b.count,
          sectorHubId: b.hubCui,
        }),
      ),
    ];
    const pinnedNodes = allNodes.map((n) => applyPin(n, pinnedPositions.current));
    const visibleNodes = pinnedNodes.filter((n) => n.isDiagnosis || connectedCuis.has(n.id));

    return { nodes: visibleNodes, links: visibleLinks };
    // pinnedPositions is a ref (stable identity, owned by useGraphPanelState) -- it's
    // listed only to satisfy exhaustive-deps, and never actually changes identity, so
    // it can't cause the rescatter this memo exists to prevent.
  }, [
    subgraph,
    diagnosisCui,
    enabledRelationshipTypes,
    showDirect,
    expandedClusters,
    expandedTypeGroups,
    pinnedPositions,
  ]);

  // Computed once per render rather than re-derived per node per frame inside
  // nodeCanvasObject. An empty/undefined set means no search is active.
  const isSearchActive = (matchingCuis?.size ?? 0) > 0;

  // No dependency array on purpose: `graphData.nodes` is a fresh array whenever the
  // memo above recomputes, and the forces registered below need the latest one
  // (including nodes revealed by a cluster that was expanded after the forces were
  // installed).
  useEffect(() => {
    nodesRef.current = graphData.nodes;
  });

  // Camera control lives behind an imperative handle rather than a prop because
  // "jump to this node" is an event, not a state the graph should keep re-applying
  // on every render. Every dep here is a ref of stable identity, and each is read
  // at call time, so the handle is created once and never goes stale.
  useImperativeHandle(
    ref,
    (): DiagnosisGraphHandle => ({
      centerOnNode: (cui: string, options?: CenterOnNodeOptions) => {
        const fg = fgRef.current;
        if (!fg) return null;
        const node = nodesRef.current.find((n) => n.id === cui);
        if (!node || node.x === undefined || node.y === undefined) return null;
        // Per react-force-graph-2d@1.29.1's
        // dist/react-force-graph-2d.d.ts: centerAt(x?, y?, durationMs?) and
        // zoom(scale, durationMs?) are both on ForceGraphMethods. A falsy
        // duration is force-graph's own documented "apply immediately, no tween"
        // path (force-graph.mjs centerAt/zoom), which is what makes per-tick
        // tracking possible without stacking tweens.
        fg.centerAt(node.x, node.y, options?.animatePan === false ? 0 : CENTER_ANIMATION_MS);
        if (options?.zoom !== false) fg.zoom(CENTER_ZOOM, CENTER_ANIMATION_MS);
        return { x: node.x, y: node.y };
      },
      resetPositions: () => {
        pinnedPositions.current.clear();
        for (const node of nodesRef.current) {
          node.fx = undefined;
          node.fy = undefined;
        }
        fgRef.current?.d3ReheatSimulation();
      },
    }),
    [pinnedPositions],
  );

  // Register the layer-aware layout forces once the simulation instance exists.
  // (This version of react-force-graph-2d has no `onEngineInit` prop -- see its
  // dist/react-force-graph-2d.d.ts -- so the ref is read from an effect instead,
  // which runs after the first render that actually mounts <ForceGraph2D>.)
  useEffect(() => {
    const fg = fgRef.current;
    if (!fg || width <= 0 || height <= 0) return;
    // Ring radii scale with container size so the layout doesn't feel cramped in a
    // small docked panel or sparse in fullscreen -- min() keeps it sane at extremes.
    const innerRing = Math.min(width, height) * INNER_RING_FACTOR;
    const outerRingDelta = Math.min(width, height) * OUTER_RING_DELTA_FACTOR;

    // force-graph's own default `center` force is `forceCenter()` with no arguments,
    // i.e. the simulation's coordinate space is centred on the ORIGIN (the canvas
    // viewport is what gets translated, not the graph). The diagnosis is the only
    // node with no sector hub, so it's the one the centre force settles at the
    // origin -- every other node is placed relative to it, transitively.
    // Nodes still settle naturally around their sector target via the untouched
    // charge/link forces, so the layout stays organic rather than rigidly pinned.
    fg.d3Force(
      "sector",
      createSectorForce(
        () => nodesRef.current,
        innerRing,
        outerRingDelta,
        MIN_ARC_SPACING,
        RADIAL_STRENGTH,
      ) as unknown as Parameters<typeof fg.d3Force>[1],
    );

    // Re-registering on a resize would otherwise have no visible effect once the
    // simulation has already cooled down.
    fg.d3ReheatSimulation();
  }, [width, height]);

  // The link force's distance accessor is registered SEPARATELY from the sector force
  // above, and keyed on `graphData` as well as size, because d3-force's forceLink
  // evaluates `.distance()` exactly ONCE per `.links()`/`.distance()` call (at
  // initialize time), never per tick. graphData's memo builds brand-new node objects
  // on every recompute and force-graph re-links on every graphData prop change, so an
  // accessor that read a per-node value written by the sector force's tick loop would
  // always see it undefined at the only moment it actually runs -- silently falling
  // back to the flat default on every expand/collapse/filter toggle. Computing the
  // radii here, up front from graphData itself, sidesteps that ordering entirely.
  //
  // force-graph never replaces its underlying forceLink instance (it's created once
  // in setup and returned by every later d3Force("link") call), so the accessor
  // registered here persists across re-links. react-force-graph-2d actually propagates
  // a changed graphData prop from its render body via react-kapsule, which debounces
  // the real sync (the .links(...) call that resolves source/target) onto a 1ms timer
  // -- it is NOT a React effect, and there's no guaranteed ordering against this one.
  // That's fine: whichever runs first, both interleavings end with d3-force running
  // initializeDistance() over the CURRENT links using the accessor installed here.
  // Correctness doesn't depend on timing at all -- it comes from the accessor closing
  // over an id-keyed Map built fresh from graphData, rather than over a per-node field
  // some other tick loop might or might not have written yet.
  useEffect(() => {
    const fg = fgRef.current;
    if (!fg) return;
    const innerRing = Math.min(width, height) * INNER_RING_FACTOR;
    const outerRingDelta = Math.min(width, height) * OUTER_RING_DELTA_FACTOR;
    const targets = computeSectorTargets(graphData.nodes, innerRing, outerRingDelta, MIN_ARC_SPACING);
    const linkForce = fg.d3Force("link");
    linkForce?.distance((link: LinkObject<GraphNode, GraphLink>) => {
      if (isClusterLink(link)) return CLUSTER_LINK_DISTANCE;
      const target = link.target as unknown as SimNode | string;
      const targetId = typeof target === "object" ? target.id : target;
      return targets.get(targetId)?.radius ?? DEFAULT_LINK_DISTANCE;
    });
  }, [graphData, width, height]);

  return (
    <div ref={containerRef} className={styles.container}>
      {width > 0 && height > 0 && (
        <ForceGraph2D
          ref={fgRef}
          graphData={graphData}
          width={width}
          height={height}
          backgroundColor="transparent"
          nodeRelSize={5}
          onEngineTick={onEngineTick}
          onEngineStop={onEngineStop}
          onNodeDragEnd={(node: NodeObject<GraphNode>) => {
            if (node.x === undefined || node.y === undefined) return;
            // force-graph's own internal dragend handler clears fx/fy back to
            // undefined for a node that wasn't already pinned before this drag
            // started (force-graph.mjs:1467-1471) -- it does this BEFORE calling
            // this callback (:1484), so re-setting them here is the correct
            // override point, not a race against the library's own logic.
            pinnedPositions.current.set(node.id as unknown as string, { x: node.x, y: node.y });
            node.fx = node.x;
            node.fy = node.y;
          }}
          linkDirectionalArrowLength={4}
          linkDirectionalArrowRelPos={1}
          // Focus mode hides (not dims) everything outside the selection. These two
          // accessors are the library's real "this doesn't exist right now" signal:
          // force-graph binds both via bindBoth, so they gate the visible canvas AND
          // the offscreen hit-test canvas that nodePointerAreaPaint feeds -- a hidden
          // node is therefore unclickable and undraggable, not merely unpainted.
          // Both are registered with triggerUpdate: false (a pure redraw, no
          // re-layout), so toggling focus still never rescatters the graph.
          nodeVisibility={(node: NodeObject<GraphNode>) =>
            isFocusExempt(node) ||
            (focusedCuis?.size ?? 0) === 0 ||
            Boolean(focusedCuis?.has(node.id as unknown as string))
          }
          linkVisibility={(link: LinkObject<GraphNode, GraphLink>) => isLinkVisibleUnderFocus(link, focusedCuis)}
          linkColor={(link: LinkObject<GraphNode, GraphLink>) =>
            getRelationshipColor((link as GraphLink).label, colors.border)
          }
          nodePointerAreaPaint={(node: NodeObject<GraphNode>, paintColor: string, ctx: CanvasRenderingContext2D, globalScale: number) => {
            // react-force-graph-2d resolves clicks by painting each node's hit-area
            // into an offscreen canvas with this caller-supplied color, then reading
            // back the pixel under the cursor -- so the shape here just has to roughly
            // match what nodeCanvasObject actually draws (not be pixel-perfect), but it
            // DOES have to match: without this prop the library falls back to a fixed
            // ~5px-radius circle, which leaves most of a wide type-group badge
            // unclickable.
            ctx.fillStyle = paintColor;
            if (node.isTypeGroup) {
              const { x, y, boxWidth, boxHeight, cornerRadius } = computeTypeGroupBadgeGeometry(
                node,
                ctx,
                globalScale,
                expandedTypeGroups,
              );
              ctx.beginPath();
              ctx.roundRect(x, y, boxWidth, boxHeight, cornerRadius);
              ctx.fill();
              return;
            }
            if (node.isCluster) {
              // Matches the cluster badge's own visible radius in nodeCanvasObject.
              ctx.beginPath();
              ctx.arc(node.x ?? 0, node.y ?? 0, 7, 0, 2 * Math.PI);
              ctx.fill();
              return;
            }
            // Matches the real-node radius logic in nodeCanvasObject (diagnosis 8,
            // layer1 5, layer2 4).
            const radius = node.isDiagnosis ? 8 : node.layer === 1 ? 5 : 4;
            ctx.beginPath();
            ctx.arc(node.x ?? 0, node.y ?? 0, radius, 0, 2 * Math.PI);
            ctx.fill();
          }}
          onNodeClick={(node: NodeObject<GraphNode>) => {
            // GraphNode declares id: string (required); NodeObject<GraphNode> intersects
            // that with its own optional id?: string | number field. Cast explicitly
            // rather than rely on how that intersection resolves -- id is a stable
            // identifier here, never mutated by the force simulation (unlike x/y or
            // link source/target, which the library does mutate in place).
            const target = resolveNodeClickTarget({
              id: node.id as unknown as string,
              isCluster: node.isCluster,
              clusterParentId: node.clusterParentId,
              isTypeGroup: node.isTypeGroup,
              groupHubCui: node.groupHubCui,
              groupRelationshipType: node.groupRelationshipType,
            });
            if (target.type === "cluster") {
              onToggleCluster(target.parentCui);
            } else if (target.type === "typeGroup") {
              onToggleTypeGroup(target.hubCui, target.relationshipType);
            } else if (onNodeClick) {
              onNodeClick(target.cui);
            }
          }}
          nodeCanvasObject={(node: NodeObject<GraphNode>, ctx, globalScale) => {
            if (node.isCluster) {
              // A collapsed parent's badge comes from computeClusterBadges; an
              // expanded parent's persistent "−" collapse control comes from collapseBadges
              // above -- both share this rendering branch.
              const isExpanded = expandedClusters.has(node.clusterParentId ?? "");
              const label = isExpanded ? "−" : `+${node.clusterCount ?? 0}`;
              const badgeRadius = 7;
              ctx.beginPath();
              ctx.arc(node.x ?? 0, node.y ?? 0, badgeRadius, 0, 2 * Math.PI);
              ctx.fillStyle = colors.layer2;
              ctx.fill();
              ctx.font = `${11 / globalScale}px sans-serif`;
              ctx.textAlign = "center";
              ctx.textBaseline = "middle";
              ctx.fillStyle = colors.text;
              ctx.fillText(label, node.x ?? 0, node.y ?? 0);
              return;
            }

            if (node.isTypeGroup) {
              // Like a cluster badge, a type-group node carries no isExpanded field of
              // its own -- it's derived at paint time from the expandedTypeGroups prop,
              // so a toggle repaints without having to rebuild the node objects for the
              // badge itself (the memo does rebuild them, but the two can't disagree).
              const { label, x, y, boxWidth, boxHeight, cornerRadius } = computeTypeGroupBadgeGeometry(
                node,
                ctx,
                globalScale,
                expandedTypeGroups,
              );
              const fillColor = getRelationshipColor(node.groupRelationshipType ?? "", colors.border);
              ctx.beginPath();
              ctx.roundRect(x, y, boxWidth, boxHeight, cornerRadius);
              ctx.fillStyle = fillColor;
              ctx.fill();
              ctx.textAlign = "center";
              ctx.textBaseline = "middle";
              // The relationship palette is categorical, not built as a background
              // palette -- some fills (e.g. ASSOCIATED_MORPHOLOGY's bright yellow) are
              // too light for colors.text's near-white dark-theme value to stay
              // legible on top of, so pick per-fill instead of always using colors.text.
              ctx.fillStyle = pickContrastingTextColor(fillColor, colors.text);
              ctx.fillText(label, node.x ?? 0, node.y ?? 0);
              return;
            }

            const isDiagnosis = Boolean(node.isDiagnosis);
            const radius = isDiagnosis ? 8 : node.layer === 1 ? 5 : 4;

            // While a search is active every node is either a match or fades back.
            // The alpha has to be set BEFORE the fill, not just around the label --
            // dimming only the text would leave the dot at full strength and the
            // matches wouldn't stand out at all.
            const isSearchMatch = isSearchActive && Boolean(matchingCuis?.has(node.id as unknown as string));
            const isSearchDimmed = isSearchActive && !isSearchMatch;
            if (isSearchDimmed) ctx.globalAlpha = SEARCH_DIM_ALPHA;

            ctx.beginPath();
            ctx.arc(node.x ?? 0, node.y ?? 0, radius, 0, 2 * Math.PI);
            ctx.fillStyle = isDiagnosis ? colors.diagnosis : node.layer === 1 ? colors.layer1 : colors.layer2;
            ctx.fill();

            if (isSearchMatch) {
              ctx.beginPath();
              ctx.arc(node.x ?? 0, node.y ?? 0, radius + 3, 0, 2 * Math.PI);
              ctx.strokeStyle = colors.text;
              ctx.lineWidth = 1.5 / globalScale;
              ctx.stroke();
            }

            if (shouldDrawNodeLabel(node as GraphNode, globalScale, LABEL_ZOOM_THRESHOLD)) {
              const fontSize = 15 / globalScale;
              ctx.font = `${fontSize}px sans-serif`;
              ctx.textAlign = "center";
              ctx.textBaseline = "top";
              ctx.fillStyle = colors.text;
              ctx.fillText(
                truncateLabel(node.label ?? "", NODE_LABEL_MAX_LEN),
                node.x ?? 0,
                (node.y ?? 0) + radius + 2,
              );
            }

            // The canvas context is shared by every paint call in the frame, so a
            // dimmed node would otherwise fade every node and link drawn after it.
            // Reset unconditionally rather than only when we dimmed.
            ctx.globalAlpha = 1;
          }}
          linkCanvasObjectMode={() => "after"}
          linkCanvasObject={(link: LinkObject<GraphNode, GraphLink>, ctx, globalScale) => {
            // GraphLink declares source/target as plain strings (the shape the library
            // expects as *input*), which conflicts with LinkObject's own optional
            // source/target fields (string | NodeObject) at the type level -- the library
            // mutates these in place to resolved node objects once the simulation starts,
            // so the runtime value can be either; cast explicitly rather than let the
            // (incorrectly narrowed) declared type hide that.
            const start = link.source as unknown as NodeObject<GraphNode> | string;
            const end = link.target as unknown as NodeObject<GraphNode> | string;
            if (typeof start !== "object" || typeof end !== "object") return;
            const sx = start.x ?? 0;
            const sy = start.y ?? 0;
            const ex = end.x ?? 0;
            const ey = end.y ?? 0;

            const midX = (sx + ex) / 2;
            const midY = (sy + ey) / 2;
            const angle = Math.atan2(ey - sy, ex - sx);

            if (shouldDrawEdgeLabel(globalScale, LABEL_ZOOM_THRESHOLD)) {
              ctx.save();
              ctx.translate(midX, midY);
              ctx.rotate(angle);
              const fontSize = 13 / globalScale;
              ctx.font = `${fontSize}px sans-serif`;
              ctx.textAlign = "center";
              ctx.textBaseline = "middle";
              ctx.fillStyle = colors.text;
              ctx.fillText(link.label ?? "", 0, -6 / globalScale);
              ctx.restore();
            }
          }}
        />
      )}
      <div
        className={styles.selectionOverlay}
        // `dragStart` keeps the overlay armed for the REST of an in-progress drag
        // even if Shift is released mid-drag -- otherwise pointerEvents would flip to
        // "none" while the overlay still holds pointer capture, and whether the
        // pending pointerup is still delivered is inconsistent across browsers.
        style={{ pointerEvents: isSelectionModeOn || isShiftHeld || dragStart ? "auto" : "none" }}
        onPointerDown={(e) => {
          const rect = e.currentTarget.getBoundingClientRect();
          const point = { x: e.clientX - rect.left, y: e.clientY - rect.top };
          setDragStart(point);
          setDragCurrent(point);
          e.currentTarget.setPointerCapture(e.pointerId);
        }}
        onPointerMove={(e) => {
          if (!dragStart) return;
          const rect = e.currentTarget.getBoundingClientRect();
          setDragCurrent({ x: e.clientX - rect.left, y: e.clientY - rect.top });
        }}
        onPointerUp={() => {
          if (dragStart && dragCurrent && fgRef.current) {
            // dragStart/dragCurrent are computed relative to this overlay's own
            // bounding rect, which occupies the exact same screen area as the
            // canvas beneath it (both are absolute-fill siblings inside
            // .container), so they can be fed to screen2GraphCoords directly.
            const g1 = fgRef.current.screen2GraphCoords(dragStart.x, dragStart.y);
            const g2 = fgRef.current.screen2GraphCoords(dragCurrent.x, dragCurrent.y);
            const realNodes = nodesRef.current
              .filter(
                (n): n is SimNode & { x: number; y: number } =>
                  !n.isCluster && !n.isTypeGroup && n.x !== undefined && n.y !== undefined,
              )
              .map((n) => ({ cui: n.id, x: n.x, y: n.y }));
            const selected = selectNodesInRect(realNodes, { x1: g1.x, y1: g1.y, x2: g2.x, y2: g2.y });
            onSelectionChange(new Set(selected));
          }
          endDrag();
        }}
        onPointerCancel={endDrag}
        onLostPointerCapture={endDrag}
      >
        {dragStart && dragCurrent && (
          <div
            className={styles.selectionRect}
            style={{
              left: Math.min(dragStart.x, dragCurrent.x),
              top: Math.min(dragStart.y, dragCurrent.y),
              width: Math.abs(dragCurrent.x - dragStart.x),
              height: Math.abs(dragCurrent.y - dragStart.y),
            }}
          />
        )}
      </div>
    </div>
  );
});
