// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useCallback, useRef, useState } from "react";
import type { AnalyzeRequest, AnalyzeResponse, Diagnosis, ErrorResponse } from "../types/api";
import { parseAnalysisBundle, type FhirBundle } from "../utils/fhirBundle";

/**
 * Wraps POST /Composition/$analyze-note (FHIR $analyze-note operation).
 * Sends a FHIR Parameters resource wrapping the note text, parses the
 * returned document Bundle via parseAnalysisBundle, and adapts the result
 * back into the AnalyzeResponse shape the rest of the component tree
 * consumes -- surfaces loading/error, and reports wall-clock time.
 *
 * NOTE: parseAnalysisBundle reconstructs everything the API response shape
 * needs -- entities_raw, entities_normalized, all five categorized_entities
 * buckets, the flat diagnosis list (including cui_url and consistency_note),
 * and diagnoses[].supporting_subgraph (the knowledge-graph data DiagnosisGraph
 * / GraphPanelContent render) -- except pipeline_meta, which the Bundle has no
 * representation for and is deliberately left null, and
 * supporting_subgraph.note_grounded, an internal-only signal
 * (step14_diagnosis_grounding.py's confidence boost) that is never rendered by
 * the frontend and isn't reconstructable from the Bundle, so it's always set
 * to false as a documented unused placeholder (matches api.ts's own comment
 * on this field).
 *
 * Results are cached by note id so re-selecting an analyzed note shows its
 * result instantly without re-running the (slow, costly) pipeline. The cache
 * lives here and is exposed so the sidebar (status pills) and pipeline column
 * can read it.
 */

export type AnalyzePhase = "idle" | "loading" | "success" | "error";

export interface AnalyzeState {
  phase: AnalyzePhase;
  result: AnalyzeResponse | null;
  error: string | null;
  wallMs: number | null;
}

const IDLE: AnalyzeState = { phase: "idle", result: null, error: null, wallMs: null };

async function postAnalyze(text: string): Promise<AnalyzeResponse> {
  const body: AnalyzeRequest = {
    resourceType: "Parameters",
    parameter: [{ name: "note", valueString: text }],
  };
  const resp = await fetch("/Composition/$analyze-note", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!resp.ok) {
    let msg = `HTTP ${resp.status}`;
    try {
      // Errors arrive as a FHIR OperationOutcome, so the diagnostic text lives
      // at issue[0].details.text -- the legacy detail/error keys are kept only as a
      // fallback for any non-FHIR responder in front of the orchestrator.
      const j = (await resp.json()) as ErrorResponse & {
        detail?: unknown;
        issue?: Array<{ details?: { text?: string } }>;
      };
      const fhirText = j.issue?.[0]?.details?.text;
      const detail = j.detail;
      if (fhirText) msg = fhirText;
      else if (typeof detail === "string") msg = detail;
      else if (detail && typeof detail === "object") msg = JSON.stringify(detail);
      else if (j.error) msg = j.error;
    } catch {
      /* keep HTTP status message */
    }
    throw new Error(msg);
  }

  const bundle = (await resp.json()) as FhirBundle;
  const result = parseAnalysisBundle(bundle);

  const diagnoses: Diagnosis[] = result.diagnoses.map((d) => ({
    name: d.name,
    confidence: d.confidence,
    evidence: d.evidence,
    reasoning: d.reasoning,
    cui: d.cui,
    cui_url: d.cuiUrl,
    consistency_note: d.consistencyNote,
    supporting_subgraph: d.subgraph
      ? {
          in_graph: d.subgraph.inGraph,
          layer1_nodes: d.subgraph.layer1Nodes,
          layer1_edges: d.subgraph.layer1Edges.map((e) => ({
            source_cui: e.sourceCui,
            target_cui: e.targetCui,
            relationship_type: e.relationshipType,
          })),
          layer2_nodes: d.subgraph.layer2Nodes,
          layer2_edges: d.subgraph.layer2Edges.map((e) => ({
            source_cui: e.sourceCui,
            target_cui: e.targetCui,
            relationship_type: e.relationshipType,
          })),
          // Internal-only signal (step14_diagnosis_grounding.py's confidence boost) --
          // never rendered by the frontend, and not reconstructable from the Bundle.
          // Unused placeholder, matches api.ts's own comment on this field.
          note_grounded: false,
        }
      : null,
  }));

  return {
    entities_raw: result.rawEntities.map((e) => ({
      text: e.text,
      label: e.label,
      start: e.start,
      end: e.end,
      source: e.source,
      negated: e.negated,
      cui: e.cui,
      cui_url: e.cuiUrl,
    })),
    entities_normalized: result.normalizedEntities.map((e) => ({
      canonical: e.canonical,
      label: e.label,
      variants: e.variants,
      mention_count: e.mentionCount,
      negated: e.negated,
      cui: e.cui,
      cui_url: e.cuiUrl,
    })),
    categorized_entities: result.categorizedEntities,
    diagnoses,
    pipeline_meta: null,
  };
}

export function useAnalyze() {
  const [state, setState] = useState<AnalyzeState>(IDLE);
  const cache = useRef<Map<number, AnalyzeResponse>>(new Map());

  const showCached = useCallback((noteId: number) => {
    const cached = cache.current.get(noteId);
    if (cached) {
      setState({
        phase: "success",
        result: cached,
        error: null,
        wallMs: cached.pipeline_meta?.total_duration_ms ?? null,
      });
    } else {
      setState(IDLE);
    }
  }, []);

  const run = useCallback(async (noteId: number, text: string) => {
    setState({ phase: "loading", result: null, error: null, wallMs: null });
    const t0 = performance.now();
    try {
      const result = await postAnalyze(text);
      const wallMs = Math.round(performance.now() - t0);
      cache.current.set(noteId, result);
      setState({
        phase: "success",
        result,
        error: null,
        wallMs: result.pipeline_meta?.total_duration_ms ?? wallMs,
      });
    } catch (err) {
      setState({
        phase: "error",
        result: null,
        error: err instanceof Error ? err.message : String(err),
        wallMs: null,
      });
    }
  }, []);

  const isCached = useCallback((noteId: number) => cache.current.has(noteId), []);

  return { state, run, showCached, isCached, cache };
}
