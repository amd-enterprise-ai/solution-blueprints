// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { memo, useCallback, useMemo, useEffect, useRef, useState } from "react";
import * as echarts from "echarts";
import DOMPurify from "dompurify";
import { marked } from "marked";
import { useAppSelector, useAppDispatch } from "../store";
import {
  selectMainLocationId,
  selectTimeRange,
} from "../features/app/appSelectors";
import {
  setTimeRange,
  RANGE_LABELS,
} from "../features/app/appSlice";
import type { TimeRange } from "../features/app/appSlice";
import { AnimatedNumber } from "../hooks/AnimatedNumber";
import { useAnalytics } from "../hooks/useAnalytics";
import type { TrendZone } from "../hooks/useAnalytics";
import { useHotspotConfig } from "../hooks/useHotspotConfig";
import { useLocationsByCity } from "../hooks/useLocationsByCity";
import { API_BASE } from "../lib/runtimeConfig";
import { AgentStepper } from "./AgentStepper";
import type { AgentTraceStep } from "./AgentStepper";
import "../styles/components/PlanningPanel.css";

const TIME_RANGE_KEYS: TimeRange[] = ["day", "week", "month"];
// Days in each range, counting today, as the trend chart counts them.
const RANGE_DAYS: Record<TimeRange, number> = { day: 1, week: 7, month: 30 };
// The longest range the API accepts for a report: the period the database keeps.
const REPORT_MAX_DAYS = 90;

// The date `days` days before today. The API reads report dates as UTC days.
function isoDaysAgo(days: number): string {
  const d = new Date();
  d.setUTCDate(d.getUTCDate() - days);
  return d.toISOString().slice(0, 10);
}

const MONO = "Geist Mono Variable";
const SANS = "'Inter Variable', sans-serif";
const CONDENSED = "'Barlow Condensed', sans-serif";
// Zone series colors, reused in order when there are more zones than colors.
const ZONE_COLORS = ["#ED1C24", "#F26522", "#007C97", "#8B5CF6", "#22C55E"];

const STATUS_POLL_LIMIT = 120;
const STATUS_POLL_MS = 2000;
const STATUS_FAILURE_LIMIT = 3;

// Every link in the report opens in a new tab without access to this window.
const reportPurifier = DOMPurify(window);
reportPurifier.addHook("afterSanitizeAttributes", (node) => {
  if (node.nodeName === "A") {
    node.setAttribute("target", "_blank");
    node.setAttribute("rel", "noopener noreferrer");
  }
});

// FastAPI reports errors as {"detail": "..."}, or a list of {"msg": "..."} entries for
// request validation errors.
async function errorDetail(res: Response, fallback: string): Promise<string> {
  try {
    const body = (await res.json()) as { detail?: unknown };
    if (typeof body.detail === "string") return body.detail;
    if (Array.isArray(body.detail)) {
      const messages = body.detail
        .map((item) => (typeof item?.msg === "string" ? item.msg : ""))
        .filter(Boolean);
      if (messages.length > 0) return messages.join("; ");
    }
  } catch {
    // Not a JSON body.
  }
  return fallback;
}

function wait(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const timer = window.setTimeout(resolve, ms);
    signal.addEventListener(
      "abort",
      () => {
        window.clearTimeout(timer);
        resolve();
      },
      { once: true },
    );
  });
}


function EChart({
  option,
  height,
}: {
  option: echarts.EChartsOption;
  height: number;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const instRef = useRef<echarts.ECharts | null>(null);

  useEffect(() => {
    if (!ref.current) return;
    const inst = echarts.init(ref.current, undefined, { renderer: "canvas" });
    instRef.current = inst;
    const ro = new ResizeObserver(() => inst.resize());
    ro.observe(ref.current);
    return () => {
      ro.disconnect();
      inst.dispose();
    };
  }, []);

  useEffect(() => {
    instRef.current?.setOption(option, { notMerge: true });
  }, [option]);

  return <div ref={ref} style={{ height }} />;
}

function LiveBadge() {
  return (
    <span className="live-badge">
      <span className="live-badge__dot" />
      LIVE
    </span>
  );
}

function PatternHeatmap({ heatmap }: { heatmap: number[][] | null }) {
  const option = useMemo<echarts.EChartsOption | null>(() => {
    if (!heatmap) return null;
    const heatmapData: number[][] = [];
    for (let d = 0; d < 7; d++)
      for (let h = 0; h < 24; h++)
        heatmapData.push([h, d, Math.round(heatmap[d]?.[h] ?? 0)]);
    const axisColor = "#8A8B8E";
    return {
      tooltip: {
        position: "top",
        backgroundColor: "rgba(14,14,17,.92)",
        borderColor: "#1E1E22",
        textStyle: { color: "#F0F0F0", fontFamily: SANS, fontSize: 11 },
        formatter: (params: unknown) => {
          const p = params as { value: number[] };
          const days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
          return `<span style="font-family:${MONO};font-weight:600">${p.value[2]}%</span> density<br/>${days[p.value[1]]} ${p.value[0]}:00`;
        },
      },
      grid: { left: 44, right: 14, top: 14, bottom: 28 },
      xAxis: {
        type: "category",
        data: Array.from({ length: 24 }, (_, i) => `${i}h`),
        splitArea: { show: false },
        axisLabel: {
          fontSize: 9,
          fontFamily: MONO,
          color: axisColor,
          interval: 3,
        },
        axisLine: { show: false },
        axisTick: { show: false },
      },
      yAxis: {
        type: "category",
        data: ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
        axisLabel: {
          fontSize: 9,
          fontFamily: CONDENSED,
          color: axisColor,
        },
        axisLine: { show: false },
        axisTick: { show: false },
      },
      visualMap: {
        min: 0,
        max: 100,
        show: false,
        inRange: {
          color: [
            "#1A2332",
            "#134E5E",
            "#1B8A7A",
            "#E8742A",
            "#ED1C24",
          ],
        },
      },
      series: [
        {
          type: "heatmap",
          data: heatmapData,
          itemStyle: {
            borderWidth: 2,
            borderColor: "#151518",
            borderRadius: 3,
          },
          emphasis: {
            itemStyle: {
              borderColor: "#F0F0F0",
              borderWidth: 1,
              shadowBlur: 6,
              shadowColor: "rgba(237,28,36,0.25)",
            },
          },
        },
      ],
      backgroundColor: "transparent",
    };
  }, [heatmap]);

  return (
    <div className="chart-card">
      <div className="chart-card__head">
        <div className="chart-card__titles">
          <span className="chart-card__title">Weekly Crowd Pattern</span>
          <span className="chart-sub">Average density by hour &amp; day</span>
        </div>
      </div>
      {option ? (
        <EChart option={option} height={188} />
      ) : (
        <div className="chart-placeholder" style={{ height: 188 }}>
          No data
        </div>
      )}
      <div className="heatmap-legend">
        <span>Low</span>
        <div className="legend-gradient" />
        <span>High</span>
      </div>
    </div>
  );
}

const ZoneFilter = memo(function ZoneFilter({
  zones,
  selected,
  onChange,
}: {
  zones: TrendZone[];
  selected: Set<string>;
  onChange: (next: Set<string>) => void;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const wrapRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const handler = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, [open]);

  const toggleOpen = () => {
    if (!open) setQuery("");
    setOpen(!open);
  };

  const allSelected = selected.size === 0;
  const lowerQ = query.toLowerCase();
  const filtered = query
    ? zones.filter((z) => z.zone_name.toLowerCase().includes(lowerQ))
    : zones;

  const toggle = useCallback(
    (id: string) => {
      // "All zones" is stored as an empty set, so a change from it starts from every zone.
      const next = allSelected
        ? new Set(zones.map((z) => z.zone_id))
        : new Set(selected);
      next.delete("__none__");
      if (next.has(id)) {
        next.delete(id);
      } else {
        next.add(id);
      }
      if (next.size === 0) {
        onChange(new Set(["__none__"]));
      } else if (next.size === zones.length) {
        onChange(new Set());
      } else {
        onChange(next);
      }
    },
    [allSelected, selected, onChange, zones],
  );

  const selectAll = useCallback(() => onChange(new Set()), [onChange]);
  const clearAll = useCallback(
    () => onChange(new Set(["__none__"])),
    [onChange],
  );

  const isNone = selected.has("__none__");
  const visibleCount = isNone ? 0 : selected.size;
  const label = allSelected
    ? "All zones"
    : isNone
      ? "None selected"
      : `${visibleCount} of ${zones.length}`;

  return (
    <div className="zone-filter" ref={wrapRef}>
      <button
        className="zone-filter__trigger"
        onClick={toggleOpen}
        type="button"
      >
        {label}
        <span className={`zone-filter__caret${open ? " is-open" : ""}`}>
          &#9662;
        </span>
      </button>
      {open && (
        <div className="zone-filter__dropdown">
          <input
            className="zone-filter__search"
            placeholder="Search zones…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            autoFocus
          />
          <div className="zone-filter__actions">
            <button type="button" onClick={selectAll}>
              All
            </button>
            <button type="button" onClick={clearAll}>
              Clear
            </button>
          </div>
          <div className="zone-filter__list">
            {filtered.map((z) => {
              const checked =
                allSelected || (!isNone && selected.has(z.zone_id));
              const dotColor =
                ZONE_COLORS[zones.indexOf(z) % ZONE_COLORS.length];
              return (
                <label key={z.zone_id} className="zone-filter__item">
                  <input
                    type="checkbox"
                    checked={checked}
                    onChange={() => toggle(z.zone_id)}
                  />
                  <span
                    className="zone-filter__dot"
                    style={{ background: dotColor }}
                  />
                  <span className="zone-filter__name">{z.zone_name}</span>
                </label>
              );
            })}
            {filtered.length === 0 && (
              <span className="zone-filter__empty">No matches</span>
            )}
          </div>
        </div>
      )}
    </div>
  );
});

function TrendChart({
  zones,
  labels,
  timeRange,
}: {
  zones: TrendZone[];
  labels: string[];
  timeRange: TimeRange;
}) {
  const [selectedZones, setSelectedZones] = useState<Set<string>>(
    new Set(),
  );

  const visibleZones = useMemo(() => {
    if (selectedZones.size === 0) return zones;
    if (selectedZones.has("__none__")) return [];
    return zones.filter((z) => selectedZones.has(z.zone_id));
  }, [zones, selectedZones]);

  const option = useMemo<echarts.EChartsOption>(() => {
    const N = labels.length;
    const axisColor = "#8A8B8E";
    const gridColor = "rgba(30,30,34,.8)";

    const series = visibleZones.map((z) => {
      const idx = zones.indexOf(z);
      const color = ZONE_COLORS[idx % ZONE_COLORS.length];
      const rgb = color.replace("#", "");
      const r = parseInt(rgb.slice(0, 2), 16);
      const g = parseInt(rgb.slice(2, 4), 16);
      const b = parseInt(rgb.slice(4, 6), 16);
      return {
        name: z.zone_name,
        type: "line" as const,
        data: z.data,
        lineStyle: { color, width: 1.5 },
        itemStyle: { color },
        areaStyle: {
          color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
            { offset: 0, color: `rgba(${r},${g},${b},0.06)` },
            { offset: 0.7, color: `rgba(${r},${g},${b},0.01)` },
            { offset: 1, color: `rgba(${r},${g},${b},0)` },
          ]),
        },
        symbol: "none",
        smooth: 0.35,
      };
    });

    return {
      tooltip: {
        trigger: "axis",
        backgroundColor: "rgba(14,14,17,.92)",
        borderColor: "#1E1E22",
        textStyle: { color: "#F0F0F0", fontFamily: SANS, fontSize: 11 },
        axisPointer: {
          type: "cross",
          lineStyle: { color: "#2A2A2F", type: "dashed" },
          crossStyle: { color: "#2A2A2F" },
          label: { show: false },
        },
      },
      legend: { show: false },
      grid: { left: 36, right: 8, top: 16, bottom: 32 },
      xAxis: {
        type: "category",
        data: labels,
        axisLabel: {
          fontSize: 9,
          fontFamily: MONO,
          color: axisColor,
          interval: N <= 7 ? 0 : N <= 14 ? 1 : 4,
          rotate: N > 14 ? -30 : 0,
        },
        axisLine: { show: false },
        axisTick: { show: false },
      },
      yAxis: {
        type: "value",
        axisLabel: { fontSize: 9, fontFamily: MONO, color: axisColor },
        splitLine: { lineStyle: { color: gridColor, type: "dashed" } },
      },
      series,
      animation: true,
      animationDuration: 400,
      animationEasingUpdate: "cubicOut",
      backgroundColor: "transparent",
    };
  }, [visibleZones, zones, labels]);

  return (
    <div className="chart-card">
      <div className="chart-card__head">
        <div className="chart-card__titles">
          <span className="chart-card__title">Count Trend</span>
          <span className="chart-sub">
            {timeRange === "day" ? "Hourly peak" : "Daily peak"} -{" "}
            {RANGE_LABELS[timeRange]}
          </span>
        </div>
        <ZoneFilter
          zones={zones}
          selected={selectedZones}
          onChange={setSelectedZones}
        />
        <LiveBadge />
      </div>
      <EChart option={option} height={188} />
      <div className="trend-legend">
        {visibleZones.map((z) => {
          const idx = zones.indexOf(z);
          return (
            <div key={z.zone_id} className="tl-item">
              <div
                className="tl-dot"
                style={{
                  background: ZONE_COLORS[idx % ZONE_COLORS.length],
                }}
              />
              {z.zone_name}
            </div>
          );
        })}
      </div>
    </div>
  );
}

type ReportStatus = "idle" | "pending" | "processing" | "completed" | "failed";

type ReportStatusResponse = {
  status: "pending" | "processing" | "completed" | "failed";
  error?: string | null;
  content?: string | null;
  agent_trace?: AgentTraceStep[] | null;
};

function AiReport({
  cityId,
  timeRange,
}: {
  cityId: string;
  timeRange: TimeRange;
}) {
  const [fromDate, setFromDate] = useState(() => isoDaysAgo(RANGE_DAYS[timeRange] - 1));
  const [tillDate, setTillDate] = useState(() => isoDaysAgo(0));
  // The picker allows the whole retention window, not just the selected range.
  const pickerMinIso = isoDaysAgo(REPORT_MAX_DAYS - 1);
  const pickerMaxIso = isoDaysAgo(0);

  // Re-seed the report window when the range tab changes, so the dates below the
  // header match the range named in it. Manual edits survive until the tab moves.
  useEffect(() => {
    setFromDate(isoDaysAgo(RANGE_DAYS[timeRange] - 1));
    setTillDate(isoDaysAgo(0));
  }, [timeRange]);

  const subLocations = useLocationsByCity(cityId);

  const [reportZoneId, setReportZoneId] = useState("");

  // Reset and seed zone when city or location list changes
  useEffect(() => {
    setReportZoneId(subLocations[0]?.zone_id ?? "");
  }, [subLocations]);

  const [reportStatus, setReportStatus] = useState<ReportStatus>("idle");
  const [reportId, setReportId] = useState<string | null>(null);
  const [reportText, setReportText] = useState<string>("");
  const [reportError, setReportError] = useState<string | null>(null);
  const [agentTrace, setAgentTrace] = useState<AgentTraceStep[]>([]);
  const runAbortRef = useRef<AbortController | null>(null);

  useEffect(() => () => runAbortRef.current?.abort(), []);

  const renderedReportHtml = useMemo(() => {
    if (!reportText) return "";
    const raw = marked.parse(reportText, { breaks: true, async: false }) as string;
    return reportPurifier.sanitize(raw, {
      ALLOWED_TAGS: [
        "p", "br", "strong", "em", "b", "i", "u",
        "ul", "ol", "li",
        "h1", "h2", "h3", "h4", "h5", "h6",
        "table", "thead", "tbody", "tr", "th", "td",
        "code", "pre", "blockquote", "hr", "a",
      ],
      ALLOWED_ATTR: ["href", "class"],
      FORCE_BODY: true,
    });
  }, [reportText]);

  const isRunning =
    reportStatus === "pending" || reportStatus === "processing";
  // The picker enforces its limits, but a date can also be typed. ISO dates compare as text.
  let dateRangeError: string | null = null;
  if (fromDate && tillDate) {
    if (fromDate > tillDate) {
      dateRangeError = "The From date must be on or before the To date.";
    } else if (fromDate < pickerMinIso) {
      dateRangeError = `The From date must be within the last ${REPORT_MAX_DAYS} days.`;
    } else if (tillDate > pickerMaxIso) {
      dateRangeError = "The To date must not be in the future.";
    }
  }
  const canGenerate =
    fromDate.length > 0 &&
    tillDate.length > 0 &&
    reportZoneId.length > 0 &&
    !dateRangeError;

  const pollReportStatus = async (newReportId: string, signal: AbortSignal) => {
    let failures = 0;
    for (let i = 0; i < STATUS_POLL_LIMIT; i++) {
      let data: ReportStatusResponse | null = null;
      try {
        const res = await fetch(
          `${API_BASE}/api/v1/reports/${newReportId}/status`,
          { signal },
        );
        if (res.ok) data = (await res.json()) as ReportStatusResponse;
      } catch {
        // Counted as a failed poll below; an abort ends the loop.
      }
      if (signal.aborted) return;
      if (!data) {
        failures += 1;
        if (failures >= STATUS_FAILURE_LIMIT) {
          setReportStatus("failed");
          setReportError("Unable to fetch report job status.");
          return;
        }
      } else {
        failures = 0;
        if (data.agent_trace && data.agent_trace.length > 0) {
          setAgentTrace(data.agent_trace);
        }
        if (data.status === "completed") {
          setReportStatus("completed");
          setReportError(null);
          if (data.content) setReportText(data.content);
          return;
        }
        if (data.status === "failed") {
          setReportStatus("failed");
          setReportError(data.error ?? "Report generation failed.");
          return;
        }
        setReportStatus(data.status);
      }
      await wait(STATUS_POLL_MS, signal);
      if (signal.aborted) return;
    }
    setReportStatus("failed");
    setReportError("Report generation timed out. Try again.");
  };

  const handleGenerateReport = async () => {
    if (!canGenerate) return;
    runAbortRef.current?.abort();
    const run = new AbortController();
    runAbortRef.current = run;
    setReportError(null);
    setReportText("");
    setAgentTrace([]);
    setReportStatus("pending");
    try {
      const res = await fetch(`${API_BASE}/api/v1/reports/generate`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          zone_id: reportZoneId,
          from_date: fromDate,
          to_date: tillDate,
        }),
        signal: run.signal,
      });
      if (!res.ok) {
        throw new Error(
          await errorDetail(res, `Failed to submit report generation (${res.status})`),
        );
      }
      const data = (await res.json()) as { report_id: string };
      setReportId(data.report_id);
      await pollReportStatus(data.report_id, run.signal);
    } catch (err) {
      if (run.signal.aborted) return;
      setReportStatus("failed");
      setReportError(
        err instanceof Error ? err.message : "Failed to generate report."
      );
    }
  };

  const handleDownload = () => {
    if (!reportId) return;
    window.open(`${API_BASE}/api/v1/reports/${reportId}/download`, "_blank");
  };

  const showTrace = agentTrace.length > 0 || isRunning;
  const showReport = reportStatus === "completed" && reportText;

  return (
    <div className="report-card">
      <div className="report-card__head">
        AI Incident Summary
        <span className="ai-badge">AI GENERATED</span>
      </div>

      {/* Zones in the selected city */}
      <div className="report-location-row">
        <label className="report-field report-field--grow">
          <span className="report-field-label">Location</span>
          <select
            className="report-select"
            value={reportZoneId}
            onChange={(e) => setReportZoneId(e.target.value)}
            disabled={isRunning}
          >
            {subLocations.map((sub) => (
              <option key={sub.zone_id} value={sub.zone_id}>
                {sub.label}
              </option>
            ))}
          </select>
        </label>
      </div>

      <div className="report-date-range">
        <label className="report-date-field">
          <span className="report-date-label">From (UTC)</span>
          <input
            type="date"
            className="report-date-input"
            value={fromDate}
            min={pickerMinIso}
            max={pickerMaxIso}
            onChange={(e) => setFromDate(e.target.value)}
            disabled={isRunning}
          />
        </label>
        <label className="report-date-field">
          <span className="report-date-label">To (UTC)</span>
          <input
            type="date"
            className="report-date-input"
            value={tillDate}
            min={pickerMinIso}
            max={pickerMaxIso}
            onChange={(e) => setTillDate(e.target.value)}
            disabled={isRunning}
          />
        </label>
        <button
          className="report-generate-btn"
          onClick={() => void handleGenerateReport()}
          disabled={!canGenerate || isRunning}
        >
          {isRunning ? "Generating…" : "Generate Report"}
        </button>
      </div>

      <div className="report-body">
        {dateRangeError && !isRunning && (
          <p className="report-error">{dateRangeError}</p>
        )}
        {reportError && (
          <p className="report-error">
            <strong>Error:</strong> {reportError}
          </p>
        )}

        {/* Shown while the agents run and afterwards; AgentStepper collapses itself
            when the run ends. */}
        {showTrace && (
          <AgentStepper steps={agentTrace} isRunning={isRunning} />
        )}

        {/* Rendered once the report completes */}
        {showReport ? (
          <div
            className="report-markdown"
            dangerouslySetInnerHTML={{ __html: renderedReportHtml }}
          />
        ) : !reportError && !isRunning && reportStatus === "idle" ? (
          <p className="report-placeholder">
            Choose a location and date range, then generate a report.
          </p>
        ) : null}
      </div>

      <div className="report-actions">
        <button
          className="export-btn export-btn--primary"
          onClick={handleDownload}
          disabled={!reportId || reportStatus !== "completed"}
        >
          Download PDF Report
        </button>
      </div>
    </div>
  );
}

export default function PlanningPanel() {
  const dispatch = useAppDispatch();
  const timeRange = useAppSelector(selectTimeRange);
  const selectedMainLocationId = useAppSelector(selectMainLocationId);
  const { config: hotspotConfig } = useHotspotConfig();
  const mainLocations = hotspotConfig.main_locations;
  const selectedMainLocation = useMemo(
    () => mainLocations.find((location) => location.id === selectedMainLocationId),
    [mainLocations, selectedMainLocationId]
  );
  const selectedCityLabel = selectedMainLocation?.label ?? "";
  const { kpis, heatmap, trends } = useAnalytics(timeRange, selectedCityLabel);

  const kpiCards = [
    {
      val: kpis?.active_critical_zones,
      unit: "",
      label: "Active Critical Zones",
      cardClass: kpis && kpis.active_critical_zones > 0 ? "kpi-card--warn" : "",
    },
    {
      val: kpis?.peak_crowd_count,
      unit: "",
      label: "Peak Crowd Count",
      cardClass: "",
    },
    {
      val: kpis?.streams_live,
      unit: kpis && kpis.streams_total > kpis.streams_live
        ? `/${kpis.streams_total}`
        : "",
      label: "Streams Live",
      cardClass: "",
    },
    {
      val: kpis ? Math.round(kpis.detection_latency_p95) : undefined,
      unit: kpis ? " ms" : "",
      label: "Detection Latency P95",
      cardClass: "",
    },
  ];

  return (
    <div className="plan-panel">
      <div className="plan-header">
        <span className="panel-title">Safety Analytics</span>
        <span className="panel-subtitle">
          Crowd peaks and trends - {RANGE_LABELS[timeRange]}
        </span>
        <span style={{ flex: 1 }} />
        <div className="time-range-group">
          {TIME_RANGE_KEYS.map((k) => (
            <button
              key={k}
              className={`tr-btn ${timeRange === k ? "active" : ""}`}
              onClick={() => dispatch(setTimeRange(k))}
            >
              {RANGE_LABELS[k]}
            </button>
          ))}
        </div>
      </div>

      <div className="kpi-strip">
        {kpiCards.map((kpi) => (
          <div key={kpi.label} className={`kpi-card ${kpi.cardClass}`}>
            <div className="kpi-val">
              {kpi.val === undefined ? "--" : <AnimatedNumber value={kpi.val} />}
              {kpi.unit && <small>{kpi.unit}</small>}
            </div>
            <div className="kpi-label">{kpi.label}</div>
          </div>
        ))}
      </div>

      <div className="analytics-body">
        <div className="analytics-left">
          <PatternHeatmap heatmap={heatmap} />
          <TrendChart
            key={selectedCityLabel}
            zones={trends?.zones ?? []}
            labels={trends?.labels ?? []}
            timeRange={timeRange}
          />
        </div>
        <div className="analytics-right">
          <AiReport cityId={selectedMainLocationId} timeRange={timeRange} />
        </div>
      </div>
    </div>
  );
}
