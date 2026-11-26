// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { describe, expect, it } from "vitest";
import { parseAnalysisBundle, type FhirBundle } from "./fhirBundle";

function makeBundle(
  entries: Array<{ fullUrl: string; resource: { resourceType: string; id: string; [key: string]: unknown } }>,
): FhirBundle {
  return { resourceType: "Bundle", type: "document", entry: entries };
}

describe("parseAnalysisBundle", () => {
  it("extracts diagnoses from Condition + RiskAssessment pairs", () => {
    const bundle = makeBundle([
      {
        fullUrl: "urn:uuid:cond1",
        resource: {
          resourceType: "Condition",
          id: "cond1",
          code: { text: "Lyme Disease", coding: [{ system: "http://snomed.info/sct", code: "23502006" }] },
          evidence: [{ code: [{ text: "bull's-eye rash" }] }],
        },
      },
      {
        fullUrl: "urn:uuid:risk1",
        resource: {
          resourceType: "RiskAssessment",
          id: "risk1",
          condition: { reference: "urn:uuid:cond1" },
          prediction: [{ probabilityDecimal: 0.8, rationale: "classic triad" }],
        },
      },
    ]);

    const result = parseAnalysisBundle(bundle);

    expect(result.diagnoses).toEqual([
      {
        name: "Lyme Disease",
        cui: "23502006",
        cuiUrl: "http://purl.bioontology.org/ontology/SNOMEDCT/23502006",
        confidence: 0.8,
        evidence: ["bull's-eye rash"],
        reasoning: "classic triad",
        consistencyNote: null,
        subgraph: null,
      },
    ]);
  });

  it("derives cuiUrl from the Condition's coding and consistencyNote from the RiskAssessment's note", () => {
    const bundle = makeBundle([
      {
        fullUrl: "urn:uuid:cond1",
        resource: {
          resourceType: "Condition",
          id: "cond1",
          code: { text: "Lyme Disease", coding: [{ system: "http://snomed.info/sct", code: "23502006" }] },
        },
      },
      {
        fullUrl: "urn:uuid:risk1",
        resource: {
          resourceType: "RiskAssessment",
          id: "risk1",
          condition: { reference: "urn:uuid:cond1" },
          prediction: [{ probabilityDecimal: 0.8 }],
          note: [{ text: "Consistent with the reported exposure history." }],
        },
      },
    ]);

    const [diagnosis] = parseAnalysisBundle(bundle).diagnoses;

    expect(diagnosis.cuiUrl).toBe("http://purl.bioontology.org/ontology/SNOMEDCT/23502006");
    expect(diagnosis.consistencyNote).toBe("Consistent with the reported exposure history.");
  });

  it("leaves cuiUrl null when the Condition carries no coding", () => {
    const bundle = makeBundle([
      { fullUrl: "urn:uuid:cond1", resource: { resourceType: "Condition", id: "cond1", code: { text: "Unknown" } } },
      {
        fullUrl: "urn:uuid:risk1",
        resource: {
          resourceType: "RiskAssessment",
          id: "risk1",
          condition: { reference: "urn:uuid:cond1" },
          prediction: [{ probabilityDecimal: 0.2 }],
        },
      },
    ]);

    const [diagnosis] = parseAnalysisBundle(bundle).diagnoses;

    expect(diagnosis.cuiUrl).toBeNull();
    expect(diagnosis.consistencyNote).toBeNull();
  });

  it("pairs each RiskAssessment with its own Condition by reference, not array position", () => {
    // The two RiskAssessments are deliberately emitted in the REVERSE order of their
    // Conditions -- pairing by array index would silently swap the two diagnoses.
    const bundle = makeBundle([
      {
        fullUrl: "urn:uuid:condA",
        resource: {
          resourceType: "Condition",
          id: "condA",
          code: { text: "Lyme Disease", coding: [{ code: "23502006" }] },
          evidence: [{ code: [{ text: "bull's-eye rash" }] }],
        },
      },
      {
        fullUrl: "urn:uuid:condB",
        resource: {
          resourceType: "Condition",
          id: "condB",
          code: { text: "Rheumatoid Arthritis", coding: [{ code: "69896004" }] },
          evidence: [{ code: [{ text: "symmetric joint pain" }] }],
        },
      },
      {
        fullUrl: "urn:uuid:riskB",
        resource: {
          resourceType: "RiskAssessment",
          id: "riskB",
          condition: { reference: "urn:uuid:condB" },
          prediction: [{ probabilityDecimal: 0.35, rationale: "seronegative pattern" }],
        },
      },
      {
        fullUrl: "urn:uuid:riskA",
        resource: {
          resourceType: "RiskAssessment",
          id: "riskA",
          condition: { reference: "urn:uuid:condA" },
          prediction: [{ probabilityDecimal: 0.8, rationale: "classic triad" }],
        },
      },
    ]);

    const { diagnoses } = parseAnalysisBundle(bundle);

    expect(diagnoses).toHaveLength(2);
    const byName = Object.fromEntries(diagnoses.map((d) => [d.name, d]));
    expect(byName["Lyme Disease"].confidence).toBe(0.8);
    expect(byName["Lyme Disease"].reasoning).toBe("classic triad");
    expect(byName["Lyme Disease"].evidence).toEqual(["bull's-eye rash"]);
    expect(byName["Lyme Disease"].cuiUrl).toBe("http://purl.bioontology.org/ontology/SNOMEDCT/23502006");
    expect(byName["Rheumatoid Arthritis"].confidence).toBe(0.35);
    expect(byName["Rheumatoid Arthritis"].reasoning).toBe("seronegative pattern");
    expect(byName["Rheumatoid Arthritis"].evidence).toEqual(["symmetric joint pain"]);
  });

  it("extracts disease and procedure entities, excluding differential-diagnosis Conditions", () => {
    const metaExt = (bucket: string) => [
      {
        url: "http://aimsb-clinical-diagnostic-assistant.example/fhir/StructureDefinition/entity-nlp-metadata",
        extension: [{ url: "bucket", valueString: bucket }],
      },
    ];
    const bundle = makeBundle([
      {
        fullUrl: "urn:uuid:cond1",
        resource: {
          resourceType: "Condition",
          id: "cond1",
          code: { text: "Type 2 diabetes" },
          category: [{ coding: [{ code: "problem-list-item" }] }],
          extension: metaExt("diseases"),
        },
      },
      {
        fullUrl: "urn:uuid:cond2",
        resource: {
          resourceType: "Condition",
          id: "cond2",
          code: { text: "Lyme Disease" },
          category: [{ coding: [{ code: "encounter-diagnosis" }] }],
          extension: metaExt("diseases"),
        },
      },
      {
        fullUrl: "urn:uuid:proc1",
        resource: { resourceType: "Procedure", id: "proc1", code: { text: "Chest X-ray" }, extension: metaExt("procedures") },
      },
      { fullUrl: "urn:uuid:obs1", resource: { resourceType: "Observation", id: "obs1", code: { text: "Fatigue" } } },
    ]);

    const { categorizedEntities } = parseAnalysisBundle(bundle);

    expect(categorizedEntities.diseases).toEqual(["Type 2 diabetes"]);
    expect(categorizedEntities.diseases).not.toContain("Lyme Disease");
    expect(categorizedEntities.procedures).toEqual(["Chest X-ray"]);
  });

  it("reads the DiagnosticReport's conclusion", () => {
    const bundle = makeBundle([
      { fullUrl: "urn:uuid:r1", resource: { resourceType: "DiagnosticReport", id: "r1", conclusion: "Most likely: Lyme Disease" } },
    ]);

    expect(parseAnalysisBundle(bundle).conclusion).toBe("Most likely: Lyme Disease");
  });

  it("returns an empty diagnoses list and no conclusion for a bundle with neither", () => {
    const result = parseAnalysisBundle(makeBundle([]));
    expect(result.diagnoses).toEqual([]);
    expect(result.conclusion).toBeNull();
    expect(result.categorizedEntities).toEqual({ symptoms: [], diseases: [], findings: [], procedures: [], other: [] });
  });

  it("handles a Condition with no cui coding (text-only)", () => {
    const bundle = makeBundle([
      { fullUrl: "urn:uuid:cond1", resource: { resourceType: "Condition", id: "cond1", code: { text: "Unknown Disease" } } },
      { fullUrl: "urn:uuid:risk1", resource: { resourceType: "RiskAssessment", id: "risk1", condition: { reference: "urn:uuid:cond1" }, prediction: [{ probabilityDecimal: 0.3 }] } },
    ]);

    const result = parseAnalysisBundle(bundle);
    expect(result.diagnoses[0].cui).toBeNull();
    expect(result.diagnoses[0].evidence).toEqual([]);
  });
});

describe("raw entity restoration", () => {
  it("parses raw-entity-mention extensions off the Composition", () => {
    const bundle = makeBundle([
      {
        fullUrl: "urn:uuid:comp1",
        resource: {
          resourceType: "Composition",
          id: "comp1",
          extension: [
            {
              url: "http://aimsb-clinical-diagnostic-assistant.example/fhir/StructureDefinition/raw-entity-mention",
              extension: [
                { url: "text", valueString: "fever" },
                { url: "label", valueString: "SYMPTOM" },
                { url: "start", valueInteger: 0 },
                { url: "end", valueInteger: 5 },
                { url: "source", valueString: "gliner-biomed" },
                { url: "negated", valueBoolean: false },
              ],
            },
          ],
        },
      },
    ]);
    const result = parseAnalysisBundle(bundle);
    expect(result.rawEntities).toEqual([
      { text: "fever", label: "SYMPTOM", start: 0, end: 5, source: "gliner-biomed", negated: false, cui: null, cuiUrl: null },
    ]);
  });
});

describe("normalized entity + categorized_entities restoration", () => {
  it("reconstructs an Observation-backed entity into the symptoms bucket", () => {
    const bundle = makeBundle([
      {
        fullUrl: "urn:uuid:obs1",
        resource: {
          resourceType: "Observation",
          id: "obs1",
          status: "final",
          code: { text: "Fatigue" },
          extension: [
            {
              url: "http://aimsb-clinical-diagnostic-assistant.example/fhir/StructureDefinition/entity-nlp-metadata",
              extension: [
                { url: "label", valueString: "SYMPTOM" },
                { url: "mentionCount", valueInteger: 2 },
                { url: "bucket", valueString: "symptoms" },
                { url: "variant", valueString: "fatigue" },
                { url: "variant", valueString: "tired" },
              ],
            },
          ],
        },
      },
    ]);
    const result = parseAnalysisBundle(bundle);
    expect(result.normalizedEntities).toEqual([
      { canonical: "Fatigue", label: "SYMPTOM", variants: ["fatigue", "tired"], mentionCount: 2, negated: false, cui: null, cuiUrl: null },
    ]);
    expect(result.categorizedEntities.symptoms).toEqual(["Fatigue"]);
  });

  it("keeps an uncategorized-bucket entity in normalizedEntities but out of every categorized_entities bucket", () => {
    const bundle = makeBundle([
      {
        fullUrl: "urn:uuid:obs1",
        resource: {
          resourceType: "Observation",
          id: "obs1",
          status: "final",
          code: { text: "Mystery finding" },
          extension: [
            {
              url: "http://aimsb-clinical-diagnostic-assistant.example/fhir/StructureDefinition/entity-nlp-metadata",
              extension: [
                { url: "label", valueString: "FINDING" },
                { url: "mentionCount", valueInteger: 1 },
                { url: "bucket", valueString: "uncategorized" },
              ],
            },
          ],
        },
      },
    ]);
    const result = parseAnalysisBundle(bundle);
    expect(result.normalizedEntities).toHaveLength(1);
    expect(result.normalizedEntities[0].canonical).toBe("Mystery finding");
    expect(Object.values(result.categorizedEntities).flat()).not.toContain("Mystery finding");
  });
});

describe("KG subgraph restoration", () => {
  const kgExt = (children: unknown[]) => ({
    url: "http://aimsb-clinical-diagnostic-assistant.example/fhir/StructureDefinition/supporting-knowledge-graph",
    extension: children,
  });

  it("returns null when no KG extension is present", () => {
    const bundle = makeBundle([
      { fullUrl: "urn:uuid:cond1", resource: { resourceType: "Condition", id: "cond1", code: { text: "Lyme Disease" } } },
      { fullUrl: "urn:uuid:risk1", resource: { resourceType: "RiskAssessment", id: "risk1", condition: { reference: "urn:uuid:cond1" }, prediction: [{ probabilityDecimal: 0.8 }] } },
    ]);
    expect(parseAnalysisBundle(bundle).diagnoses[0].subgraph).toBeNull();
  });

  it("distinguishes in_graph=false from in_graph=true-with-zero-edges", () => {
    const notInGraph = makeBundle([
      { fullUrl: "urn:uuid:cond1", resource: { resourceType: "Condition", id: "cond1", code: { text: "X" }, extension: [kgExt([{ url: "inGraph", valueBoolean: false }])] } },
      { fullUrl: "urn:uuid:risk1", resource: { resourceType: "RiskAssessment", id: "risk1", condition: { reference: "urn:uuid:cond1" }, prediction: [{ probabilityDecimal: 0.5 }] } },
    ]);
    const zeroEdges = makeBundle([
      { fullUrl: "urn:uuid:cond1", resource: { resourceType: "Condition", id: "cond1", code: { text: "X", coding: [{ code: "999" }] }, extension: [kgExt([{ url: "inGraph", valueBoolean: true }])] } },
      { fullUrl: "urn:uuid:risk1", resource: { resourceType: "RiskAssessment", id: "risk1", condition: { reference: "urn:uuid:cond1" }, prediction: [{ probabilityDecimal: 0.5 }] } },
    ]);
    expect(parseAnalysisBundle(notInGraph).diagnoses[0].subgraph).toEqual({ inGraph: false, layer1Nodes: [], layer2Nodes: [], layer1Edges: [], layer2Edges: [] });
    const zr = parseAnalysisBundle(zeroEdges).diagnoses[0].subgraph;
    expect(zr?.inGraph).toBe(true);
    expect(zr?.layer1Nodes).toEqual([{ cui: "999", name: "X" }]); // just the diagnosis's own prepended node
    expect(zr?.layer1Edges).toEqual([]);
  });

  it("reconstructs full node/edge shape across both hops", () => {
    const bundle = makeBundle([
      {
        fullUrl: "urn:uuid:cond1",
        resource: {
          resourceType: "Condition", id: "cond1", code: { text: "Lyme Disease", coding: [{ code: "23502006" }] },
          extension: [kgExt([
            { url: "inGraph", valueBoolean: true },
            { url: "node", extension: [{ url: "concept", valueCodeableConcept: { coding: [{ code: "200936003", display: "erythema migrans" }] } }, { url: "layer", valueInteger: 1 }] },
            { url: "node", extension: [{ url: "concept", valueCodeableConcept: { coding: [{ code: "56717001", display: "Borrelia burgdorferi" }] } }, { url: "layer", valueInteger: 2 }] },
            { url: "edge", extension: [{ url: "sourceCui", valueString: "23502006" }, { url: "targetCui", valueString: "200936003" }, { url: "relationshipType", valueCoding: { code: "ASSOCIATED_WITH" } }, { url: "hop", valueInteger: 1 }] },
            { url: "edge", extension: [{ url: "sourceCui", valueString: "200936003" }, { url: "targetCui", valueString: "56717001" }, { url: "relationshipType", valueCoding: { code: "CAUSATIVE_AGENT" } }, { url: "hop", valueInteger: 2 }] },
          ])],
        },
      },
      { fullUrl: "urn:uuid:risk1", resource: { resourceType: "RiskAssessment", id: "risk1", condition: { reference: "urn:uuid:cond1" }, prediction: [{ probabilityDecimal: 0.8 }] } },
    ]);
    const sg = parseAnalysisBundle(bundle).diagnoses[0].subgraph;
    expect(sg?.layer1Nodes).toEqual([{ cui: "23502006", name: "Lyme Disease" }, { cui: "200936003", name: "erythema migrans" }]);
    expect(sg?.layer2Nodes).toEqual([{ cui: "56717001", name: "Borrelia burgdorferi" }]);
    expect(sg?.layer1Edges).toEqual([{ sourceCui: "23502006", targetCui: "200936003", relationshipType: "ASSOCIATED_WITH" }]);
    expect(sg?.layer2Edges).toEqual([{ sourceCui: "200936003", targetCui: "56717001", relationshipType: "CAUSATIVE_AGENT" }]);
  });
});
