// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import type { Diagnosis } from "../types/api";

export function sortDiagnosesByConfidence(diagnoses: Diagnosis[]): Diagnosis[] {
  return [...diagnoses].sort((a, b) => b.confidence - a.confidence);
}

export function hasSupportingGraph(diagnosis: Diagnosis): boolean {
  const subgraph = diagnosis.supporting_subgraph;
  return Boolean(subgraph?.in_graph && (subgraph.layer1_edges.length > 0 || subgraph.layer2_edges.length > 0));
}

// The curated KG's fixed set of relationship types -- always rendered as filter
// chips in GraphPanelContent, regardless of which types appear in any one diagnosis's
// graph (matches services/kg-populate's load_graph.py relationship type list).
export const RELATIONSHIP_TYPES = [
  "IS_A",
  "ASSOCIATED_WITH",
  "DUE_TO",
  "CAUSATIVE_AGENT",
  "FINDING_SITE",
  "ASSOCIATED_MORPHOLOGY",
  "PATHOLOGICAL_PROCESS",
  "CLINICAL_COURSE",
  "SEVERITY",
];

// Colorblind-safe palette (Okabe-Ito, extended to 9 entries) -- a secondary, redundant
// visual channel alongside the edge's own relationship-type text label, never a
// replacement for it.
export const RELATIONSHIP_TYPE_COLORS: Record<string, string> = {
  IS_A: "#0072B2",
  ASSOCIATED_WITH: "#E69F00",
  DUE_TO: "#D55E00",
  CAUSATIVE_AGENT: "#CC79A7",
  FINDING_SITE: "#009E73",
  ASSOCIATED_MORPHOLOGY: "#F0E442",
  PATHOLOGICAL_PROCESS: "#56B4E9",
  CLINICAL_COURSE: "#8C6D31",
  SEVERITY: "#9E9E9E",
};

export function getRelationshipColor(type: string, fallback: string): string {
  return RELATIONSHIP_TYPE_COLORS[type] ?? fallback;
}

// Short, human-friendly explanations of what each SNOMED CT relationship type
// means clinically -- shown as a hover hint on the relationship-type filter chips
// (GraphPanelContent) so a reader doesn't need to already know SNOMED's attribute
// model to understand what a given edge in the graph is asserting.
export const RELATIONSHIP_TYPE_DESCRIPTIONS: Record<string, string> = {
  IS_A: "This concept is a more specific kind of the connected concept (e.g., \"bacterial pneumonia\" is a kind of \"pneumonia\").",
  ASSOCIATED_WITH: "The two concepts are clinically linked, without a more specific causal, structural, or hierarchical relationship.",
  DUE_TO: "This concept is caused by, or occurs as a result of, the connected concept.",
  CAUSATIVE_AGENT: "The connected concept is the agent — an organism, drug, or substance — that causes this condition.",
  FINDING_SITE: "The connected concept is the body site or structure where this finding or disorder occurs.",
  ASSOCIATED_MORPHOLOGY: "The connected concept describes the structural or tissue-level abnormality underlying this condition.",
  PATHOLOGICAL_PROCESS: "The connected concept describes the underlying disease process involved (e.g., infectious, inflammatory).",
  CLINICAL_COURSE: "The connected concept describes how this condition typically develops or progresses over time (e.g., acute, chronic).",
  SEVERITY: "The connected concept describes how severe this condition typically is (e.g., mild, severe).",
};
