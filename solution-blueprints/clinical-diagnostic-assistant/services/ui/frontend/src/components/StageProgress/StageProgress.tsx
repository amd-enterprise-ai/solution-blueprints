// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useEffect, useState } from "react";
import styles from "./StageProgress.module.css";
import { usePipelineStages } from "../../hooks/usePipelineStages";

// Nice human labels for known step names -- falls back to a title-cased version of
// the raw name (see labelFor) for any step not yet listed here, so a future new
// pipeline step still renders sensibly instead of being silently blank.
const STAGE_LABELS: Record<string, string> = {
  preprocess: "Preprocessing",
  ner: "Entity Extraction",
  aggregate: "Entity Aggregation",
  embed: "Semantic Embeddings",
  categorize: "Clinical Categorization",
  graph_context: "Knowledge Graph Context",
  candidates: "Diagnosis Candidates",
  reasoning: "Clinical Reasoning",
  ranking: "Ranking",
  consistency: "Consistency Check",
  diagnosis_filter: "Diagnosis Filtering",
  diagnosis_coding: "Diagnosis Coding",
  diagnosis_subgraph: "Diagnosis Subgraph",
  diagnosis_grounding: "Diagnosis Grounding",
};

function labelFor(name: string): string {
  return (
    STAGE_LABELS[name] ??
    name
      .split("_")
      .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
      .join(" ")
  );
}

// This is a client-side simulated animation -- POST /Composition/$analyze-note
// is a single blocking call with no incremental progress channel from the backend
// (no SSE/WebSocket/polling). LLM steps take much longer in practice
// than local/deterministic ones, so each step's simulated dwell time is weighted by
// type instead of ticking through all steps at a fixed interval.
const BASE_UNIT_MS = 220;
const TYPE_WEIGHT: Record<string, number> = { llm: 3, deterministic: 1 };

export function StageProgress() {
  const stages = usePipelineStages();
  const [active, setActive] = useState(0);

  useEffect(() => {
    if (stages.length === 0) return;
    let cancelled = false;
    let timeoutId: ReturnType<typeof setTimeout>;

    function scheduleNext(i: number) {
      if (i >= stages.length - 1) return;
      const weight = TYPE_WEIGHT[stages[i].type] ?? 1;
      timeoutId = setTimeout(() => {
        if (cancelled) return;
        setActive(i + 1);
        scheduleNext(i + 1);
      }, weight * BASE_UNIT_MS);
    }

    scheduleNext(0);
    return () => {
      cancelled = true;
      clearTimeout(timeoutId);
    };
  }, [stages]);

  return (
    <div className={styles.wrap}>
      <div className={styles.spinner} />
      <div className={styles.label}>Running analysis…</div>
      <div className={styles.stages}>
        {stages.map((stage, i) => {
          const state = i < active ? "done" : i === active ? "active" : "pending";
          const isLast = i === stages.length - 1;
          const connectorClass = state === "done" ? styles.connDotted : styles.connLine;
          return (
            <div key={stage.name} className={`${styles.stage} ${styles[state]}`}>
              <div className={styles.markerCol}>
                <span className={styles.marker}>
                  {state === "done" && (
                    <svg width='12' height='12' viewBox='0 0 12 12' fill='none' xmlns='http://www.w3.org/2000/svg'>
                      <path
                        d='M10 3L4.5 8.5L2 6'
                        stroke='white'
                        strokeWidth='2'
                        strokeLinecap='round'
                        strokeLinejoin='round'
                      />
                    </svg>
                  )}
                  {state === "active" && <span className={styles.activeDot} />}
                </span>
                {!isLast && <span className={connectorClass} />}
              </div>
              <span className={styles.stageName}>{labelFor(stage.name)}</span>
            </div>
          );
        })}
      </div>
    </div>
  );
}
