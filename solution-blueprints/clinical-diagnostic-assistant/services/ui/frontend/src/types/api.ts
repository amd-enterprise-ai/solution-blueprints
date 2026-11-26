// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

/**
 * API types — mirror of services/orchestrator/app/schemas.py.
 *
 * This file is the contract between the UI and the orchestrator.
 * If schemas.py changes, change this file to match. Field names and
 * optionality are intentionally identical to the Pydantic models.
 */

// ── POST /Composition/$analyze-note request ─────────────────────────────────
// FHIR Parameters resource wrapping the note text (1..50_000 chars). Supersedes
// the bare { text } body of the 0.1.x POST /analyze endpoint.

export interface AnalyzeRequestParameter {
  name: "note";
  valueString: string;
}

export interface AnalyzeRequest {
  resourceType: "Parameters";
  parameter: AnalyzeRequestParameter[];
}

// ── Step 2 — NER ─────────────────────────────────────────────────────────────

export interface RawEntity {
  text: string;
  label: string;
  start: number;
  end: number;
  source: string; // "medmentions" | "ncbi" (free string on the wire)
  negated: boolean;
  cui?: string | null; // UMLS/SNOMED concept ID (medcat-sourced only)
  cui_url?: string | null; // SNOMED CT ontology-browser link, derived from cui
}

// ── Step 4 — semantic normalization ──────────────────────────────────────────
// Note: `embedding` is excluded server-side (Field(exclude=True)) — never sent.

export interface NormalizedEntity {
  canonical: string;
  label: string;
  variants: string[];
  mention_count: number;
  negated: boolean;
  cui?: string | null; // UMLS/SNOMED concept ID
  cui_url?: string | null; // SNOMED CT ontology-browser link, derived from cui
}

// ── Step 5 — categorization ──────────────────────────────────────────────────

export interface CategorizedEntities {
  symptoms: string[];
  diseases: string[];
  findings: string[];
  procedures: string[];
  other: string[];
}

// ── Steps 7-13 — diagnoses ───────────────────────────────────────────────────

export interface DiagnosisSubgraphNode {
  cui: string;
  name: string;
}

export interface DiagnosisSubgraphEdge {
  source_cui: string;
  target_cui: string;
  relationship_type: string;
}

export interface DiagnosisSubgraph {
  // False when the diagnosis's cui isn't a node in the curated KG at all — distinct
  // from "no supporting evidence found" (in_graph=true, empty layers).
  in_graph: boolean;
  layer1_nodes: DiagnosisSubgraphNode[]; // direct (1-hop) neighbors of the diagnosis, unfiltered
  layer1_edges: DiagnosisSubgraphEdge[]; // diagnosis -> layer1 node
  layer2_nodes: DiagnosisSubgraphNode[]; // neighbors of layer1 nodes, capped
  layer2_edges: DiagnosisSubgraphEdge[]; // layer1 node -> layer2 node
  note_grounded: boolean; // internal signal, not used by the frontend
}

export interface ConceptMetadata {
  cui: string;
  preferred_name: string;
  synonyms: string[];
  cui_url?: string | null; // SNOMED CT ontology-browser link, derived from cui
}

export interface Diagnosis {
  name: string;
  confidence: number; // 0.0 .. 1.0
  evidence: string[];
  reasoning?: string | null;
  consistency_note?: string | null;
  cui?: string | null; // UMLS/SNOMED concept ID, attached post-consistency-check
  cui_url?: string | null; // SNOMED CT ontology-browser link, derived from cui
  supporting_subgraph?: DiagnosisSubgraph | null; // null when disabled or uncoded
}

// ── Observability ────────────────────────────────────────────────────────────

export interface StageTimer {
  stage: string;
  duration_ms: number;
}

export interface PipelineMeta {
  stage_timings: StageTimer[];
  total_duration_ms: number;
  entity_count_raw: number;
  entity_count_normalized: number;
}

// ── Unwrapped analysis payload (from the $analyze-note FHIR Bundle response) ──

export interface AnalyzeResponse {
  entities_raw: RawEntity[];
  entities_normalized: NormalizedEntity[];
  categorized_entities: CategorizedEntities;
  diagnoses: Diagnosis[];
  pipeline_meta?: PipelineMeta | null;
}

// ── Error envelope (FastAPI HTTPException detail) ─────────────────────────────

export interface ErrorResponse {
  error: string;
  stage?: string | null;
  detail?: unknown;
}

// ── GET /sys/health ──────────────────────────────────────────────────────────
// Shape from main.py sys_health(): per-service status + latency.

// "disabled" is neo4j-only -- set when the graph feature is off by config, not a failure.
export type ServiceStatus = "ok" | "degraded" | "down" | "disabled";

export interface ServiceHealth {
  status: ServiceStatus;
  latency_ms: number;
  http_status?: number;
  error?: string;
}

export interface SysHealthResponse {
  status: "ok" | "degraded";
  /** Display title from the chart's com.amd.aim.title annotation. */
  title?: string;
  services: {
    orchestrator: ServiceHealth;
    ner: ServiceHealth;
    embedding: ServiceHealth;
    llm: ServiceHealth;
    neo4j: ServiceHealth;
  };
}

// ── GET /pipeline ─────────────────────────────────────────────────────────────

export interface PipelineStage {
  step: number;
  name: string;
  type: "deterministic" | "llm";
  service: string;
}

export interface PipelineInfoResponse {
  stages: PipelineStage[];
}
