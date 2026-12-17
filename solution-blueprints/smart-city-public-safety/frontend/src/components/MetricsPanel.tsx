// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useMemo } from "react";
import { gpuFor } from "../lib/gpuConfig";
import { AnimatedNumber } from "../hooks/AnimatedNumber";
import MetricGraph from "./MetricGraph";
import {
  usePrometheusQuery,
  QUERIES,
  MB_TO_GB,
} from "../hooks/usePrometheusQuery";
import { useGpuIdentity } from "../hooks/useGpuIdentity";
import "../styles/components/MetricsPanel.css";

interface MetricsPanelProps {
  open: boolean;
  onToggle: () => void;
}

// Stands in for graphs that have nothing to draw, and says why.
function MetricsNote({ title, detail }: { title: string; detail: string }) {
  return (
    <div className="metrics-note">
      <span className="metrics-note__title">{title}</span>
      <span className="metrics-note__detail">{detail}</span>
    </div>
  );
}

export default function MetricsPanel({
  open,
  onToggle,
}: MetricsPanelProps) {
  // gpuConfig holds a per-platform default; the detected card overrides it.
  const detectedGpu = useGpuIdentity();
  const gpu = gpuFor(detectedGpu?.platform);
  const gpuName = detectedGpu?.name ?? gpu.name;
  const specs = useMemo(
    () =>
      gpu.specs
        .map((s) =>
          s.key === "VRAM" && detectedGpu?.vram_gb != null
            ? { ...s, val: `${detectedGpu.vram_gb} GB` }
            : s,
        )
        // A spec with no value is one the detection was meant to fill and could not.
        .filter((s) => s.val !== ""),
    [gpu, detectedGpu],
  );

  const gpuCompute = usePrometheusQuery(QUERIES.gpuCompute);
  const gpuMemory = usePrometheusQuery(QUERIES.gpuMemory, MB_TO_GB);
  const gpuTemp = usePrometheusQuery(QUERIES.gpuTemp);
  const gpuPower = usePrometheusQuery(QUERIES.gpuPower);
  const cpuUtil = usePrometheusQuery(QUERIES.cpuUtil);
  const sysMem = usePrometheusQuery(QUERIES.sysMem);

  const activeStreamsQ = usePrometheusQuery(QUERIES.activeStreams);
  const streamFpsTotalQ = usePrometheusQuery(QUERIES.streamFpsTotal);

  const _asArr = activeStreamsQ.series["all"];
  const totalStreams = _asArr != null ? (_asArr[_asArr.length - 1] ?? 0) : 0;
  const _fpArr = streamFpsTotalQ.series["all"];
  const liveFps = _fpArr != null ? (_fpArr[_fpArr.length - 1] ?? 0) : 0;

  // The GPU graphs are fed by the GPU metrics exporter and the host graphs by the node
  // exporter. Either can be switched off in the deployment, and Prometheus then answers
  // these queries with no series.
  const gpuQueries = [gpuCompute, gpuMemory, gpuTemp, gpuPower];
  const hostQueries = [cpuUtil, sysMem];
  const allQueries = [...gpuQueries, ...hostQueries, activeStreamsQ, streamFpsTotalQ];
  const reachable = allQueries.some((q) => q.status === "ok" || q.status === "empty");
  const unreachable = allQueries.every((q) => q.status === "unreachable");
  const noGpuTelemetry = gpuQueries.every((q) => q.status === "empty");
  const noHostTelemetry = hostQueries.every((q) => q.status === "empty");

  return (
    <div
      className={
        "metrics-panel" +
        (open ? "" : " metrics-panel--collapsed")
      }
    >
      {!open && (
        <div
          className="metrics-panel__collapsed-inner"
          onClick={onToggle}
        >
          <span className="metrics-panel__collapsed-label">
            {gpuName}
          </span>
          <span className="metrics-panel__collapsed-chevron">
            &#8249;
          </span>
        </div>
      )}

      {open && (
        <>
          <div className="metrics-panel__header">
            <div
              className="metrics-panel__close-btn"
              onClick={onToggle}
            >
              &#8250;
            </div>
          </div>

          <div className="metrics-hero-showcase">
            {gpu.image && (
              <div className="metrics-hero-img">
                <img
                  src={gpu.image}
                  alt={gpuName}
                  loading="eager"
                />
              </div>
            )}
            <div className="metrics-hero-identity">
              <h2 className="metrics-hero-name">
                {gpuName}
              </h2>
            </div>
            <div className="spec-strip">
              {specs.map((s) => (
                <div key={s.key} className="spec-pill">
                  <span className="spec-pill__val">
                    {s.val}
                  </span>
                  <span className="spec-pill__key">
                    {s.key}
                  </span>
                </div>
              ))}
            </div>
          </div>

          <div className="metric-stat-row">
            <div className="metric-stat-card">
              <span className="metric-stat-card__label">
                Active Streams
              </span>
              <AnimatedNumber
                value={totalStreams}
                className="metric-stat-card__val mono"
                fitWidth={105}
                maxFontSize={32}
                minFontSize={18}
              />
            </div>
            <div className="metric-stat-card">
              <span className="metric-stat-card__label">
                Total<br />FPS
              </span>
              <AnimatedNumber
                value={liveFps}
                format={(v) =>
                  Math.round(v).toLocaleString()
                }
                className="metric-stat-card__val mono"
                fitWidth={105}
                maxFontSize={32}
                minFontSize={18}
              />
            </div>
          </div>

          <div className="metrics-graphs">
            <p className="metrics-graphs__about">
              Live load on the GPUs, CPU and memory of the nodes that run the
              video pipeline and the report LLM.
            </p>

            {unreachable && (
              <MetricsNote
                title="Prometheus not reachable"
                detail="No response from /prometheus."
              />
            )}

            {unreachable ? null : noGpuTelemetry ? (
              <MetricsNote
                title="No GPU telemetry"
                detail="The GPU metrics exporter is disabled or has not reported yet."
              />
            ) : (
              <>
                <MetricGraph
                  label="GPU Compute"
                  series={gpuCompute.series}
                  timestamps={gpuCompute.timestamps}
                  unit="%"
                  color="#ED1C24"
                  empty={gpuCompute.status === "empty"}
                />
                <MetricGraph
                  label="GPU Memory"
                  series={gpuMemory.series}
                  timestamps={gpuMemory.timestamps}
                  unit="GB"
                  color="#FACC15"
                  empty={gpuMemory.status === "empty"}
                />
                <MetricGraph
                  label="GPU Temperature"
                  series={gpuTemp.series}
                  timestamps={gpuTemp.timestamps}
                  unit={"\u00B0C"}
                  color="#22C55E"
                  empty={gpuTemp.status === "empty"}
                />
                <MetricGraph
                  label="GPU Power"
                  series={gpuPower.series}
                  timestamps={gpuPower.timestamps}
                  unit="W"
                  color="#F26522"
                  empty={gpuPower.status === "empty"}
                />
              </>
            )}

            {unreachable ? null : noHostTelemetry ? (
              <MetricsNote
                title="No host telemetry"
                detail="The node exporter is disabled or has not reported yet."
              />
            ) : (
              <>
                <MetricGraph
                  label="CPU Utilization"
                  series={cpuUtil.series}
                  timestamps={cpuUtil.timestamps}
                  unit="%"
                  color="#EC4899"
                  empty={cpuUtil.status === "empty"}
                />
                <MetricGraph
                  label="System Memory"
                  series={sysMem.series}
                  timestamps={sysMem.timestamps}
                  unit="GB"
                  color="#A855F7"
                  empty={sysMem.status === "empty"}
                />
              </>
            )}
          </div>

          <div className="metrics-panel__footer">
            <span
              className={
                "metrics-live-dot" +
                (reachable
                  ? " metrics-live-dot--on"
                  : "")
              }
            />
            <span
              className={
                "metrics-live-label" +
                (reachable
                  ? " metrics-live-label--on"
                  : "")
              }
            >
              {reachable ? "Live" : "Offline"}
            </span>
          </div>
        </>
      )}
    </div>
  );
}
