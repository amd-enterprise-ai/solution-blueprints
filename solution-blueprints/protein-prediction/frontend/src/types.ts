// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

export type MoleculeType = "protein" | "rna" | "dna" | "ligand" | "ligand_ccd";

export type MsaMode = "none" | "colabfold";

export type ChainDraft = {
  id: number;
  moleculeType: MoleculeType;
  copies: number;
  text: string;
  file: File | null;
  fileName: string;
};

export type JobState = "queued" | "running" | "completed" | "failed";

export type JobFiles = {
  cif: string[];
  json: string[];
};

export type JobScores = {
  confidence_score?: number;
  complex_plddt_score?: number;
  complex_pde_score?: number;
};

export type Job = {
  jobId: string;
  state: JobState;
  sequence: string;
  files: JobFiles;
  error: string;
};
