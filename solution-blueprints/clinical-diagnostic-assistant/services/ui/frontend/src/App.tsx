// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useEffect, useMemo, useState } from "react";
import styles from "./App.module.css";
import { Header } from "./components/Header/Header";
import { NotesSidebar } from "./components/NotesSidebar/NotesSidebar";
import { NoteViewer } from "./components/NoteViewer/NoteViewer";
import { PipelineOutput } from "./components/PipelineOutput/PipelineOutput";
import { GraphOverlay, type OverlayBounds } from "./components/GraphOverlay/GraphOverlay";
import { GraphColumn } from "./components/GraphColumn/GraphColumn";
import { AddNoteModal } from "./components/AddNoteModal/AddNoteModal";
import { useSystemHealth } from "./hooks/useSystemHealth";
import { useAnalyze } from "./hooks/useAnalyze";
import { useGraphPanelState } from "./hooks/useGraphPanelState";
import { SAMPLE_NOTES } from "./utils/sampleNotes";
import type { ClinicalNote } from "./utils/sampleNotes";
import { checkSufficiency } from "./utils/sufficiency";
import { sortDiagnosesByConfidence } from "./utils/diagnoses";
import { CollapsibleColumn } from "./components/CollapsibleColumn/CollapsibleColumn";
import { computeGridTemplate, loadCollapsedColumns, saveCollapsedColumns } from "./utils/collapsedColumns";
import type { CollapsedColumns } from "./utils/collapsedColumns";
import { computeClusterBadges, resolveLayer2ParentMap } from "./utils/graphClustering";

type GraphMode = "docked" | "fullscreen";

function defaultOverlayBounds(): OverlayBounds {
  const width = window.innerWidth * 0.96;
  const height = window.innerHeight * 0.96;
  return { width, height, x: (window.innerWidth - width) / 2, y: (window.innerHeight - height) / 2 };
}

export function App() {
  const health = useSystemHealth();
  const { state: analyze, run, showCached } = useAnalyze();

  const [notes, setNotes] = useState<ClinicalNote[]>(SAMPLE_NOTES);
  const [activeId, setActiveId] = useState<number | null>(SAMPLE_NOTES[0]?.id ?? null);
  const [analyzedIds, setAnalyzedIds] = useState<Set<number>>(new Set());
  const [modalOpen, setModalOpen] = useState(false);
  const [openGraphDiagnosisIndex, setOpenGraphDiagnosisIndex] = useState<number | null>(null);
  const [graphMode, setGraphMode] = useState<GraphMode>("docked");
  const [overlayBounds, setOverlayBounds] = useState<OverlayBounds | null>(null);
  const [collapsedColumns, setCollapsedColumns] = useState<CollapsedColumns>(() => loadCollapsedColumns());

  const activeNote = notes.find((n) => n.id === activeId) ?? null;

  useEffect(() => {
    if (activeId != null) showCached(activeId);
  }, [activeId, showCached]);

  // Closes any open graph whenever the active note changes or a fresh analysis
  // result arrives -- a stale index into a different note's diagnoses array would
  // otherwise show the wrong (or a nonexistent) diagnosis's graph. Also resets
  // graphMode so the next graph opened (for any diagnosis) starts docked, not
  // accidentally fullscreen from a prior session.
  useEffect(() => {
    // Deliberate "key changed" reset of graph-open state when the active note or
    // analysis result changes, not a rerender-triggered loop.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setOpenGraphDiagnosisIndex(null);
    setGraphMode("docked");
  }, [activeId, analyze.result]);

  useEffect(() => {
    saveCollapsedColumns(collapsedColumns);
  }, [collapsedColumns]);

  const sortedDiagnoses = useMemo(
    () => (analyze.result ? sortDiagnosesByConfidence(analyze.result.diagnoses) : []),
    [analyze.result],
  );
  const openGraphDiagnosis =
    openGraphDiagnosisIndex != null ? (sortedDiagnoses[openGraphDiagnosisIndex] ?? null) : null;

  const graphPanelState = useGraphPanelState(openGraphDiagnosis?.cui);

  // Hidden until /sys/health confirms the knowledge graph is deployed, so a
  // deployment without it never flashes the Graph column on load.
  const graphEnabled = health.neo4j !== "disabled" && health.neo4j !== "unknown";

  const activeInsufficient = useMemo(
    () => (activeNote ? !checkSufficiency(activeNote.text).sufficient : false),
    [activeNote],
  );

  async function handleAnalyze() {
    if (!activeNote) return;
    await run(activeNote.id, activeNote.text);
    setAnalyzedIds((prev) => new Set(prev).add(activeNote.id));
  }

  function toggleColumn(key: keyof CollapsedColumns) {
    setCollapsedColumns((prev) => ({ ...prev, [key]: !prev[key] }));
  }

  function handleCloseGraph() {
    setOpenGraphDiagnosisIndex(null);
    setGraphMode("docked");
    setOverlayBounds(null);
  }

  // Opening a graph from fully-closed collapses Cases+Note once (a one-time nudge to
  // make room) and ensures the Graph column itself is expanded. Switching between
  // diagnoses while a graph is already open only ensures the Graph column is
  // expanded -- it does NOT re-collapse Cases/Note, since the user is already in
  // "graph focus" and may have deliberately re-expanded them since.
  function handleToggleGraph(index: number) {
    if (openGraphDiagnosisIndex === index) {
      handleCloseGraph();
      return;
    }
    const freshOpen = openGraphDiagnosisIndex === null;
    setOpenGraphDiagnosisIndex(index);
    setCollapsedColumns((prev) =>
      freshOpen ? { ...prev, cases: true, note: true, graph: false } : { ...prev, graph: false },
    );
  }

  // Entering fullscreen collapses the (now-redundant) docked column so the same
  // content isn't rendered twice at once; leaving fullscreen re-expands it so the
  // graph is immediately visible again in the column.
  function handleToggleFullscreen() {
    const next: GraphMode = graphMode === "docked" ? "fullscreen" : "docked";
    setGraphMode(next);
    setCollapsedColumns((prev) => ({ ...prev, graph: next === "fullscreen" }));
  }

  // Bulk expand/collapse-all for the graph's indirect-connection clusters, driven by
  // the "Indirect" chip. Collapses everything if anything is expanded; otherwise
  // expands every cluster that's currently eligible to expand (computed against
  // "nothing expanded" so the full eligible set is used, not just what's visible
  // from some partially-expanded state).
  function handleToggleAllClusters() {
    if (graphPanelState.expandedClusters.size > 0) {
      graphPanelState.setExpandedClusters(new Set());
      return;
    }
    const parentMap = resolveLayer2ParentMap(openGraphDiagnosis?.supporting_subgraph?.layer2_edges ?? []);
    const eligibleParents = computeClusterBadges(
      new Set(openGraphDiagnosis?.supporting_subgraph?.layer1_nodes.map((n) => n.cui) ?? []),
      openGraphDiagnosis?.supporting_subgraph?.layer2_edges ?? [],
      parentMap,
      new Set(), // compute against "nothing expanded" to get the FULL eligible set
    ).map((b) => b.parentCui);
    graphPanelState.setExpandedClusters(new Set(eligibleParents));
  }

  function handleAddNote(title: string, text: string) {
    const id = Math.max(0, ...notes.map((n) => n.id)) + 1;
    const note: ClinicalNote = { id, title, meta: "New case", text };
    setNotes((prev) => [...prev, note]);
    setActiveId(id);
  }

  return (
    <div className={styles.app}>
      <Header health={health} />

      <div className={styles.layout} style={{ gridTemplateColumns: computeGridTemplate(collapsedColumns, graphEnabled) }}>
        <CollapsibleColumn label="Cases" collapsed={collapsedColumns.cases} onToggle={() => toggleColumn("cases")}>
          <NotesSidebar
            notes={notes}
            activeId={activeId}
            analyzedIds={analyzedIds}
            onSelect={setActiveId}
            onNew={() => setModalOpen(true)}
          />
        </CollapsibleColumn>

        <CollapsibleColumn label="Note" collapsed={collapsedColumns.note} onToggle={() => toggleColumn("note")}>
          <NoteViewer note={activeNote} analyze={analyze} onAnalyze={handleAnalyze} />
        </CollapsibleColumn>

        <CollapsibleColumn
          label="Results"
          collapsed={collapsedColumns.results}
          onToggle={() => toggleColumn("results")}
        >
          <PipelineOutput
            analyze={analyze}
            insufficient={activeInsufficient}
            onRetry={handleAnalyze}
            openGraphDiagnosisIndex={openGraphDiagnosisIndex}
            onToggleGraph={handleToggleGraph}
          />
        </CollapsibleColumn>

        {graphEnabled && (
          <GraphColumn
            diagnosis={graphMode === "docked" ? openGraphDiagnosis : null}
            collapsed={collapsedColumns.graph}
            onToggleCollapsed={() => toggleColumn("graph")}
            onToggleFullscreen={handleToggleFullscreen}
            onClose={handleCloseGraph}
            graphPanelState={graphPanelState}
            onToggleAllClusters={handleToggleAllClusters}
          />
        )}
      </div>

      {graphEnabled && openGraphDiagnosis && graphMode === "fullscreen" && (
        <GraphOverlay
          diagnosis={openGraphDiagnosis}
          bounds={overlayBounds ?? defaultOverlayBounds()}
          onBoundsChange={setOverlayBounds}
          onToggleFullscreen={handleToggleFullscreen}
          onClose={handleCloseGraph}
          graphPanelState={graphPanelState}
          onToggleAllClusters={handleToggleAllClusters}
        />
      )}

      <AddNoteModal open={modalOpen} onClose={() => setModalOpen(false)} onAdd={handleAddNote} />
    </div>
  );
}
