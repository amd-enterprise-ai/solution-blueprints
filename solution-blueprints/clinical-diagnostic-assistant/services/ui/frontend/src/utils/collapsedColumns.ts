// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

export interface CollapsedColumns {
  cases: boolean;
  note: boolean;
  results: boolean;
  graph: boolean;
}

export const DEFAULT_COLLAPSED_COLUMNS: CollapsedColumns = {
  cases: false,
  note: false,
  results: false,
  graph: true, // Graph column starts collapsed -- nothing is selected to show yet.
};

const STORAGE_KEY = "clinical-diagnostic-assistant:collapsedColumns";

/** Falls back to all-expanded (graph always collapsed) if localStorage is
 * unavailable, empty, or the stored value is malformed/stale. `graph` is never
 * read from storage -- see saveCollapsedColumns for why. */
export function loadCollapsedColumns(): CollapsedColumns {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return DEFAULT_COLLAPSED_COLUMNS;
    const parsed = JSON.parse(raw) as Partial<CollapsedColumns>;
    return {
      cases: Boolean(parsed.cases),
      note: Boolean(parsed.note),
      results: Boolean(parsed.results),
      graph: true, // never persisted -- always starts collapsed regardless of stored value
    };
  } catch {
    return DEFAULT_COLLAPSED_COLUMNS;
  }
}

/** Silently no-ops on failure (e.g. private-browsing quota, localStorage disabled by
 * policy) -- persistence is a nice-to-have, never worth crashing the app over.
 * `graph` is intentionally excluded from what's written: a reload also clears which
 * diagnosis/analysis was active, so there'd be nothing meaningful to restore the
 * graph column to -- it always starts collapsed instead (see loadCollapsedColumns). */
export function saveCollapsedColumns(state: CollapsedColumns): void {
  try {
    const { cases, note, results } = state;
    localStorage.setItem(STORAGE_KEY, JSON.stringify({ cases, note, results }));
  } catch {
    /* ignore */
  }
}

const CASES_WIDTH = "280px";
const COLLAPSED_WIDTH = "40px";

/** Builds the app grid's 4-track `grid-template-columns` (Cases 280px, then 1fr
 * each for Note/Results/Graph), shrinking any collapsed column's track to a fixed width so the
 * CSS grid reflows the freed space into the other (still 1fr) columns automatically.
 * Note/Results/Graph are all plain `1fr` when expanded, so CSS Grid already
 * redistributes freed space among however many of them are active with no special
 * casing needed. Cases is the one exception (a fixed 280px, not 1fr), which needs
 * an explicit "am I the only expanded column left" check to grow into the freed
 * space -- see the comment below. */
// Track order here must match the JSX child order of the 4 <CollapsibleColumn>-style
// elements in App.tsx (cases, note, results, graph) -- nothing enforces this pairing,
// so if a future change reorders or conditionally renders a column, update both.
// `showGraph: false` drops the Graph track entirely (App.tsx then omits the Graph
// column), for deployments where the knowledge graph is disabled.
export function computeGridTemplate(collapsed: CollapsedColumns, showGraph = true): string {
  // If Cases is the only column left expanded (all three others collapsed), it must
  // be allowed to grow past its normal fixed 280px -- otherwise nothing absorbs the
  // freed space and most of the viewport goes blank, contradicting the whole point
  // of collapsing a column. In every other expanded-Cases state, at least one of
  // Note/Results/Graph is still `1fr` and already absorbs the freed space, so Cases
  // stays a fixed 280px there.
  const graphCollapsed = !showGraph || collapsed.graph;
  const casesExpandedTrack =
    collapsed.note && collapsed.results && graphCollapsed ? "minmax(280px, 1fr)" : CASES_WIDTH;
  const casesTrack = collapsed.cases ? COLLAPSED_WIDTH : casesExpandedTrack;
  const noteTrack = collapsed.note ? COLLAPSED_WIDTH : "1fr";
  const resultsTrack = collapsed.results ? COLLAPSED_WIDTH : "1fr";
  if (!showGraph) return `${casesTrack} ${noteTrack} ${resultsTrack}`;
  const graphTrack = collapsed.graph ? COLLAPSED_WIDTH : "1fr";
  return `${casesTrack} ${noteTrack} ${resultsTrack} ${graphTrack}`;
}
