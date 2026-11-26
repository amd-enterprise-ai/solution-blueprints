// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useCallback, useMemo, useRef } from "react";
import styles from "./GraphPanelContent.module.css";
import { DiagnosisGraph, type DiagnosisGraphHandle } from "../DiagnosisGraph/DiagnosisGraph";
import { CuiBadge } from "../CuiBadge/CuiBadge";
import { InfoHint } from "../InfoHint/InfoHint";
import {
  hasSupportingGraph,
  RELATIONSHIP_TYPE_COLORS,
  RELATIONSHIP_TYPE_DESCRIPTIONS,
  RELATIONSHIP_TYPES,
} from "../../utils/diagnoses";
import { resolveLayer2ParentMap } from "../../utils/graphClustering";
import { findMatchingCuis } from "../../utils/graphInteraction";
import type { MetadataState } from "../../hooks/useGraphPanelState";
import type { Diagnosis } from "../../types/api";

/**
 * An in-flight "put the camera on this concept" request. It outlives the render
 * that started it because the node it names usually doesn't have a final position
 * yet: expanding a cluster rebuilds every node object, so d3-force re-seeds the
 * WHOLE layout from alpha 1 and the node's first coordinates are a throwaway seed
 * near the origin. The camera therefore tracks the node across ticks rather than
 * landing once and letting it drift away.
 */
interface CenterRequest {
  cui: string;
  /** The one-shot zoom animation has been issued (re-issuing it restarts its tween). */
  zoomed: boolean;
  /** Where the node was on the previous tracked tick, for settle detection. */
  x: number | null;
  y: number | null;
  /** Consecutive ticks the node has barely moved. */
  stillTicks: number;
  /** Total ticks this request has been tracked for, regardless of stillness. */
  trackedTicks: number;
}

/** Per-tick movement (graph units) below which a tracked node counts as still. */
const CENTER_SETTLE_EPSILON = 0.05;
/**
 * Consecutive still ticks before the camera lets go. force-graph's default
 * cooldownTime is 15s while d3's alpha is effectively spent after ~5s, so waiting
 * only for onEngineStop would hold the camera hostage long after the layout
 * stopped moving. onEngineStop is still the backstop for graphs that never settle.
 */
const CENTER_SETTLE_TICKS = 20;
/**
 * Hard cap on the number of ticks a single center request may be tracked for,
 * regardless of whether the settle-detection heuristic above ever fires. A dense
 * expanded cluster (or the user actively dragging the layout) can keep the node
 * moving by more than CENTER_SETTLE_EPSILON indefinitely, in which case stillTicks
 * never reaches CENTER_SETTLE_TICKS and only onEngineStop -- up to 15s away -- would
 * release the camera, overwriting the user's own pan/zoom on every frame until then.
 * ~300 ticks is roughly 5s at 60fps, matching d3's own typical alpha-decay-to-settled
 * timeframe.
 */
const CENTER_MAX_TRACKED_TICKS = 300;

interface GraphPanelContentProps {
  diagnosis: Diagnosis;
  mode: "docked" | "fullscreen";
  onToggleFullscreen: () => void;
  onClose: () => void;
  /** Merged onto the head element -- lets GraphOverlay identify it as react-rnd's
   * drag handle without GraphPanelContent needing to know Rnd exists. Omitted in
   * docked mode (GraphColumn), since there's nothing to drag there. */
  headClassName?: string;
  enabledTypes: Set<string>;
  showDirect: boolean;
  expandedClusters: Set<string>;
  expandedTypeGroups: Set<string>;
  selectedCuis: Set<string>;
  isSelectionModeOn: boolean;
  isFocusActive: boolean;
  /** Manually-dragged node positions, owned by useGraphPanelState so they survive
   * the docked<->fullscreen swap that unmounts DiagnosisGraph. Threaded straight
   * through to it. */
  pinnedPositions: React.MutableRefObject<Map<string, { x: number; y: number }>>;
  onToggleSelectionMode: () => void;
  onToggleFocus: () => void;
  onClearSelection: () => void;
  onSelectionChange: (cuis: Set<string>) => void;
  searchQuery: string;
  searchMatchIndex: number;
  metadataCui: string | null;
  metadataState: MetadataState | null;
  onSearchQueryChange: (q: string) => void;
  /** Both take the current match count -- only this component knows the node list. */
  onNextSearchMatch: (matchCount: number) => void;
  onPrevSearchMatch: (matchCount: number) => void;
  onToggleType: (type: string) => void;
  onToggleShowDirect: () => void;
  /** Bulk expand/collapse, driven by the "Indirect" chip. */
  onToggleAllClusters: () => void;
  /** Single-cluster expand/collapse, driven by a badge click inside the graph. */
  onToggleCluster: (parentCui: string) => void;
  /** Single relationship-type group expand/collapse, driven by a badge click inside the graph. */
  onToggleTypeGroup: (hubCui: string, relationshipType: string) => void;
  onNodeClick: (cui: string) => void;
  onCloseMetadata: () => void;
}

export function GraphPanelContent({
  diagnosis,
  mode,
  onToggleFullscreen,
  onClose,
  headClassName,
  enabledTypes,
  showDirect,
  expandedClusters,
  expandedTypeGroups,
  selectedCuis,
  isSelectionModeOn,
  isFocusActive,
  pinnedPositions,
  onToggleSelectionMode,
  onToggleFocus,
  onClearSelection,
  onSelectionChange,
  searchQuery,
  searchMatchIndex,
  metadataCui,
  metadataState,
  onSearchQueryChange,
  onNextSearchMatch,
  onPrevSearchMatch,
  onToggleType,
  onToggleShowDirect,
  onToggleAllClusters,
  onToggleCluster,
  onToggleTypeGroup,
  onNodeClick,
  onCloseMetadata,
}: GraphPanelContentProps) {
  const hasGraph = hasSupportingGraph(diagnosis);
  const graphRef = useRef<DiagnosisGraphHandle>(null);
  // The in-flight camera request, driven from the engine tick/stop callbacks below.
  const centerRequest = useRef<CenterRequest | null>(null);
  // Whether the force simulation is currently ticking. Only ForceGraph2D knows, and
  // only via its callbacks, so mirror it here -- a center issued while the layout is
  // still moving has to be tracked, one issued against a settled layout is final.
  const engineRunning = useRef(false);
  // Whether the user has explicitly navigated (Enter/Shift+Enter or a prev/next
  // click) since the query last changed. Typing sets searchMatchIndex to 0 without
  // centering the camera (see the comment on requestCenter below) -- so the FIRST
  // explicit navigation after a query change should land on that same index 0 (the
  // first match) rather than immediately advancing past it to index 1. Reset to
  // false in the search input's onChange, alongside the call to onSearchQueryChange.
  const hasNavigatedSinceQueryChange = useRef(false);

  // Search runs over the whole subgraph, not just what's currently on screen, so a
  // concept hidden inside a collapsed cluster is still findable.
  const searchMatches = useMemo(() => {
    const subgraph = diagnosis.supporting_subgraph;
    if (!subgraph) return [];
    return findMatchingCuis([...subgraph.layer1_nodes, ...subgraph.layer2_nodes], searchQuery);
  }, [diagnosis.supporting_subgraph, searchQuery]);

  // The Set DiagnosisGraph paints against -- derived from the same searchMatches
  // computed above (graphInteraction's findMatchingCuis, matching on node.name) so
  // highlighting can never diverge from what "N / M matches" above the graph counts.
  const matchingCuis = useMemo(() => new Set(searchMatches), [searchMatches]);

  /**
   * Start a camera move onto one match. Deliberately imperative and called only
   * from the navigation handlers below (Enter / Shift+Enter / the prev+next
   * buttons). It must NOT be an effect keyed on the search state: typing resets
   * searchMatchIndex to 0 and gives searchMatches a new identity on every
   * keystroke, so an effect would expand clusters the user never asked to expand
   * and pan the camera mid-query. Highlighting stays purely reactive via the
   * matchingCuis prop; only explicit navigation moves anything.
   */
  const requestCenter = useCallback(
    (cui: string | undefined) => {
      // A newer request supersedes any older unresolved one.
      centerRequest.current = null;
      if (!cui) return;
      const parentMap = resolveLayer2ParentMap(diagnosis.supporting_subgraph?.layer2_edges ?? []);
      const parentCui = parentMap.get(cui);
      if (parentCui && !expandedClusters.has(parentCui)) {
        // The node doesn't exist in the rendered graph yet. Expanding rebuilds
        // graphData, which restarts the whole layout from alpha 1 -- hand the
        // entire move to the tick loop rather than centering on a seed position.
        centerRequest.current = { cui, zoomed: false, x: null, y: null, stillTicks: 0, trackedTicks: 0 };
        onToggleCluster(parentCui);
        return;
      }
      // A settled graph won't tick again, so one animated move is the whole job.
      // A hot one is still shoving the node around, so pan instantly and track it
      // from the ticks below -- an animated pan would leave a tween overwriting
      // the camera toward a stale target on every tick that follows.
      const tracking = engineRunning.current;
      const pos = graphRef.current?.centerOnNode(cui, tracking ? { animatePan: false } : undefined) ?? null;
      // Nothing will resolve a request against an idle simulation (a null here
      // means the match is currently filtered out of the graph), and leaving one
      // parked would fire a surprise camera move on the next unrelated reheat.
      if (!tracking) return;
      centerRequest.current = {
        cui,
        zoomed: pos !== null,
        x: pos?.x ?? null,
        y: pos?.y ?? null,
        stillTicks: 0,
        trackedTicks: 0,
      };
    },
    [diagnosis.supporting_subgraph, expandedClusters, onToggleCluster],
  );

  /**
   * Keep the camera on the requested node while the simulation moves it. The first
   * tick that finds a real position issues the (animated) zoom; every tick after
   * that re-pans instantly, which is tracking rather than a fresh animated pan.
   * Once the node has held still for a short run of ticks the request is done.
   * No setTimeout anywhere -- the simulation itself is the clock.
   */
  const handleEngineTick = useCallback(() => {
    engineRunning.current = true;
    const request = centerRequest.current;
    if (!request) return;
    const pos = graphRef.current?.centerOnNode(request.cui, {
      animatePan: false,
      zoom: !request.zoomed,
    });
    // Not in the graph yet (or filtered out) -- keep waiting; onEngineStop gives up.
    if (!pos) return;
    const moved =
      request.x === null || request.y === null
        ? Number.POSITIVE_INFINITY
        : Math.abs(pos.x - request.x) + Math.abs(pos.y - request.y);
    request.zoomed = true;
    request.x = pos.x;
    request.y = pos.y;
    request.stillTicks = moved < CENTER_SETTLE_EPSILON ? request.stillTicks + 1 : 0;
    request.trackedTicks += 1;
    if (request.stillTicks >= CENTER_SETTLE_TICKS || request.trackedTicks >= CENTER_MAX_TRACKED_TICKS) {
      centerRequest.current = null;
    }
  }, []);

  /**
   * The simulation cooled down: positions are final. Land the camera and drop the
   * request, so a later unrelated reheat (expanding a cluster by badge click, say)
   * can't resurrect a stale one.
   */
  const handleEngineStop = useCallback(() => {
    engineRunning.current = false;
    const request = centerRequest.current;
    centerRequest.current = null;
    if (!request) return;
    // Already tracking it: the camera is on the node, so only the pan needs
    // confirming. Never tracked it: this is the first chance at a real move.
    graphRef.current?.centerOnNode(
      request.cui,
      request.zoomed ? { animatePan: false, zoom: false } : undefined,
    );
  }, []);

  /**
   * Advance the highlighted match and move the camera to it. The index is computed
   * here as well as in useGraphPanelState because the state update is async -- this
   * needs the destination now, and the two must agree.
   *
   * The FIRST explicit navigation after a query change is special-cased to land on
   * the CURRENT searchMatchIndex (0) instead of advancing past it -- otherwise the
   * very first Enter/click after typing a query would skip match 0 and jump
   * straight to match 1, since searchMatchIndex is already 0 the moment a query
   * starts matching (typing never advances it, only navigation does).
   */
  const goToMatch = useCallback(
    (delta: 1 | -1) => {
      const count = searchMatches.length;
      if (count === 0) return;
      const isFirstNavigation = !hasNavigatedSinceQueryChange.current;
      hasNavigatedSinceQueryChange.current = true;
      if (isFirstNavigation) {
        requestCenter(searchMatches[searchMatchIndex]);
        return;
      }
      const nextIndex = (searchMatchIndex + delta + count) % count;
      if (delta === 1) onNextSearchMatch(count);
      else onPrevSearchMatch(count);
      requestCenter(searchMatches[nextIndex]);
    },
    [searchMatches, searchMatchIndex, onNextSearchMatch, onPrevSearchMatch, requestCenter],
  );

  const trimmedQuery = searchQuery.trim();

  return (
    <>
      <div className={headClassName ? `${styles.head} ${headClassName}` : styles.head}>
        <span className={styles.headTitle}>{diagnosis.name}</span>
        <div className={styles.headActions}>
          <button
            className={styles.iconBtn}
            onClick={onToggleFullscreen}
            aria-label={mode === "fullscreen" ? "Exit fullscreen" : "View fullscreen"}
            title={mode === "fullscreen" ? "Exit fullscreen" : "View fullscreen"}
          >
            {mode === "fullscreen" ? (
              <svg width="14" height="14" viewBox="0 0 14 14" fill="none" xmlns="http://www.w3.org/2000/svg">
                <path
                  d="M2 5H5V2M12 5H9V2M2 9H5V12M12 9H9V12"
                  stroke="currentColor"
                  strokeWidth="1.4"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
            ) : (
              <svg width="14" height="14" viewBox="0 0 14 14" fill="none" xmlns="http://www.w3.org/2000/svg">
                <path
                  d="M5 2H2V5M9 2H12V5M5 12H2V9M9 12H12V9"
                  stroke="currentColor"
                  strokeWidth="1.4"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
            )}
          </button>
          <button className={styles.closeBtn} onClick={onClose} aria-label="Close">
            ✕
          </button>
        </div>
      </div>

      {hasGraph && (
        <div className={styles.toolbar}>
          <div className={styles.chips}>
            <span
              className={`${styles.chip} ${styles.chipLayer1} ${showDirect ? styles.chipEnabled : ""}`}
              role="button"
              tabIndex={0}
              onClick={onToggleShowDirect}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  onToggleShowDirect();
                }
              }}
            >
              Direct
            </span>
            <span
              className={`${styles.chip} ${styles.chipLayer2} ${expandedClusters.size > 0 ? styles.chipEnabled : ""}`}
              role="button"
              tabIndex={0}
              onClick={onToggleAllClusters}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  onToggleAllClusters();
                }
              }}
            >
              Indirect
            </span>
            <span className={styles.chipDivider} />
            {RELATIONSHIP_TYPES.map((type) => (
              <span
                key={type}
                className={`${styles.chip} ${enabledTypes.has(type) ? styles.chipEnabled : ""}`}
                role="button"
                tabIndex={0}
                title={RELATIONSHIP_TYPE_DESCRIPTIONS[type]}
                onClick={() => onToggleType(type)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    onToggleType(type);
                  }
                }}
              >
                <span className={styles.chipDot} style={{ background: RELATIONSHIP_TYPE_COLORS[type] }} />
                {type}
              </span>
            ))}
            <button
              className={styles.actionBtn}
              onClick={() => graphRef.current?.resetPositions()}
              title="Clear all manually-dragged node positions and let the layout re-settle"
            >
              Reset positions
            </button>
            <span
              className={`${styles.chip} ${isSelectionModeOn ? styles.chipEnabled : ""}`}
              role="button"
              tabIndex={0}
              onClick={onToggleSelectionMode}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  onToggleSelectionMode();
                }
              }}
            >
              Select
            </span>
            {selectedCuis.size > 0 && (
              <>
                <span
                  className={`${styles.chip} ${isFocusActive ? styles.chipEnabled : ""}`}
                  role="button"
                  tabIndex={0}
                  onClick={onToggleFocus}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      onToggleFocus();
                    }
                  }}
                >
                  Focus ({selectedCuis.size})
                </span>
                <button className={styles.actionBtn} onClick={onClearSelection}>
                  Clear selection
                </button>
              </>
            )}
          </div>
          <div className={styles.searchRow}>
            <input
              className={styles.searchInput}
              type="search"
              value={searchQuery}
              placeholder="Find a concept…"
              aria-label="Find a concept in the graph"
              onChange={(e) => {
                hasNavigatedSinceQueryChange.current = false;
                onSearchQueryChange(e.target.value);
              }}
              onKeyDown={(e) => {
                if (e.key !== "Enter") return;
                e.preventDefault();
                goToMatch(e.shiftKey ? -1 : 1);
              }}
            />
            <button
              className={styles.searchNav}
              onClick={() => goToMatch(-1)}
              disabled={searchMatches.length === 0}
              aria-label="Previous match"
              title="Previous match"
            >
              ‹
            </button>
            <button
              className={styles.searchNav}
              onClick={() => goToMatch(1)}
              disabled={searchMatches.length === 0}
              aria-label="Next match"
              title="Next match"
            >
              ›
            </button>
            <span className={styles.searchCount}>
              {trimmedQuery === ""
                ? ""
                : searchMatches.length === 0
                  ? "No matches"
                  : `${searchMatchIndex + 1} / ${searchMatches.length}`}
            </span>
          </div>
        </div>
      )}

      <div className={styles.body}>
        {!hasGraph ? (
          <div className={styles.empty}>No graph data for this diagnosis.</div>
        ) : (
          <>
            <DiagnosisGraph
              ref={graphRef}
              subgraph={diagnosis.supporting_subgraph!}
              diagnosisCui={diagnosis.cui!}
              enabledRelationshipTypes={enabledTypes}
              showDirect={showDirect}
              expandedClusters={expandedClusters}
              expandedTypeGroups={expandedTypeGroups}
              matchingCuis={matchingCuis}
              isSelectionModeOn={isSelectionModeOn}
              focusedCuis={isFocusActive ? selectedCuis : undefined}
              pinnedPositions={pinnedPositions}
              onSelectionChange={onSelectionChange}
              onNodeClick={onNodeClick}
              onToggleCluster={onToggleCluster}
              onToggleTypeGroup={onToggleTypeGroup}
              onEngineTick={handleEngineTick}
              onEngineStop={handleEngineStop}
            />
            <div className={styles.infoHintCorner}>
              <InfoHint title="What is this graph?">
                This graph shows how a diagnosis connects to other clinical concepts — symptoms, findings,
                procedures, and more — in a curated SNOMED CT knowledge graph. Direct connections are one hop away;
                indirect connections are two. Expand a node's "+N" badge (or the Indirect toggle) to reveal hidden
                connections, drag nodes to rearrange the layout, and use Select + Focus to isolate part of the
                graph.
              </InfoHint>
            </div>
            <div className={styles.legend}>
              <span className={styles.legendItem}>
                <span className={`${styles.legendDot} ${styles.legendDiagnosis}`} />
                Diagnosis
              </span>
              <span className={styles.legendItem}>
                <span className={`${styles.legendDot} ${styles.legendLayer1}`} />
                Direct connection
              </span>
              <span className={styles.legendItem}>
                <span className={`${styles.legendDot} ${styles.legendLayer2}`} />
                Indirect connection
              </span>
            </div>
          </>
        )}

        {metadataCui && metadataState && (
          <div className={styles.metadataPopup}>
            <div className={styles.metadataHead}>
              <span className={styles.metadataTitle}>Concept metadata</span>
              <button className={styles.closeBtn} onClick={onCloseMetadata} aria-label="Close metadata">
                ✕
              </button>
            </div>
            {metadataState.status === "loading" && <div className={styles.metadataBody}>Loading…</div>}
            {metadataState.status === "error" && (
              <div className={styles.metadataBody}>Could not load metadata: {metadataState.message}</div>
            )}
            {metadataState.status === "success" && (
              <div className={styles.metadataBody}>
                <div className={styles.metadataName}>{metadataState.data.preferred_name}</div>
                <div className={styles.metadataRow}>
                  CUI: <CuiBadge cui={metadataState.data.cui} cuiUrl={metadataState.data.cui_url} />
                </div>
                {metadataState.data.synonyms.length > 0 && (
                  <div className={styles.metadataRow}>Synonyms: {metadataState.data.synonyms.join(", ")}</div>
                )}
              </div>
            )}
          </div>
        )}
      </div>
    </>
  );
}
