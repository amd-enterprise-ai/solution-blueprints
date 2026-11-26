// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useEffect, useRef, useState } from "react";
import { fileUrl } from "../api";
import type { Job } from "../types";

type MolstarViewer = {
  plugin: {
    clear: () => void;
    handleResize?: () => void;
    canvas3d?: { requestResize?: () => void; setProps: (props: unknown) => void };
  };
  loadStructureFromUrl: (url: string, format: string, block?: boolean) => Promise<void>;
};

type Props = {
  job: Job | null;
  view: "3d" | "json";
  fileName: string;
  jsonText: string;
  onView: (view: "3d" | "json") => void;
  onFile: (name: string) => void;
};

function resizeViewer(current: MolstarViewer) {
  current.plugin.canvas3d?.requestResize?.();
  current.plugin.handleResize?.();
}

async function copyText(text: string) {
  if (navigator.clipboard && window.isSecureContext) {
    await navigator.clipboard.writeText(text);
    return;
  }
  // navigator.clipboard is unavailable over plain HTTP (e.g. an HTTPRoute without TLS).
  const area = document.createElement("textarea");
  area.value = text;
  area.style.position = "fixed";
  area.style.opacity = "0";
  document.body.appendChild(area);
  area.select();
  document.execCommand("copy");
  document.body.removeChild(area);
}

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!copied) {
      return;
    }
    const timer = window.setTimeout(() => setCopied(false), 1500);
    return () => window.clearTimeout(timer);
  }, [copied]);

  return (
    <button
      type="button"
      className={copied ? "copy-btn copied" : "copy-btn"}
      aria-label={copied ? "Copied" : "Copy JSON"}
      title={copied ? "Copied" : "Copy JSON"}
      onClick={() => void copyText(text).then(() => setCopied(true))}
    >
      {copied ? (
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <polyline points="20 6 9 17 4 12" />
        </svg>
      ) : (
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <rect x="9" y="9" width="13" height="13" rx="2" />
          <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
        </svg>
      )}
    </button>
  );
}

export function StructureViewer({ job, view, fileName, jsonText, onView, onFile }: Props) {
  const host = useRef<HTMLDivElement>(null);
  const viewer = useRef<MolstarViewer | null>(null);
  const [viewerReady, setViewerReady] = useState(false);
  const structures = job?.state === "completed" ? job.files.cif : [];
  const canDownload = view === "3d" && Boolean(job) && fileName.endsWith(".cif");
  const hasJson =
    job?.state === "completed" &&
    fileName.endsWith(".json") &&
    jsonText !== "" &&
    jsonText !== "Loading..." &&
    !jsonText.startsWith("Error loading file");

  useEffect(() => {
    let cancelled = false;
    async function mount() {
      const [{ Viewer }, skin] = await Promise.all([
        import("molstar/lib/apps/viewer/app"),
        import("molstar/lib/mol-plugin-ui/skin/dark.scss"),
      ]);
      void skin;
      if (cancelled || !host.current || viewer.current) {
        return;
      }
      const created = (await Viewer.create(host.current, {
        layoutIsExpanded: false,
        layoutShowControls: false,
        layoutShowRemoteState: false,
        layoutShowSequence: true,
        layoutShowLog: false,
        layoutShowLeftPanel: false,
        viewportShowExpand: false,
        viewportShowSelectionMode: false,
        viewportShowAnimation: false,
        viewportBackgroundColor: "#000000",
      })) as MolstarViewer;
      if (cancelled) {
        return;
      }
      viewer.current = created;
      setViewerReady(true);
    }
    void mount();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    const current = viewer.current;
    if (!current) {
      return;
    }
    if (view !== "3d" || !job || job.state !== "completed" || !fileName.endsWith(".cif")) {
      current.plugin.clear();
      return;
    }
    let cancelled = false;
    current.plugin.clear();
    void current.loadStructureFromUrl(fileUrl(job.jobId, fileName), "mmcif", false).then(() => {
      if (!cancelled) {
        resizeViewer(current);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [fileName, job, view, viewerReady]);

  useEffect(() => {
    if (!viewerReady || view !== "3d") {
      return;
    }
    const frame = window.requestAnimationFrame(() => {
      if (viewer.current) {
        resizeViewer(viewer.current);
      }
    });
    return () => window.cancelAnimationFrame(frame);
  }, [view, viewerReady]);

  return (
    <>
      <div className="output-header">
        <h2>Output</h2>
        <div className="output-toolbar">
          <button type="button" className={view === "3d" ? "tab active" : "tab"} onClick={() => onView("3d")}>
            3D Structure
          </button>
          <button type="button" className={view === "json" ? "tab active" : "tab"} onClick={() => onView("json")}>
            JSON Output
          </button>
          {view === "3d" && structures.length > 0 ? (
            <label className="file-switch">
              <span>Structure</span>
              <select className="file-select" value={fileName} onChange={(event) => onFile(event.target.value)}>
                {structures.map((name, index) => (
                  <option key={name} value={name}>
                    {`Sample ${index + 1}`}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
          {canDownload && job ? (
            <a className="download-link" href={fileUrl(job.jobId, fileName)} download={fileName}>
              Download CIF
            </a>
          ) : null}
        </div>
      </div>
      <div className="viewer-stage">
        <div className={view === "3d" ? "viewer-wrap" : "viewer-wrap is-hidden"}>
          <div ref={host} className="msp-plugin" />
          {!job ? <div className="placeholder">Submit a protein sequence to visualize its predicted structure</div> : null}
        </div>
        {view === "json" ? (
          <div className="json-wrap">
            {hasJson ? (
              <div className="code-block">
                <CopyButton text={jsonText} />
                <pre>{jsonText}</pre>
              </div>
            ) : (
              <pre>{job?.state === "failed" ? "Job failed." : jsonText || "Submit a protein sequence to visualize its predicted structure"}</pre>
            )}
          </div>
        ) : null}
      </div>
    </>
  );
}
