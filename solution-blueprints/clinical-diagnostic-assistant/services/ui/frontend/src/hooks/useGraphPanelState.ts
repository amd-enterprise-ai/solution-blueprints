// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useEffect, useRef, useState } from "react";
import { RELATIONSHIP_TYPES } from "../utils/diagnoses";
import { toggleClusterInSet } from "../utils/clusterState";
import { typeGroupKey } from "../utils/graphClustering";
import type { ConceptMetadata, ErrorResponse } from "../types/api";

export type MetadataState =
  | { status: "loading" }
  | { status: "success"; data: ConceptMetadata }
  | { status: "error"; message: string };

async function fetchConceptMetadata(cui: string): Promise<ConceptMetadata> {
  const resp = await fetch(`/concepts/${encodeURIComponent(cui)}`);
  if (!resp.ok) {
    let msg = `HTTP ${resp.status}`;
    try {
      const j = (await resp.json()) as ErrorResponse;
      if (j.error) msg = j.error;
    } catch {
      /* keep HTTP status message */
    }
    throw new Error(msg);
  }
  return resp.json() as Promise<ConceptMetadata>;
}

export interface GraphPanelState {
  enabledTypes: Set<string>;
  showDirect: boolean;
  expandedClusters: Set<string>;
  expandedTypeGroups: Set<string>;
  toggleTypeGroup: (hubCui: string, relationshipType: string) => void;
  selectedCuis: Set<string>;
  isSelectionModeOn: boolean;
  isFocusActive: boolean;
  /**
   * Manually-dragged node positions, keyed by CUI. Lives here rather than inside
   * DiagnosisGraph because that component is unmounted and remounted by the
   * docked<->fullscreen shell swap -- a ref local to it would silently drop every
   * pin on each toggle, contradicting "pins persist until explicitly reset".
   * A ref (not state) so a drag never triggers a React re-render.
   */
  pinnedPositions: React.MutableRefObject<Map<string, { x: number; y: number }>>;
  setSelectedCuis: (cuis: Set<string>) => void;
  toggleSelectionMode: () => void;
  toggleFocus: () => void;
  clearSelection: () => void;
  searchQuery: string;
  /** Which of the current query's matches the camera is parked on. */
  searchMatchIndex: number;
  metadataCui: string | null;
  metadataState: MetadataState | null;
  toggleType: (type: string) => void;
  toggleShowDirect: () => void;
  toggleCluster: (parentCui: string) => void;
  setExpandedClusters: (cuis: Set<string>) => void;
  setSearchQuery: (q: string) => void;
  /** Match count is passed in (not stored) because only the view knows the current node list. */
  nextSearchMatch: (matchCount: number) => void;
  prevSearchMatch: (matchCount: number) => void;
  handleNodeClick: (cui: string) => void;
  closeMetadata: () => void;
}

/**
 * Owns the graph panel's filter/metadata-popup state, keyed by which
 * diagnosis is open -- lifted out of GraphPanelContent and up into App.tsx
 * so this state survives the docked<->fullscreen shell swap, which unmounts
 * and remounts GraphPanelContent in a different subtree.
 */
export function useGraphPanelState(diagnosisCui: string | null | undefined): GraphPanelState {
  const [enabledTypes, setEnabledTypes] = useState<Set<string>>(new Set(RELATIONSHIP_TYPES));
  const [showDirect, setShowDirect] = useState(true);
  const [expandedClusters, setExpandedClusters] = useState<Set<string>>(new Set());
  const [expandedTypeGroups, setExpandedTypeGroups] = useState<Set<string>>(new Set());
  // Raw setter deliberately not exposed under the public `setSelectedCuis` name --
  // the returned object wraps it so that emptying the selection also drops focus
  // (see the wrapper below).
  const [selectedCuis, setSelectedCuisState] = useState<Set<string>>(new Set());
  const [isSelectionModeOn, setIsSelectionModeOn] = useState(false);
  const [isFocusActive, setIsFocusActive] = useState(false);
  const pinnedPositions = useRef<Map<string, { x: number; y: number }>>(new Map());
  const [searchQuery, setSearchQuery] = useState("");
  const [searchMatchIndex, setSearchMatchIndex] = useState(0);
  const [metadataCui, setMetadataCui] = useState<string | null>(null);
  const [metadataState, setMetadataState] = useState<MetadataState | null>(null);
  const metadataRequestIdRef = useRef(0);

  // Filters reset to all-enabled, any open metadata popup closes, and the find-node
  // search clears, whenever a different diagnosis's graph is shown -- a query typed
  // against one diagnosis's concepts means nothing against another's.
  useEffect(() => {
    // Deliberate "key changed" reset of all filter/popup state together when a
    // different diagnosis's graph is opened, not a rerender-triggered loop.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setEnabledTypes(new Set(RELATIONSHIP_TYPES));
    setShowDirect(true);
    setExpandedClusters(new Set());
    setExpandedTypeGroups(new Set());
    setSelectedCuisState(new Set());
    setIsSelectionModeOn(false);
    setIsFocusActive(false);
    // Pins are per-diagnosis: a CUI that happens to appear in two diagnoses'
    // subgraphs must not inherit the previous one's manually-dragged position.
    // (Docked mode doesn't remount DiagnosisGraph on a diagnosis change, so
    // nothing else would ever clear them.)
    pinnedPositions.current.clear();
    setSearchQuery("");
    setSearchMatchIndex(0);
    setMetadataCui(null);
    setMetadataState(null);
  }, [diagnosisCui]);

  function toggleType(type: string) {
    setEnabledTypes((current) => {
      const next = new Set(current);
      if (next.has(type)) {
        next.delete(type);
      } else {
        next.add(type);
      }
      return next;
    });
  }

  function handleNodeClick(cui: string) {
    const requestId = ++metadataRequestIdRef.current;
    setMetadataCui(cui);
    setMetadataState({ status: "loading" });
    fetchConceptMetadata(cui)
      .then((data) => {
        if (metadataRequestIdRef.current === requestId) setMetadataState({ status: "success", data });
      })
      .catch((err) => {
        if (metadataRequestIdRef.current === requestId) {
          setMetadataState({ status: "error", message: err instanceof Error ? err.message : String(err) });
        }
      });
  }

  function closeMetadata() {
    setMetadataCui(null);
    setMetadataState(null);
  }

  return {
    enabledTypes,
    showDirect,
    expandedClusters,
    searchQuery,
    searchMatchIndex,
    metadataCui,
    metadataState,
    toggleType,
    toggleShowDirect: () => setShowDirect((v) => !v),
    toggleCluster: (parentCui: string) => setExpandedClusters((current) => toggleClusterInSet(current, parentCui)),
    expandedTypeGroups,
    toggleTypeGroup: (hubCui: string, relationshipType: string) =>
      setExpandedTypeGroups((current) => toggleClusterInSet(current, typeGroupKey(hubCui, relationshipType))),
    setExpandedClusters,
    selectedCuis,
    isSelectionModeOn,
    isFocusActive,
    pinnedPositions,
    // Emptying the selection must also drop focus. Without this, an accidental
    // zero-area drag while the selection overlay is armed reports an empty set:
    // the "Focus (N)" chip disappears (it's rendered only when something is
    // selected), so focus LOOKS off, while isFocusActive stays true as a latent
    // bit -- and the user's next selection would silently re-engage focus mode
    // with no button press. clearSelection does the same; this wrapper covers the
    // raw setter, which is what the graph's selection overlay drives.
    setSelectedCuis: (cuis: Set<string>) => {
      setSelectedCuisState(cuis);
      if (cuis.size === 0) setIsFocusActive(false);
    },
    toggleSelectionMode: () => setIsSelectionModeOn((v) => !v),
    toggleFocus: () => setIsFocusActive((v) => !v),
    clearSelection: () => {
      setSelectedCuisState(new Set());
      setIsFocusActive(false);
    },
    // Editing the query restarts cycling at the first match rather than leaving the
    // index pointing into the previous query's (now unrelated) match list.
    setSearchQuery: (q: string) => {
      setSearchQuery(q);
      setSearchMatchIndex(0);
    },
    nextSearchMatch: (matchCount: number) =>
      setSearchMatchIndex((i) => (matchCount === 0 ? 0 : (i + 1) % matchCount)),
    prevSearchMatch: (matchCount: number) =>
      setSearchMatchIndex((i) => (matchCount === 0 ? 0 : (i - 1 + matchCount) % matchCount)),
    handleNodeClick,
    closeMetadata,
  };
}
