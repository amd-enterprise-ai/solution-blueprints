// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import type { ChainDraft, Job, JobFiles, JobScores, MoleculeType, MsaMode } from "./types";

const TAGS: Record<MoleculeType, string> = {
  protein: "P",
  rna: "R",
  dna: "D",
  ligand: "L",
  ligand_ccd: "L",
};

export function chainSummary(chains: ChainDraft[]): string {
  return chains
    .filter((chain) => chain.text.trim())
    .map((chain) => {
      const value = chain.text.trim();
      return `[${TAGS[chain.moleculeType]}] ${value.slice(0, 20)}...(x${chain.copies || 1})`;
    })
    .join(" | ");
}

export type RunSettings = {
  seed: string;
  numDiffusionSamples: string;
};

export type PredictionConfig = {
  seed: number;
  num_diffusion_samples: number;
  max_diffusion_samples: number;
};

export async function loadPredictionConfig(): Promise<PredictionConfig> {
  const response = await fetch("/api/config");
  const body = (await response.json().catch(() => ({}))) as PredictionConfig & { error?: string };
  if (!response.ok) {
    throw new Error(body.error || "Could not load prediction settings");
  }
  return body;
}

export async function loadJobs(): Promise<Job[]> {
  const response = await fetch("/api/jobs");
  if (!response.ok) {
    throw new Error("Could not load jobs");
  }
  const body = (await response.json()) as Array<{
    job_id: string;
    state: Job["state"];
    sequence: string;
    files?: JobFiles;
    error?: string;
  }>;
  return body.map((job) => ({
    jobId: job.job_id,
    state: job.state,
    sequence: job.sequence,
    files: job.files || { cif: [], json: [] },
    error: job.error || "",
  }));
}

export async function clearFinishedJobs(): Promise<void> {
  const response = await fetch("/api/jobs/finished", { method: "DELETE" });
  if (!response.ok) {
    throw new Error("Could not clear finished jobs");
  }
}

export async function submitJob(
  chains: ChainDraft[],
  msaMode: MsaMode,
  settings: RunSettings,
  maxDiffusionSamples: number,
): Promise<{ jobId: string; summary: string }> {
  const filled = chains.filter((chain) => chain.text.trim());
  const payload = filled.map((chain) => {
    const copies = chain.copies || 1;
    if (chain.moleculeType === "ligand") {
      return { molecule_type: "ligand", copies, smiles: chain.text };
    }
    if (chain.moleculeType === "ligand_ccd") {
      return { molecule_type: "ligand_ccd", copies, ccd: chain.text };
    }
    return { molecule_type: chain.moleculeType, copies, sequence: chain.text };
  });
  validateRunSettings(settings, maxDiffusionSamples);
  const form = new FormData();
  form.append("chains", JSON.stringify(payload));
  form.append("msa_mode", msaMode);
  form.append("seed", settings.seed.trim());
  form.append("num_diffusion_samples", settings.numDiffusionSamples.trim());
  if (msaMode === "none") {
    filled.forEach((chain, index) => {
      if ((chain.moleculeType === "protein" || chain.moleculeType === "rna") && chain.file) {
        form.append(`msa_file_${index}`, chain.file);
      }
    });
  }
  const response = await fetch("/api/generate", { method: "POST", body: form });
  const body = (await response.json().catch(() => ({}))) as { job_id?: string; error?: string };
  if (!response.ok) {
    throw new Error(body.error || "Unknown error");
  }
  if (!body.job_id) {
    throw new Error("Unknown error");
  }
  return { jobId: body.job_id, summary: chainSummary(chains) };
}

export async function pollJob(jobId: string): Promise<Job | null> {
  const response = await fetch(`/api/status/${jobId}`);
  if (!response.ok) {
    return null;
  }
  const body = (await response.json()) as {
    state: Job["state"];
    sequence: string;
    files?: JobFiles;
    error?: string;
  };
  return {
    jobId,
    state: body.state,
    sequence: body.sequence,
    files: body.files || { cif: [], json: [] },
    error: body.error || "",
  };
}

function validateRunSettings(settings: RunSettings, maxDiffusionSamples: number): void {
  const seed = settings.seed.trim();
  const samples = settings.numDiffusionSamples.trim();
  if (!/^\d+$/.test(seed)) {
    throw new Error("Seed must be a whole number");
  }
  if (!/^\d+$/.test(samples) || Number(samples) < 1 || Number(samples) > maxDiffusionSamples) {
    throw new Error(`Diffusion samples must be between 1 and ${maxDiffusionSamples}`);
  }
}

export function fileUrl(jobId: string, name: string): string {
  return `/api/file/${jobId}/${encodeURIComponent(name)}`;
}

const SCORE_KEYS = ["confidence_score", "complex_plddt_score", "complex_pde_score"] as const;

function asScore(value: unknown): number | undefined {
  return typeof value === "number" && Number.isFinite(value) ? value : undefined;
}

export async function loadJobScores(jobId: string, files: JobFiles): Promise<JobScores | null> {
  const name = files.json.find((file) => file.endsWith(".json"));
  if (!name) {
    return null;
  }
  const response = await fetch(fileUrl(jobId, name));
  if (!response.ok) {
    return null;
  }
  const body = (await response.json().catch(() => null)) as Record<string, unknown> | null;
  if (!body) {
    return null;
  }
  const scores: JobScores = {};
  for (const key of SCORE_KEYS) {
    const value = asScore(body[key]);
    if (value !== undefined) {
      scores[key] = value;
    }
  }
  return Object.keys(scores).length > 0 ? scores : null;
}
