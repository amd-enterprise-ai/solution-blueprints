// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { CollapsibleColumn } from "../CollapsibleColumn/CollapsibleColumn";
import { GraphPanelContent } from "../GraphPanelContent/GraphPanelContent";
import styles from "./GraphColumn.module.css";
import type { GraphPanelState } from "../../hooks/useGraphPanelState";
import type { Diagnosis } from "../../types/api";

interface GraphColumnProps {
  diagnosis: Diagnosis | null;
  collapsed: boolean;
  onToggleCollapsed: () => void;
  onToggleFullscreen: () => void;
  onClose: () => void;
  graphPanelState: GraphPanelState;
  onToggleAllClusters: () => void;
}

export function GraphColumn({
  diagnosis,
  collapsed,
  onToggleCollapsed,
  onToggleFullscreen,
  onClose,
  graphPanelState,
  onToggleAllClusters,
}: GraphColumnProps) {
  return (
    <CollapsibleColumn label="Knowledge Graph" collapsed={collapsed} onToggle={onToggleCollapsed}>
      {diagnosis ? (
        <GraphPanelContent
          diagnosis={diagnosis}
          mode="docked"
          onToggleFullscreen={onToggleFullscreen}
          onClose={onClose}
          enabledTypes={graphPanelState.enabledTypes}
          showDirect={graphPanelState.showDirect}
          expandedClusters={graphPanelState.expandedClusters}
          expandedTypeGroups={graphPanelState.expandedTypeGroups}
          selectedCuis={graphPanelState.selectedCuis}
          isSelectionModeOn={graphPanelState.isSelectionModeOn}
          isFocusActive={graphPanelState.isFocusActive}
          pinnedPositions={graphPanelState.pinnedPositions}
          onToggleSelectionMode={graphPanelState.toggleSelectionMode}
          onToggleFocus={graphPanelState.toggleFocus}
          onClearSelection={graphPanelState.clearSelection}
          onSelectionChange={graphPanelState.setSelectedCuis}
          searchQuery={graphPanelState.searchQuery}
          searchMatchIndex={graphPanelState.searchMatchIndex}
          metadataCui={graphPanelState.metadataCui}
          metadataState={graphPanelState.metadataState}
          onSearchQueryChange={graphPanelState.setSearchQuery}
          onNextSearchMatch={graphPanelState.nextSearchMatch}
          onPrevSearchMatch={graphPanelState.prevSearchMatch}
          onToggleType={graphPanelState.toggleType}
          onToggleShowDirect={graphPanelState.toggleShowDirect}
          onToggleAllClusters={onToggleAllClusters}
          onToggleCluster={graphPanelState.toggleCluster}
          onToggleTypeGroup={graphPanelState.toggleTypeGroup}
          onNodeClick={graphPanelState.handleNodeClick}
          onCloseMetadata={graphPanelState.closeMetadata}
        />
      ) : (
        <div className={styles.empty}>Select a diagnosis's Graph button to view its supporting knowledge graph.</div>
      )}
    </CollapsibleColumn>
  );
}
