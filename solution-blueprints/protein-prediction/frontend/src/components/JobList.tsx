// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useEffect, useState } from "react";
import { fileUrl, loadJobScores } from "../api";
import type { Job, JobScores } from "../types";

type Props = {
  jobs: Job[];
  activeJobId: string | null;
  onSelect: (jobId: string) => void;
  onClearFinished: () => void;
};

const SCORE_ROWS: { key: keyof JobScores; label: string }[] = [
  { key: "confidence_score", label: "Confidence" },
  { key: "complex_plddt_score", label: "Complex pLDDT" },
  { key: "complex_pde_score", label: "Complex PDE" },
];

function formatScore(value: number): string {
  const digits = Math.abs(value) >= 10 ? 2 : 3;
  return value.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

function JobItem({ job, active, onSelect }: { job: Job; active: boolean; onSelect: (jobId: string) => void }) {
  const [scores, setScores] = useState<JobScores | null>(null);

  useEffect(() => {
    if (job.state !== "completed" || job.files.json.length === 0) {
      return;
    }
    let cancelled = false;
    void loadJobScores(job.jobId, job.files).then((next) => {
      if (!cancelled && next) {
        setScores(next);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [job.files, job.jobId, job.state]);

  const rows = SCORE_ROWS.flatMap((row) => {
    const value = scores?.[row.key];
    return value === undefined ? [] : [{ label: row.label, value }];
  });

  return (
    <div className={active ? "job-item active" : "job-item"}>
      <button type="button" className="job-item-select" onClick={() => onSelect(job.jobId)}>
        <div className="job-item-header">
          <span className="job-id">{job.jobId.slice(0, 12)}</span>
          <span className={`status-badge status-${job.state}`}>{job.state}</span>
        </div>
        <div className="job-seq">
          {job.sequence.slice(0, 50)}
          {job.sequence.length > 50 ? "..." : ""}
        </div>
        {rows.length > 0 ? (
          <dl className="job-scores">
            {rows.map((row) => (
              <div key={row.label}>
                <dt>{row.label}</dt>
                <dd>{formatScore(row.value)}</dd>
              </div>
            ))}
          </dl>
        ) : null}
      </button>
      {job.state === "completed" && job.files.cif.length > 0 ? (
        <div className="job-downloads">
          {job.files.cif.map((name, index) => (
            <a key={name} href={fileUrl(job.jobId, name)} download={name}>
              {job.files.cif.length > 1 ? `Download structure ${index + 1}` : "Download CIF"}
            </a>
          ))}
        </div>
      ) : null}
    </div>
  );
}

export function JobList({ jobs, activeJobId, onSelect, onClearFinished }: Props) {
  const hasFinishedJobs = jobs.some((job) => job.state === "completed" || job.state === "failed");

  return (
    <div className="job-list">
      <div className="job-list-header">
        <h3>Jobs</h3>
        {hasFinishedJobs ? (
          <button className="clear-jobs-btn" type="button" onClick={onClearFinished} title="Clear finished jobs">
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path d="M3 6h18M9 6V4h6v2m-8 0 1 14h8l1-14M10 10v6m4-6v6" />
            </svg>
            Clear
          </button>
        ) : null}
      </div>
      {jobs.map((job) => (
        <JobItem key={job.jobId} job={job} active={job.jobId === activeJobId} onSelect={onSelect} />
      ))}
    </div>
  );
}
