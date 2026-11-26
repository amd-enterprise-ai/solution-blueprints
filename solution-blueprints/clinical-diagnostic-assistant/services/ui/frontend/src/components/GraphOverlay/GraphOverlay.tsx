// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { Rnd } from "react-rnd";
import styles from "./GraphOverlay.module.css";
import { GraphPanelContent } from "../GraphPanelContent/GraphPanelContent";
import type { GraphPanelState } from "../../hooks/useGraphPanelState";
import type { Diagnosis } from "../../types/api";

export interface OverlayBounds {
  x: number;
  y: number;
  width: number;
  height: number;
}

interface GraphOverlayProps {
  diagnosis: Diagnosis;
  bounds: OverlayBounds;
  onBoundsChange: (bounds: OverlayBounds) => void;
  onToggleFullscreen: () => void;
  onClose: () => void;
  graphPanelState: GraphPanelState;
  onToggleAllClusters: () => void;
}

export function GraphOverlay({
  diagnosis,
  bounds,
  onBoundsChange,
  onToggleFullscreen,
  onClose,
  graphPanelState,
  onToggleAllClusters,
}: GraphOverlayProps) {
  return (
    <div className={styles.backdrop} onClick={onClose}>
      <Rnd
        className={styles.window}
        // react-rnd's own default inline style hardcodes `display: "inline-block"` on
        // this root node (see resizableStyle in react-rnd's source) -- inline styles
        // always win over the .window CSS class's `display: flex`, so without this
        // override .window is never actually a flex container and its content
        // silently collapses to 0 height.
        style={{ display: "flex", flexDirection: "column" }}
        size={{ width: bounds.width, height: bounds.height }}
        position={{ x: bounds.x, y: bounds.y }}
        onDragStop={(_e, data) => onBoundsChange({ ...bounds, x: data.x, y: data.y })}
        onResizeStop={(_e, _dir, ref, _delta, position) =>
          onBoundsChange({ width: ref.offsetWidth, height: ref.offsetHeight, x: position.x, y: position.y })
        }
        dragHandleClassName={styles.dragHandle}
        bounds="window"
        minWidth={320}
        minHeight={240}
        onClick={(e: React.MouseEvent) => e.stopPropagation()}
      >
        <GraphPanelContent
          diagnosis={diagnosis}
          mode="fullscreen"
          onToggleFullscreen={onToggleFullscreen}
          onClose={onClose}
          headClassName={styles.dragHandle}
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
      </Rnd>
    </div>
  );
}
