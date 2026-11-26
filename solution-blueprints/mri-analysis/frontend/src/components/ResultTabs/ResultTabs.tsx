// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useEffect, useState } from "react";
import { createPortal } from "react-dom";

import type { AnalysisResult, TableRow } from "../../types/api";
import { Markdown } from "../controls/Markdown";
import styles from "./ResultTabs.module.css";
import { ScanOverlay } from "./ScanOverlay";

const TABS = ["Visualization", "AI report", "Technical analysis", "Summary"] as const;
type Tab = (typeof TABS)[number];

interface ResultTabsProps {
  result: AnalysisResult;
}

function Table({ headers, rows }: { headers: string[]; rows: TableRow[] }) {
  if (rows.length === 0) {
    return <p className={styles.empty}>No rows returned.</p>;
  }
  return (
    <table className={styles.table}>
      <thead>
        <tr>
          {headers.map((header) => (
            <th key={header}>{header}</th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((row, index) => (
          <tr key={index}>
            {row.map((cell, cellIndex) => (
              <td key={cellIndex}>{cell}</td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function ResultTabs({ result }: ResultTabsProps) {
  const [active, setActive] = useState<Tab>("Visualization");
  // Inline, the figure is bound by the grid column (~600px in a windowed browser), which
  // leaves each of its four panels well under the source resolution. Opening it over the
  // page is the only way to get past that, so this is an overlay rather than a height
  // toggle — a taller inline figure cannot help when width is the binding constraint.
  const [figureExpanded, setFigureExpanded] = useState(false);
  // Fitting the overlay to the viewport still shows the 1500x1200 figure at about 60% on
  // a laptop screen, so the panels stay under the source resolution. This renders it at
  // native size and lets the overlay scroll, which removes the ceiling entirely.
  const [figureNative, setFigureNative] = useState(false);

  // Always reopen fitted, so the zoom state cannot surprise on the next analysis.
  const closeFigure = () => {
    setFigureExpanded(false);
    setFigureNative(false);
  };

  useEffect(() => {
    if (!figureExpanded) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setFigureExpanded(false);
        setFigureNative(false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [figureExpanded]);

  return (
    <section className={styles.panel}>
      <div className={styles.tabs} role="tablist">
        {TABS.map((tab) => (
          <button
            key={tab}
            type="button"
            role="tab"
            aria-selected={active === tab}
            className={`${styles.tab} ${active === tab ? styles.active : ""}`}
            onClick={() => setActive(tab)}
          >
            {tab}
          </button>
        ))}
      </div>

      <div className={styles.body} role="tabpanel">
        {active === "Visualization" && (
          <div className={styles.stack}>
            {result.scan ? (
              <ScanOverlay scan={result.scan} findings={result.findings} />
            ) : null}
            {result.visualization ? (
              <>
                <h3 className={styles.heading}>
                  Processing stages
                  <span className={styles.hint}>click to enlarge</span>
                </h3>
                <button
                  type="button"
                  className={styles.figureFrame}
                  onClick={() => setFigureExpanded(true)}
                  aria-label="Enlarge the figure"
                >
                  <img
                    className={styles.visualization}
                    src={result.visualization}
                    alt="Original MRI, enhanced image, tissue segmentation, and the detected anomaly overlay"
                  />
                </button>
                {/* Portalled to <body>: .panel sets overflow:hidden and animates a
                    transform, either of which traps a position:fixed child inside it. */}
                {figureExpanded
                  ? createPortal(
                      <div
                        className={styles.lightbox}
                        role="dialog"
                        aria-modal="true"
                        aria-label="Processing stages, enlarged"
                        onClick={closeFigure}
                      >
                        <img
                          className={`${styles.lightboxImage} ${figureNative ? styles.lightboxNative : ""}`}
                          src={result.visualization}
                          alt="Original MRI, enhanced image, tissue segmentation, and the detected anomaly overlay"
                          onClick={(e) => {
                            // Zoom instead of closing; only the backdrop dismisses.
                            e.stopPropagation();
                            setFigureNative((v) => !v);
                          }}
                        />
                        <span className={styles.lightboxHint}>
                          {figureNative
                            ? "click the figure to fit it again"
                            : "click the figure for full resolution"}
                          {" · click the background, or press Esc, to close"}
                        </span>
                      </div>,
                      document.body,
                    )
                  : null}
              </>
            ) : null}
            {!result.scan && !result.visualization ? (
              <p className={styles.empty}>No visualization was produced.</p>
            ) : null}
          </div>
        )}

        {active === "AI report" && <Markdown>{result.report}</Markdown>}

        {active === "Technical analysis" && (
          <div className={styles.stack}>
            <h3 className={styles.heading}>Tissue segmentation</h3>
            <Table headers={["Cluster", "Pixel count", "Percentage"]} rows={result.tissue} />
            <h3 className={styles.heading}>Anomaly detection</h3>
            <Table headers={["Metric", "Value"]} rows={result.anomaly} />
          </div>
        )}

        {active === "Summary" && <Table headers={["Metric", "Value"]} rows={result.summary} />}
      </div>
    </section>
  );
}
