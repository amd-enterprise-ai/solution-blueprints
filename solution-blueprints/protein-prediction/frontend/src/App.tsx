// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useEffect, useRef, useState, type PointerEvent } from "react";
import { clearFinishedJobs, fileUrl, loadJobs, loadPredictionConfig, pollJob, submitJob } from "./api";
import { ChainEditor } from "./components/ChainEditor";
import { Examples } from "./components/Examples";
import { JobList } from "./components/JobList";
import { RunSettings } from "./components/RunSettings";
import { StructureViewer } from "./components/StructureViewer";
import type { ExampleChain } from "./examples";
import type { ChainDraft, Job, MsaMode } from "./types";

export function App() {
  const [sidebarWidth, setSidebarWidth] = useState(440);
  const [chains, setChains] = useState<ChainDraft[]>([
    { id: 1, moleculeType: "protein", copies: 1, text: "", file: null, fileName: "" },
  ]);
  const [msaMode, setMsaMode] = useState<MsaMode>("none");
  const [seed, setSeed] = useState("");
  const [numDiffusionSamples, setNumDiffusionSamples] = useState("");
  const [maxDiffusionSamples, setMaxDiffusionSamples] = useState(1);
  const [configReady, setConfigReady] = useState(false);
  const [configError, setConfigError] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [view, setView] = useState<"3d" | "json">("3d");
  const [fileName, setFileName] = useState("");
  const [jsonText, setJsonText] = useState("");
  const timers = useRef<Record<string, number>>({});
  const sidebarDragStart = useRef<{ x: number; width: number } | null>(null);

  const activeJob = jobs.find((job) => job.jobId === activeJobId) ?? null;
  const selectedFiles =
    activeJob?.state === "completed" ? (view === "3d" ? activeJob.files.cif : activeJob.files.json) : [];
  const selectedFile = selectedFiles.includes(fileName) ? fileName : selectedFiles[0] || "";
  const attachedMsaCount = chains.filter((chain) => chain.file !== null).length;
  const msaSummary =
    msaMode === "colabfold"
      ? "ColabFold MSA enabled"
      : attachedMsaCount > 0
        ? `Custom MSA${attachedMsaCount === 1 ? "" : "s"} attached`
        : "No MSA";

  useEffect(() => {
    return () => {
      Object.values(timers.current).forEach((timer) => window.clearInterval(timer));
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    void loadPredictionConfig()
      .then((config) => {
        if (cancelled) {
          return;
        }
        const defaultSeed = 101001;
        const defaultSamples = 1;
        const seed = Number.isInteger(config.seed) ? config.seed : defaultSeed;
        const samples = Number.isInteger(config.num_diffusion_samples) ? config.num_diffusion_samples : defaultSamples;
        const maximum = Number.isInteger(config.max_diffusion_samples)
          ? Math.max(config.max_diffusion_samples, samples)
          : samples;
        setSeed(String(seed));
        setNumDiffusionSamples(String(samples));
        setMaxDiffusionSamples(maximum);
        setConfigReady(true);
      })
      .catch((error: unknown) => {
        if (!cancelled) {
          setConfigError(error instanceof Error ? error.message : "Could not load prediction settings");
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    void loadJobs()
      .then((restored) => {
        if (cancelled) {
          return;
        }
        setJobs(restored);
        setActiveJobId(restored[0]?.jobId ?? null);
        restored
          .filter((job) => job.state === "queued" || job.state === "running")
          .forEach((job) => startPolling(job.jobId));
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!activeJob || activeJob.state !== "completed") {
      return;
    }
    const names = view === "3d" ? activeJob.files.cif : activeJob.files.json;
    if (!names.includes(fileName)) {
      setFileName(names[0] || "");
    }
  }, [activeJob, fileName, view]);

  useEffect(() => {
    if (view !== "json" || !activeJob || activeJob.state !== "completed" || !fileName.endsWith(".json")) {
      return;
    }
    let cancelled = false;
    setJsonText("Loading...");
    void fetch(fileUrl(activeJob.jobId, fileName))
      .then(async (response) => {
        const text = await response.text();
        if (!response.ok) {
          throw new Error(`${response.status} ${response.statusText}`);
        }
        try {
          return JSON.stringify(JSON.parse(text), null, 2);
        } catch {
          return text;
        }
      })
      .then((text) => {
        if (!cancelled) {
          setJsonText(text);
        }
      })
      .catch((error: unknown) => {
        if (!cancelled) {
          setJsonText(`Error loading file: ${error instanceof Error ? error.message : "unknown"}`);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [activeJob, fileName, view]);

  function startPolling(jobId: string) {
    if (timers.current[jobId]) {
      return;
    }
    const tick = async () => {
      const next = await pollJob(jobId);
      if (!next) {
        return;
      }
      setJobs((current) => current.map((job) => (job.jobId === jobId ? next : job)));
      if (next.state === "completed" || next.state === "failed") {
        window.clearInterval(timers.current[jobId]);
        delete timers.current[jobId];
        if (next.state === "completed") {
          setFileName((next.files.cif[0] || next.files.json[0] || ""));
        }
      }
    };
    void tick();
    timers.current[jobId] = window.setInterval(() => void tick(), 5000);
  }

  async function onGenerate() {
    setSubmitting(true);
    try {
      const result = await submitJob(chains, msaMode, { seed, numDiffusionSamples }, maxDiffusionSamples);
      const job: Job = {
        jobId: result.jobId,
        state: "queued",
        sequence: result.summary,
        files: { cif: [], json: [] },
        error: "",
      };
      setJobs((current) => [job, ...current]);
      setActiveJobId(result.jobId);
      setFileName("");
      setJsonText("");
      startPolling(result.jobId);
    } catch (error) {
      window.alert(`Error: ${error instanceof Error ? error.message : "Unknown error"}`);
    } finally {
      setSubmitting(false);
    }
  }

  async function onClearFinished() {
    try {
      await clearFinishedJobs();
      setJobs((current) => current.filter((job) => job.state === "queued" || job.state === "running"));
      if (activeJob?.state === "completed" || activeJob?.state === "failed") {
        setActiveJobId(null);
        setFileName("");
        setJsonText("");
      }
    } catch (error) {
      window.alert(`Error: ${error instanceof Error ? error.message : "Could not clear finished jobs"}`);
    }
  }

  function startSidebarResize(event: PointerEvent<HTMLDivElement>) {
    sidebarDragStart.current = { x: event.clientX, width: sidebarWidth };
    event.currentTarget.setPointerCapture(event.pointerId);
  }

  function resizeSidebar(event: PointerEvent<HTMLDivElement>) {
    const start = sidebarDragStart.current;
    if (!start) {
      return;
    }
    setSidebarWidth(Math.max(320, Math.min(640, start.width + event.clientX - start.x)));
  }

  function stopSidebarResize(event: PointerEvent<HTMLDivElement>) {
    sidebarDragStart.current = null;
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
  }

  return (
    <div className="container">
      <section className="panel panel-left" style={{ width: sidebarWidth, minWidth: sidebarWidth }}>
        <header className="panel-header">
          <h1>Protein Structure Prediction</h1>
          <p>Protein, RNA, DNA, and ligand chains</p>
        </header>
        <div className="panel-body">
          <ChainEditor chains={chains} msaMode={msaMode} onChange={setChains} />
          <div className="msa-section">
            <span className="section-label">MSA source</span>
            <label className="msa-colabfold">
              <input
                type="checkbox"
                checked={msaMode === "colabfold"}
                onChange={(event) => setMsaMode(event.target.checked ? "colabfold" : "none")}
              />
              Use ColabFold to generate MSAs
            </label>
            <p className="msa-hint">
              Sends protein sequences to the external, shared, rate-limited public ColabFold/MMseqs2 MSA
              service. Use only for modest, serial workloads from one public IP. Do not submit sensitive
              sequences or use this option for bulk processing.
            </p>
          </div>
          <Examples
            onApply={(exampleChains: ExampleChain[]) => {
              const base = Date.now();
              setChains(
                exampleChains.map((chain, index) => ({
                  id: base + index,
                  moleculeType: chain.moleculeType,
                  copies: 1,
                  text: chain.sequence,
                  file: null,
                  fileName: "",
                })),
              );
            }}
          />
          <RunSettings
            seed={seed}
            numDiffusionSamples={numDiffusionSamples}
            maxDiffusionSamples={maxDiffusionSamples}
            onSeed={setSeed}
            onSamples={setNumDiffusionSamples}
          />
          {configError ? <p className="msa-hint">{configError}</p> : null}
          <p className="prediction-summary">
            Ready to predict · {chains.length} {chains.length === 1 ? "chain" : "chains"} · {msaSummary}
          </p>
          <button
            className="btn btn-primary"
            type="button"
            disabled={submitting || !configReady}
            onClick={() => void onGenerate()}
          >
            {submitting ? "Submitting..." : "Predict Structure"}
          </button>
          <JobList jobs={jobs} activeJobId={activeJobId} onSelect={setActiveJobId} onClearFinished={onClearFinished} />
        </div>
      </section>
      <div
        className="sidebar-resizer"
        role="separator"
        aria-label="Resize sidebar"
        aria-orientation="vertical"
        onPointerDown={startSidebarResize}
        onPointerMove={resizeSidebar}
        onPointerUp={stopSidebarResize}
        onPointerCancel={stopSidebarResize}
      />
      <section className="panel panel-right">
        <StructureViewer
          job={activeJob}
          view={view}
          fileName={selectedFile}
          jsonText={jsonText}
          onView={setView}
          onFile={setFileName}
        />
      </section>
    </div>
  );
}
