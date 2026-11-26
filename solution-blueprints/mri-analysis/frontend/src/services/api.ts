// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import type { ChatMessage, HealthStatus, JobStatus } from "../types/api";

const BASE = import.meta.env.VITE_API_BASE ?? "";

/** Unwrap FastAPI's `detail` field so HTTPException text reaches the error banner. */
async function unwrap<T>(response: Response): Promise<T> {
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`;
    try {
      const body = await response.json();
      if (typeof body?.detail === "string") detail = body.detail;
    } catch {
      // Not JSON — keep the status line.
    }
    throw new Error(detail);
  }
  return response.json() as Promise<T>;
}

export const api = {
  health: () => fetch(`${BASE}/api/health`).then(unwrap<HealthStatus>),

  startAnalysis: (file: File, patientInfo: string, imageType: string) => {
    const form = new FormData();
    form.append("file", file);
    form.append("patient_info", patientInfo.trim() || "Not provided");
    form.append("image_type", imageType);
    return fetch(`${BASE}/api/analyze`, { method: "POST", body: form }).then(
      unwrap<{ job_id: string }>,
    );
  },

  analysisStatus: (jobId: string) =>
    fetch(`${BASE}/api/analyze/${jobId}`).then(unwrap<JobStatus>),

  cancelAnalysis: (jobId: string) =>
    fetch(`${BASE}/api/analyze/${jobId}/cancel`, { method: "POST" }).then(
      unwrap<{ status: string }>,
    ),

  chat: (message: string, report: string, history: ChatMessage[], scan: string | null) =>
    fetch(`${BASE}/api/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message, report, history, scan }),
    }).then(unwrap<{ reply: string }>),
};
