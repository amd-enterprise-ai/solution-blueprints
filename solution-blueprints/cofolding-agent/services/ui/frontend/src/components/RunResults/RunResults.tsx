// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useDeferredValue, useEffect, useId, useMemo, useState, type ReactNode } from "react";
import { useReload } from "../../hooks/useReload";
import type { Theme } from "../../hooks/useTheme";
import { callTool, download, jobFileUrl } from "../../lib/api";
import { sameFile, type Artifacts } from "../../lib/artifacts";
import { assetUrl } from "../../lib/assets";
import { fileName } from "../../lib/csv";
import { useJobOwners, useRunsKnown, useSessionRuns } from "../../hooks/useSessions";
import { canRetry, conversationJobs, isActive, parseJobs, resultsFile, toolError, type JobSummary } from "../../lib/jobs";
import { scopedJob } from "../../lib/jobScope";
import { openRunStructure, rowMetrics, rowMolecule, runStructurePanel } from "../../lib/jobStructures";
import type { MoleculeContext } from "../../lib/moleculePage";
import { loadRDKit, withMol } from "../../lib/rdkit";
import {
  defaultColumns,
  exportRows,
  filterRows,
  formatCell,
  parseRunResults,
  resultsSdf,
  resultsSheet,
  rowValues,
  runSeeds,
  sortRows,
  type ColumnRole,
  type RunRow,
  type RunTable,
  type SortKey,
} from "../../lib/runResults";
import { count } from "../../lib/format";
import { useFocusedRun } from "../../lib/workbenchBus";
import { DownloadIcon, ExportButtons, TextButton } from "../DataTable/ExportButtons";
import { ContinueRun } from "../JobsPanel/ContinueRun";
import { RefreshButton } from "../RefreshButton/RefreshButton";
import { MoleculeThumb, StructureButton } from "../MoleculeTable/MoleculeTable";
import { StarButton } from "../Shortlist/StarButton";

interface Props {
  artifacts: Artifacts;
  theme: Theme;
  sessionId: string | null;
  onOpenMolecule?: (smiles: string, context?: MoleculeContext) => void;
  onAsk?: (prompt: string) => void;
}

const ROW_HEIGHT = 44;
/** Rows drawn above and below the visible ones, so a fast scroll does not show blanks. */
const OVERSCAN = 6;
/** A running job's CSV grows by one batch per step; re-read it this often. */
const REFRESH_MS = 60_000;
const NUMBER_WIDTH = 84;
const THUMB_WIDTH = 64 + 24;

const ROLE_LABEL: Record<ColumnRole, string> = {
  total: "Score",
  step: "Step",
  component: "Components",
  raw: "Raw values",
  structure: "Structure",
  meta: "Component details",
  likelihood: "Likelihoods",
  state: "SMILES state",
  text: "Text",
};
const ROLE_ORDER: ColumnRole[] = ["total", "step", "component", "raw", "meta", "likelihood", "state", "text"];

interface Loaded {
  id: string;
  table: RunTable | null;
  error: string | null;
}

const errorText = (error: unknown) => (error instanceof Error ? error.message : String(error));

/**
 * Every molecule a REINVENT run generated, with each score component, the
 * failures marked, and for a cofolding run the predicted complex of each
 * row. Read from the run's results CSV; drawn as a virtual list so a run of
 * tens of thousands of rows scrolls as fast as one of ten.
 */
export function RunResults({ artifacts, theme, sessionId, onOpenMolecule, onAsk }: Props) {
  const [jobs, setJobs] = useState<JobSummary[] | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const focused = useFocusedRun();
  const sessionRuns = useSessionRuns(sessionId);
  const owners = useJobOwners();
  const known = useRunsKnown();
  const scoped = useMemo(() => {
    // Until the list says who launched what, no job: the newest of all is often another conversation's.
    if (!jobs || known === null) return null;
    return scopedJob(jobs, known ? conversationJobs(jobs, sessionRuns, focused, owners, sessionId).own : jobs, focused);
  }, [jobs, known, sessionRuns, focused, owners, sessionId]);
  const job = scoped?.type === "optimization" ? scoped : null;
  const runId = job?.id ?? null;

  const { tick, refresh, reload, reloading, updatedAt, failed, track } = useReload();
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const current = loaded && loaded.id === runId ? loaded : null;
  const table = current?.table ?? null;

  const [sort, setSort] = useState<{ key: SortKey; desc: boolean } | null>(null);
  const [query, setQuery] = useState("");
  const deferredQuery = useDeferredValue(query);
  const [minScore, setMinScore] = useState("");
  const [showFailed, setShowFailed] = useState(true);
  const [unique, setUnique] = useState(false);
  const [columnsFor, setColumnsFor] = useState<{ runId: string | null; keys: Set<string> } | null>(null);
  const [selectedFor, setSelectedFor] = useState<{ runId: string | null; ids: Set<number> }>({ runId, ids: new Set() });
  const [topN, setTopN] = useState(50);
  const [menu, setMenu] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [scroller, setScroller] = useState<HTMLDivElement | null>(null);
  const [scrollTop, setScrollTop] = useState(0);
  const [viewport, setViewport] = useState(600);
  const [continuing, setContinuing] = useState<string | null>(null);

  if (selectedFor.runId !== runId) setSelectedFor({ runId, ids: new Set() });
  const selected = selectedFor.ids;
  const seeds = useMemo(() => (table ? runSeeds(table) : undefined), [table]);
  const session = sessionId ?? "new";

  useEffect(() => {
    let cancelled = false;
    const work = callTool("list_jobs")
      .then(({ result }) => {
        if (cancelled) return true;
        const error = toolError(result);
        setListError(error);
        if (!error) setJobs(parseJobs(result));
        return !error;
      })
      .catch((error: unknown) => {
        if (!cancelled) setListError(errorText(error));
        return false;
      });
    track(tick, work);
    return () => {
      cancelled = true;
    };
  }, [sessionId, tick, track]);

  const file = job ? resultsFile(job) : null;
  useEffect(() => {
    if (!runId || !file) return;
    let cancelled = false;
    const work = fetch(jobFileUrl(runId, file))
      .then(async (response) => {
        if (cancelled) return true;
        if (!response.ok) {
          setLoaded({ id: runId, table: null, error: response.status === 404 ? "No results yet: REINVENT writes the CSV after the first step." : `HTTP ${response.status}` });
          return response.status === 404;
        }
        const text = await response.text();
        if (!cancelled) setLoaded({ id: runId, table: parseRunResults(text), error: null });
        return true;
      })
      .catch((error: unknown) => {
        if (!cancelled) setLoaded({ id: runId, table: null, error: errorText(error) });
        return false;
      });
    track(tick, work);
    return () => {
      cancelled = true;
    };
  }, [runId, file, tick, track]);

  const running = job ? isActive(job.state) : false;
  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => {
      if (!document.hidden) refresh();
    }, REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [running, refresh]);

  useEffect(() => {
    if (!scroller) return;
    const observer = new ResizeObserver(([entry]) => setViewport(entry.contentRect.height));
    observer.observe(scroller);
    return () => observer.disconnect();
  }, [scroller]);

  const totalAt = table ? table.columns.findIndex((c) => c.role === "total") : -1;
  const sortKey: SortKey = sort?.key ?? (totalAt >= 0 ? totalAt : "smiles");
  const sortDesc = sort ? sort.desc : totalAt >= 0;
  const min = minScore.trim() === "" ? null : Number(minScore);
  const minValue = min !== null && Number.isFinite(min) ? min : null;
  // With no failed rows the filter is off in effect, so a later choice does not hide what arrives.
  const failedShown = (table?.failed ?? 0) > 0 && showFailed;
  const rows = useMemo(
    () => (table ? sortRows(filterRows(table, { query: deferredQuery, minScore: minValue, showFailed: failedShown, unique }), sortKey, sortDesc) : []),
    [table, deferredQuery, minValue, failedShown, unique, sortKey, sortDesc],
  );

  const visibleKeys = columnsFor && columnsFor.runId === runId ? columnsFor.keys : table ? defaultColumns(table) : new Set<string>();
  const shownColumns = table ? table.columns.map((column, index) => ({ column, index })).filter(({ column }) => visibleKeys.has(column.key)) : [];
  const hasStructures = table ? table.structureColumn >= 0 && table.rows.some((r) => r.structure) : false;
  const failures = (table?.failed ?? 0) > 0;
  // The complex right after the structure: a run has a dozen score columns, and the last of them is off screen.
  const template = ["24px", `${THUMB_WIDTH}px`, ...(hasStructures ? ["56px"] : []), ...shownColumns.map(() => `${NUMBER_WIDTH}px`), failures ? "minmax(140px,1fr)" : "minmax(0,1fr)"].join(" ");
  const minWidth = 24 + THUMB_WIDTH + (hasStructures ? 56 : 0) + shownColumns.length * NUMBER_WIDTH + (failures ? 140 : 0) + 16;

  const first = Math.max(0, Math.floor(scrollTop / ROW_HEIGHT) - OVERSCAN);
  const last = Math.min(rows.length, Math.ceil((scrollTop + viewport) / ROW_HEIGHT) + OVERSCAN);
  const windowRows = rows.slice(first, last);

  function toggleSort(key: SortKey, numeric: boolean) {
    setSort(sortKey === key ? { key, desc: !sortDesc } : { key, desc: numeric });
  }

  function toggleColumn(key: string) {
    const keys = new Set(visibleKeys);
    if (keys.has(key)) keys.delete(key);
    else keys.add(key);
    setColumnsFor({ runId, keys });
  }

  function toggleRow(id: number) {
    const ids = new Set(selected);
    if (ids.has(id)) ids.delete(id);
    else ids.add(id);
    setSelectedFor({ runId, ids });
  }

  const allSelected = rows.length > 0 && rows.every((r) => selected.has(r.id));
  const exported = useMemo(() => exportRows(rows, selected), [rows, selected]);
  const sdfRows = useMemo(() => (selected.size ? exported : rows.filter((r) => !r.failure).slice(0, topN)), [selected, exported, rows, topN]);
  const nothingToExport = selected.size && !exported.length ? "The filters hide all the selected rows. Change the filters or the selection." : !rows.length ? "No rows are shown." : null;
  const hiddenSelected = selected.size - exported.length;
  const nothingForSdf = nothingToExport ?? (sdfRows.length ? null : "All the rows shown failed.");
  const noticeId = useId();
  const failedReasonId = useId();
  // Only beside the export buttons: without a table there is nothing to export from.
  const exportNotice = !table ? null : (nothingForSdf ?? (hiddenSelected > 0 ? `The filters hide ${count(hiddenSelected, "selected row")}. Exports do not include them.` : null));

  async function saveSdf() {
    if (!table || !runId || !sdfRows.length) return;
    try {
      const rdkit = await loadRDKit();
      const sdf = resultsSdf(table, sdfRows, (smiles) => withMol(rdkit, smiles, (mol) => mol.get_molblock()), (row) => `${runId} step ${row.step ?? "?"} row ${row.id + 1}`);
      download(fileName(`${runId} ${selected.size ? "selected" : `top ${sdfRows.length}`}`, "sdf"), sdf, "chemical/x-mdl-sdfile");
    } catch (error) {
      setNotice(`Could not write the SD file: ${errorText(error)}`);
    }
  }

  function openStructure(row: RunRow) {
    if (!row.structure || !runId || !table) return;
    const panel = runStructurePanel(row.structure, row.smiles || null, runId, row.step, rowMetrics(table, row));
    if (!panel) {
      setNotice(`${row.structure} is not on the shared volume, so the viewer cannot load it.`);
      return;
    }
    openRunStructure(session, panel, artifacts.structures.some(({ item }) => sameFile(item.path, panel.path)));
  }

  if (jobs === null) {
    return <Centered>{listError ? <p style={{ color: "var(--color-accent)" }}>Could not load the runs: {listError}</p> : <p className="text-faint">Loading runs…</p>}</Centered>;
  }
  if (!job) {
    return (
      <Centered>
        <p className="text-muted">{scoped ? "Results are for optimization runs." : "No job in this conversation yet."}</p>
      </Centered>
    );
  }

  return (
    <div className="flex h-full min-h-0 flex-col text-[0.8125rem]">
      <div className="border-subtle flex shrink-0 flex-wrap items-center gap-x-2 gap-y-1 border-b px-3 py-1.5">
        {table && (
          <span className="text-faint tabular-nums">
            {rows.length === table.rows.length ? count(table.rows.length, "molecule") : `${rows.length.toLocaleString()} of ${count(table.rows.length, "molecule")}`}
            {table.failed > 0 && <span style={{ color: "var(--color-accent)" }}> · {table.failed.toLocaleString()} failed</span>}
            {running && " · live"}
          </span>
        )}
        {listError && (
          <span role="alert" style={{ color: "var(--color-accent)" }}>
            Could not read the runs: {listError}
          </span>
        )}
        <RefreshButton onClick={reload} busy={reloading} updatedAt={updatedAt} failed={failed} label="Reload" title="Reload the results" />
        {canRetry(job) && (
          <TextButton
            title={job.hasCheckpoint ? "Run more steps from this run's checkpoint (asks first)" : "Start this run over; it saved no checkpoint (asks first)"}
            tone="run"
            onClick={() => setContinuing(continuing === job.id ? null : job.id)}
          >
            {job.hasCheckpoint ? "Continue…" : "Restart…"}
          </TextButton>
        )}
        <span className="ml-auto flex items-center gap-0.5">
          {table && (
            <>
              <ExportButtons name={`${job.id} ${selected.size ? "selected" : "results"}`} sheet={() => resultsSheet(table, exported)}
                scope={selected.size ? `the ${count(exported.length, "selected row")}` : `the ${count(rows.length, "row")} shown`}
                empty={nothingToExport}
                emptyId={noticeId}
              />
              <TextButton
                title={nothingForSdf ?? (selected.size ? `Download the ${count(exported.length, "selected molecule")} as an SD file` : `Download the top ${count(sdfRows.length, "scored molecule")} shown as an SD file`)}
                disabled={Boolean(nothingForSdf)}
                describedBy={noticeId}
                onClick={() => void saveSdf()}
              >
                <DownloadIcon /> SDF {selected.size ? `(${exported.length.toLocaleString()})` : `top`}
              </TextButton>
              {!selected.size && (
                <input
                  type="number"
                  min={1}
                  max={10000}
                  value={topN}
                  onChange={(event) => setTopN(Math.max(1, Math.min(10000, Number(event.target.value) || 1)))}
                  aria-label="How many top molecules to write"
                  className="bg-sunken border-subtle w-12 rounded border px-1 py-0.5 text-[0.75rem] tabular-nums outline-none"
                />
              )}
            </>
          )}
        </span>
      </div>

      {exportNotice && (
        <p className="border-subtle text-muted flex shrink-0 flex-wrap items-center gap-x-2 gap-y-1 border-b px-3 py-1">
          <span id={noticeId} className="min-w-0 flex-[1_1_16rem]">
            {exportNotice}
          </span>
          {hiddenSelected > 0 && <TextButton onClick={() => setSelectedFor({ runId, ids: new Set() })}>Clear selection</TextButton>}
        </p>
      )}

      {continuing === job.id && canRetry(job) && (
        <div className="shrink-0 px-3 pb-2">
          <ContinueRun key={job.id} job={job} seeds={seeds} running={jobs.find((j) => j.type === "optimization" && isActive(j.state)) ?? null} onClose={() => setContinuing(null)} onAsk={onAsk} />
        </div>
      )}

      {table && (
        <div className="border-subtle flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1 border-b px-3 py-1.5">
          <input
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Filter SMILES, scaffold, failure"
            aria-label="Filter rows"
            className="bg-sunken border-subtle focus:border-strong min-w-0 flex-[1_1_12rem] rounded-md border px-2 py-1 text-[0.8125rem] outline-none"
          />
          <label className="text-muted flex items-center gap-1">
            Score ≥
            <input
              type="number"
              step={0.05}
              value={minScore}
              onChange={(event) => setMinScore(event.target.value)}
              placeholder="any"
              aria-label="Minimum score"
              className="bg-sunken border-subtle w-14 rounded-md border px-1.5 py-1 text-[0.8125rem] tabular-nums outline-none"
            />
          </label>
          <Toggle
            checked={failedShown}
            onChange={setShowFailed}
            disabled={table.failed === 0}
            describedBy={failedReasonId}
            title={table.failed > 0 ? "Show the failed rows: invalid SMILES, duplicates, no total score, or a score component with no value." : "This run has no failed rows."}
          >
            Failed{table.failed > 0 ? ` ${table.failed.toLocaleString()}` : ""}
          </Toggle>
          {table.failed === 0 && (
            <span id={failedReasonId} className="text-muted">
              none failed
            </span>
          )}
          <Toggle
            checked={unique}
            onChange={setUnique}
            title="Show one row for each SMILES: the highest total score among the rows that the other filters show."
          >
            Unique
          </Toggle>
          <div className="relative">
            <button
              type="button"
              onClick={() => setMenu((open) => !open)}
              aria-haspopup="menu"
              aria-expanded={menu}
              className="text-muted hover:text-body hover:bg-inset cursor-pointer rounded px-1.5 py-0.5"
            >
              Columns {shownColumns.length}/{table.columns.length} ▾
            </button>
            {menu && (
              <>
                <button type="button" aria-label="Close menu" tabIndex={-1} className="fixed inset-0 z-30 cursor-default" onClick={() => setMenu(false)} />
                <div role="menu" className="bg-raised border-subtle shadow-card absolute top-full right-0 z-40 mt-1 max-h-80 w-64 overflow-y-auto rounded-lg border py-1">
                  {ROLE_ORDER.map((role) => {
                    const group = table.columns.filter((c) => c.role === role);
                    if (!group.length) return null;
                    return (
                      <div key={role} className="py-0.5">
                        <p className="text-faint px-3 pt-1 text-[0.75rem] font-semibold tracking-wider uppercase">{ROLE_LABEL[role]}</p>
                        {group.map((c) => (
                          <label key={c.key} className="hover:bg-sunken flex cursor-pointer items-center gap-2 px-3 py-1" title={c.key}>
                            <input type="checkbox" checked={visibleKeys.has(c.key)} onChange={() => toggleColumn(c.key)} className="accent-[var(--text-body)]" />
                            <span className="truncate">{c.label}</span>
                          </label>
                        ))}
                      </div>
                    );
                  })}
                  <button type="button" onClick={() => setColumnsFor(null)} className="text-muted hover:text-body w-full cursor-pointer px-3 py-1 text-left">
                    Reset columns
                  </button>
                </div>
              </>
            )}
          </div>
        </div>
      )}

      {notice && (
        <p className="border-subtle flex shrink-0 items-center gap-2 border-b px-3 py-1" style={{ boxShadow: "inset 2px 0 0 var(--color-warn)" }}>
          <span className="text-muted min-w-0 flex-1">{notice}</span>
          <button type="button" onClick={() => setNotice(null)} aria-label="Dismiss" className="text-faint hover:text-body cursor-pointer">
            ×
          </button>
        </p>
      )}

      {!current ? (
        <Centered>
          <p className="text-faint">Loading results…</p>
        </Centered>
      ) : current.error || !table ? (
        <Centered>
          <p className="text-muted max-w-sm">{current.error ?? "No results."}</p>
        </Centered>
      ) : (
        <div ref={setScroller} onScroll={(event) => setScrollTop(event.currentTarget.scrollTop)} className="relative min-h-0 flex-1 overflow-auto">
          <div style={{ minWidth }}>
            <div
              role="row"
              className="bg-raised border-subtle text-muted sticky top-0 z-10 grid items-center border-b font-medium"
              style={{ gridTemplateColumns: template, height: 32 }}
            >
              <span className="grid place-items-center">
                <input
                  type="checkbox"
                  checked={allSelected}
                  onChange={() => setSelectedFor({ runId, ids: allSelected ? new Set() : new Set(rows.map((r) => r.id)) })}
                  aria-label="Select every row shown"
                  className="accent-[var(--text-body)]"
                />
              </span>
              <span />
              {hasStructures && <span className="px-2">Complex</span>}
              {shownColumns.map(({ column, index }) => (
                <SortHeader
                  key={column.key}
                  label={column.label}
                  title={column.key}
                  align="right"
                  active={sortKey === index}
                  desc={sortDesc}
                  onClick={() => toggleSort(index, column.numeric)}
                />
              ))}
              <span className="px-2">{failures ? "Failure" : ""}</span>
            </div>
            {rows.length === 0 ? (
              <p className="text-faint py-10 text-center">No rows match.</p>
            ) : (
              <div className="relative" style={{ height: rows.length * ROW_HEIGHT }}>
                {windowRows.map((row, i) => (
                  <Row
                    key={row.id}
                    row={row}
                    top={(first + i) * ROW_HEIGHT}
                    template={template}
                    columns={shownColumns.map(({ column, index }) => ({ index, integer: column.integer }))}
                    sortedBy={typeof sortKey === "number" ? sortKey : -1}
                    selected={selected.has(row.id)}
                    onToggle={() => toggleRow(row.id)}
                    theme={theme}
                    structureColumn={hasStructures}
                    onOpenStructure={() => openStructure(row)}
                    onOpen={onOpenMolecule && row.smiles ? () => onOpenMolecule(row.smiles, rowMolecule(table, row, job.id, job)) : undefined}
                    star={<StarButton smiles={row.smiles} source={job.id} session={session} values={() => numbersOf(rowValues(table, row))} />}
                  />
                ))}
              </div>
            )}
          </div>
        </div>
      )}

    </div>
  );
}

function numbersOf(values: Record<string, number | null>): Record<string, number> {
  return Object.fromEntries(Object.entries(values).filter((entry): entry is [string, number] => entry[1] !== null));
}

function Row({
  row,
  top,
  template,
  columns,
  sortedBy,
  selected,
  onToggle,
  theme,
  structureColumn,
  onOpenStructure,
  onOpen,
  star,
}: {
  row: RunRow;
  top: number;
  template: string;
  columns: { index: number; integer: boolean }[];
  sortedBy: number;
  selected: boolean;
  onToggle: () => void;
  theme: Theme;
  structureColumn: boolean;
  onOpenStructure: () => void;
  /** Opens the molecule's page. */
  onOpen?: () => void;
  star: ReactNode;
}) {
  const url = row.structure ? assetUrl(row.structure) : null;
  return (
    <div
      role="row"
      onClick={onOpen}
      title={onOpen ? "Open the molecule" : undefined}
      className={`border-subtle absolute inset-x-0 grid items-center border-b ${onOpen ? "cursor-pointer" : ""} ${selected ? "bg-inset" : "hover:bg-sunken"} ${row.failure ? "text-faint" : ""}`}
      style={{ top, height: ROW_HEIGHT, gridTemplateColumns: template, boxShadow: row.failure ? "inset 2px 0 0 var(--color-accent)" : undefined }}
    >
      <span className="grid place-items-center" onClick={(event) => event.stopPropagation()}>
        <input type="checkbox" checked={selected} onChange={onToggle} aria-label={`Select row ${row.id + 1}`} className="accent-[var(--text-body)]" />
      </span>
      <span className="h-full py-0.5">
        <MoleculeThumb smiles={row.smiles} theme={theme} width={64} height={ROW_HEIGHT - 4} dim={!!row.failure} actions={row.smiles ? star : null} />
      </span>
      {structureColumn && (
        <span className="flex items-center" onClick={(event) => event.stopPropagation()}>
          {row.structure && (
            <>
              <StructureButton onClick={onOpenStructure} title={`Show ${row.structure} in the viewer`} />
              {url && (
                <a href={url} download title="Download the structure file" className="text-faint hover:text-body rounded p-1" aria-label="Download the structure file">
                  <DownloadIcon />
                </a>
              )}
            </>
          )}
        </span>
      )}
      {columns.map(({ index, integer }) => (
        <span key={index} className={`truncate px-2 text-right font-mono tabular-nums ${index === sortedBy ? "text-body font-semibold" : ""}`}>
          {formatCell(row.cells[index], integer)}
        </span>
      ))}
      <span className="truncate px-2 text-[0.75rem]" style={{ color: "var(--color-accent)" }} title={row.failure || undefined}>
        {row.failure}
      </span>
    </div>
  );
}

function SortHeader({ label, title, active, desc, align, onClick }: { label: string; title?: string; active: boolean; desc: boolean; align?: "right"; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      title={title ? `${title} · click to sort` : "Click to sort"}
      aria-sort={active ? (desc ? "descending" : "ascending") : undefined}
      className={`hover:text-body flex h-full min-w-0 cursor-pointer items-center gap-0.5 px-2 ${align === "right" ? "justify-end text-right" : "text-left"} ${active ? "text-body" : ""}`}
    >
      <span className="line-clamp-2 leading-tight break-words">{label}</span>
      {active && <span className="shrink-0 text-[0.6875rem]">{desc ? "▼" : "▲"}</span>}
    </button>
  );
}

/**
 * `describedBy`: id of the visible text that says why the toggle is disabled. Nothing but the
 * label goes inside the <label>, or the text would become part of the checkbox's name.
 */
function Toggle({
  checked,
  onChange,
  title,
  disabled,
  describedBy,
  children,
}: {
  checked: boolean;
  onChange: (value: boolean) => void;
  title?: string;
  disabled?: boolean;
  describedBy?: string;
  children: ReactNode;
}) {
  return (
    <label className={`text-muted flex items-center gap-1 ${disabled ? "cursor-default opacity-40" : "cursor-pointer"}`} title={title}>
      <input
        type="checkbox"
        checked={checked}
        disabled={disabled}
        aria-describedby={disabled ? describedBy : undefined}
        onChange={(event) => onChange(event.target.checked)}
        className="accent-[var(--text-body)]"
      />
      {children}
    </label>
  );
}

function Centered({ children }: { children: ReactNode }) {
  return <div className="flex flex-1 flex-col items-center justify-center gap-2 p-6 text-center text-xs">{children}</div>;
}
