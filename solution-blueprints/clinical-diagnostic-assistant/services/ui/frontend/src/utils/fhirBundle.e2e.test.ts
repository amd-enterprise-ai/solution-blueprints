// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

/**
 * Cross-service regression test: `services/orchestrator/tests/fhir_e2e_fixture.py`
 * builds a deliberately rich AnalyzeResponse and dumps the REAL orchestrator's
 * Bundle output to __fixtures__/realistic_bundle.json (a static, committed
 * fixture -- regenerate it by hand per the command in `fhir_e2e_fixture.py`'s
 * module docstring if the backend's extension shapes change). This test proves
 * the real backend and this parser agree on the wire shape for every entity
 * bucket, every negation path, and all three DiagnosisSubgraph in_graph
 * states at once.
 */
import { describe, expect, it } from "vitest";
import { parseAnalysisBundle, type FhirBundle } from "./fhirBundle";
import realisticBundle from "./__fixtures__/realistic_bundle.json";

describe("parseAnalysisBundle against a real orchestrator-produced Bundle", () => {
  const result = parseAnalysisBundle(realisticBundle as FhirBundle);

  it("reconstructs raw entities", () => {
    expect(result.rawEntities).toHaveLength(3);
    expect(result.rawEntities.find((e) => e.text === "chest pain")?.negated).toBe(true);
  });

  it("reconstructs normalized entities across every bucket", () => {
    expect(result.normalizedEntities).toHaveLength(8);
    expect(result.categorizedEntities.symptoms).toEqual(expect.arrayContaining(["Fever", "Chest pain"]));
    expect(result.categorizedEntities.diseases).toEqual(expect.arrayContaining(["Erythema migrans", "Ruled-out appendicitis"]));
    expect(result.categorizedEntities.findings).toEqual(["Elevated ESR"]);
    expect(result.categorizedEntities.procedures).toEqual(expect.arrayContaining(["Knee X-ray", "Lumbar puncture"]));
    expect(result.categorizedEntities.other).toEqual(["Connecticut hiking exposure"]);
  });

  it("reconstructs negation on the disease-Condition and Procedure paths, not just Observation", () => {
    const disease = result.normalizedEntities.find((e) => e.canonical === "Ruled-out appendicitis");
    expect(disease?.negated).toBe(true);
    const procedure = result.normalizedEntities.find((e) => e.canonical === "Lumbar puncture");
    expect(procedure?.negated).toBe(true);
  });

  it("reconstructs all three subgraph in_graph states", () => {
    expect(result.diagnoses).toHaveLength(3);
    const lyme = result.diagnoses.find((d) => d.name === "Lyme disease");
    expect(lyme?.subgraph?.inGraph).toBe(true);
    expect(lyme?.subgraph?.layer1Nodes.length).toBeGreaterThan(1);
    expect(lyme?.subgraph?.layer2Nodes.length).toBeGreaterThan(0);
    const ra = result.diagnoses.find((d) => d.name === "Rheumatoid arthritis");
    expect(ra?.subgraph?.inGraph).toBe(true);
    expect(ra?.subgraph?.layer1Edges).toEqual([]); // zero-edges case
    const uncoded = result.diagnoses.find((d) => d.name === "Uncoded diagnosis");
    expect(uncoded?.subgraph?.inGraph).toBe(false);
  });
});
