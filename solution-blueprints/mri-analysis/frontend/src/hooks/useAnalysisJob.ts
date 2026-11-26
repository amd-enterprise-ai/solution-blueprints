// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useCallback, useEffect, useRef, useState } from "react";

import { JOB_POLL_INTERVAL_MS } from "../defaults";
import { api } from "../services/api";
import type { AnalysisResult } from "../types/api";

interface AnalysisJob {
  running: boolean;
  /** The backend's current step, e.g. "Segmenting tissue...". Empty when idle. */
  step: string;
  result: AnalysisResult | null;
  error: string | null;
  /** Increments on each completed analysis, so the chat can reset for a new report. */
  runId: number;
  start: (file: File, patientInfo: string, imageType: string) => Promise<void>;
  cancel: () => void;
}

/** Starts an analysis and polls for its progress. No request is held open while it runs. */
export function useAnalysisJob(): AnalysisJob {
  const [running, setRunning] = useState(false);
  const [step, setStep] = useState("");
  const [result, setResult] = useState<AnalysisResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [runId, setRunId] = useState(0);

  const jobId = useRef<string | null>(null);
  const timer = useRef<number | null>(null);

  const stopPolling = useCallback(() => {
    if (timer.current !== null) {
      window.clearInterval(timer.current);
      timer.current = null;
    }
  }, []);

  useEffect(() => stopPolling, [stopPolling]);

  const cancel = useCallback(() => {
    const id = jobId.current;
    stopPolling();
    jobId.current = null;
    setRunning(false);
    setStep("");
    // Tell the backend to drop out at its next stage boundary. Nothing to wait for.
    if (id !== null) void api.cancelAnalysis(id).catch(() => {});
  }, [stopPolling]);

  const start = useCallback(
    async (file: File, patientInfo: string, imageType: string) => {
      stopPolling();
      setRunning(true);
      setResult(null);
      setError(null);
      setStep("Uploading scan...");

      try {
        const { job_id } = await api.startAnalysis(file, patientInfo, imageType);
        jobId.current = job_id;
      } catch (err) {
        setRunning(false);
        setStep("");
        setError(err instanceof Error ? err.message : String(err));
        return;
      }

      timer.current = window.setInterval(async () => {
        const id = jobId.current;
        if (id === null) return;

        try {
          const status = await api.analysisStatus(id);
          // A later run may have started while this request was in flight.
          if (jobId.current !== id) return;

          setStep(status.step);
          if (status.state === "done") {
            stopPolling();
            jobId.current = null;
            setResult(status.result);
            setRunId((previous) => previous + 1);
            setRunning(false);
          } else if (status.state === "error") {
            stopPolling();
            jobId.current = null;
            setError(status.error ?? "The analysis failed.");
            setRunning(false);
          } else if (status.state === "cancelled") {
            stopPolling();
            jobId.current = null;
            setRunning(false);
            setStep("");
          }
        } catch (err) {
          stopPolling();
          jobId.current = null;
          setError(err instanceof Error ? err.message : String(err));
          setRunning(false);
        }
      }, JOB_POLL_INTERVAL_MS);
    },
    [stopPolling],
  );

  return { running, step, result, error, runId, start, cancel };
}
