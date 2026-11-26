// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

/**
 * Parses the FHIR document Bundle POST /Composition/$analyze-note returns
 * into the same flat shape this app's rendering components expect,
 * translating at the boundary so no FHIR-specific shape leaks into the UI
 * components. See docs/FHIR_API_REFERENCE.md for the Bundle this reads.
 * Only minimal local types are declared here (just the fields this file
 * actually reads), not a full FHIR type library -- this module only ever
 * READS a Bundle, it never constructs one.
 *
 * This file reconstructs every part of the pipeline's analysis output that
 * the FHIR Bundle carries -- raw entity mentions, normalized entities, all
 * five categorized_entities buckets, and the per-diagnosis KG subgraph --
 * except `pipeline_meta` (the Bundle has no representation for it) and
 * `DiagnosisSubgraph.note_grounded` (an internal-only field the frontend
 * never reads; `ParsedSubgraph` itself carries no such field).
 */

interface FhirExtension {
  url: string;
  valueString?: string;
  valueInteger?: number;
  valueBoolean?: boolean;
  valueCodeableConcept?: FhirCodeableConcept;
  valueCoding?: { system?: string; code?: string; display?: string };
  extension?: FhirExtension[];
}

interface FhirCodeableConcept {
  text?: string;
  coding?: Array<{ system?: string; code?: string; display?: string }>;
}

interface FhirReference {
  reference?: string;
}

interface FhirComposition {
  resourceType: "Composition";
  id: string;
  extension?: FhirExtension[];
}

interface FhirObservation {
  resourceType: "Observation";
  id: string;
  code?: FhirCodeableConcept;
  interpretation?: FhirCodeableConcept[];
  extension?: FhirExtension[];
}

interface FhirCondition {
  resourceType: "Condition";
  id: string;
  code?: FhirCodeableConcept;
  category?: FhirCodeableConcept[];
  verificationStatus?: FhirCodeableConcept;
  evidence?: Array<{ code?: FhirCodeableConcept[] }>;
  extension?: FhirExtension[];
}

interface FhirProcedure {
  resourceType: "Procedure";
  id: string;
  code?: FhirCodeableConcept;
  status?: string;
  extension?: FhirExtension[];
}

interface FhirRiskAssessment {
  resourceType: "RiskAssessment";
  id: string;
  condition?: FhirReference;
  prediction?: Array<{ probabilityDecimal?: number; rationale?: string }>;
  note?: Array<{ text?: string }>;
}

interface FhirDiagnosticReport {
  resourceType: "DiagnosticReport";
  id: string;
  conclusion?: string;
}

type FhirResource =
  | FhirComposition
  | FhirObservation
  | FhirCondition
  | FhirProcedure
  | FhirRiskAssessment
  | FhirDiagnosticReport
  | { resourceType: string; id: string };

export interface FhirBundle {
  resourceType: "Bundle";
  type: string;
  entry?: Array<{ fullUrl?: string; resource: FhirResource }>;
}

export interface ParsedRawEntity {
  text: string;
  label: string;
  start: number;
  end: number;
  source: string;
  negated: boolean;
  cui: string | null;
  cuiUrl: string | null;
}

export interface ParsedNormalizedEntity {
  canonical: string;
  label: string;
  variants: string[];
  mentionCount: number;
  negated: boolean;
  cui: string | null;
  cuiUrl: string | null;
}

export interface ParsedCategorizedEntities {
  symptoms: string[];
  diseases: string[];
  findings: string[];
  procedures: string[];
  other: string[];
}

export interface ParsedSubgraphNode {
  cui: string;
  name: string;
}

export interface ParsedSubgraphEdge {
  sourceCui: string;
  targetCui: string;
  relationshipType: string;
}

export interface ParsedSubgraph {
  inGraph: boolean;
  layer1Nodes: ParsedSubgraphNode[];
  layer1Edges: ParsedSubgraphEdge[];
  layer2Nodes: ParsedSubgraphNode[];
  layer2Edges: ParsedSubgraphEdge[];
}

export interface ParsedDiagnosis {
  name: string;
  cui: string | null;
  cuiUrl: string | null;
  confidence: number;
  evidence: string[];
  reasoning: string | null;
  consistencyNote: string | null;
  subgraph: ParsedSubgraph | null;
}

export interface AnalyzeResult {
  diagnoses: ParsedDiagnosis[];
  rawEntities: ParsedRawEntity[];
  normalizedEntities: ParsedNormalizedEntity[];
  categorizedEntities: ParsedCategorizedEntities;
  conclusion: string | null;
}

const ENTITY_METADATA_URL = "http://aimsb-clinical-diagnostic-assistant.example/fhir/StructureDefinition/entity-nlp-metadata";
const RAW_MENTION_URL = "http://aimsb-clinical-diagnostic-assistant.example/fhir/StructureDefinition/raw-entity-mention";
const KG_SUBGRAPH_URL = "http://aimsb-clinical-diagnostic-assistant.example/fhir/StructureDefinition/supporting-knowledge-graph";

/** Mirrors app/schemas.py's _snomed_cui_url (and the mock's copy of it). */
function snomedCuiUrl(cui: string | null): string | null {
  return cui ? `http://purl.bioontology.org/ontology/SNOMEDCT/${cui}` : null;
}

function resourcesOf<T extends FhirResource>(bundle: FhirBundle, resourceType: string): T[] {
  return (bundle.entry ?? [])
    .map((e) => e.resource)
    .filter((r): r is T => r.resourceType === resourceType);
}

function findExt(exts: FhirExtension[] | undefined, url: string): FhirExtension | undefined {
  return exts?.find((e) => e.url === url);
}

function findAllExt(exts: FhirExtension[] | undefined, url: string): FhirExtension[] {
  return (exts ?? []).filter((e) => e.url === url);
}

function parseRawEntity(ext: FhirExtension): ParsedRawEntity {
  const c = ext.extension ?? [];
  const get = (url: string) => c.find((e) => e.url === url);
  const cui = get("concept")?.valueCodeableConcept?.coding?.[0]?.code ?? null;
  return {
    text: get("text")?.valueString ?? "",
    label: get("label")?.valueString ?? "",
    start: get("start")?.valueInteger ?? 0,
    end: get("end")?.valueInteger ?? 0,
    source: get("source")?.valueString ?? "",
    negated: get("negated")?.valueBoolean ?? false,
    cui,
    cuiUrl: snomedCuiUrl(cui),
  };
}

interface ParsedEntityMetadata {
  label: string;
  mentionCount: number;
  variants: string[];
  bucket: keyof ParsedCategorizedEntities | null;
}

const CATEGORIZED_BUCKETS: Array<keyof ParsedCategorizedEntities> = ["symptoms", "diseases", "findings", "procedures", "other"];

function parseEntityMetadata(ext: FhirExtension): ParsedEntityMetadata {
  const c = ext.extension ?? [];
  const get = (url: string) => c.find((e) => e.url === url);
  const rawBucket = get("bucket")?.valueString ?? "other";
  const bucket = (CATEGORIZED_BUCKETS as string[]).includes(rawBucket) ? (rawBucket as keyof ParsedCategorizedEntities) : null;
  return {
    label: get("label")?.valueString ?? "",
    mentionCount: get("mentionCount")?.valueInteger ?? 0,
    variants: c.filter((e) => e.url === "variant").map((e) => e.valueString ?? ""),
    bucket,
  };
}

function parseSubgraph(extensions: FhirExtension[] | undefined): ParsedSubgraph | null {
  const kg = findExt(extensions, KG_SUBGRAPH_URL);
  if (!kg) return null;
  const children = kg.extension ?? [];
  const inGraph = children.find((e) => e.url === "inGraph")?.valueBoolean ?? false;

  const nodes = children
    .filter((e) => e.url === "node")
    .map((e) => {
      const c = e.extension ?? [];
      const concept = c.find((x) => x.url === "concept")?.valueCodeableConcept;
      const coding = concept?.coding?.[0];
      return {
        node: { cui: coding?.code ?? "", name: coding?.display ?? concept?.text ?? "" },
        layer: c.find((x) => x.url === "layer")?.valueInteger ?? 1,
      };
    });
  const edges = children
    .filter((e) => e.url === "edge")
    .map((e) => {
      const c = e.extension ?? [];
      return {
        edge: {
          sourceCui: c.find((x) => x.url === "sourceCui")?.valueString ?? "",
          targetCui: c.find((x) => x.url === "targetCui")?.valueString ?? "",
          relationshipType: c.find((x) => x.url === "relationshipType")?.valueCoding?.code ?? "",
        },
        hop: c.find((x) => x.url === "hop")?.valueInteger ?? 1,
      };
    });

  return {
    inGraph,
    layer1Nodes: nodes.filter((n) => n.layer === 1).map((n) => n.node),
    layer2Nodes: nodes.filter((n) => n.layer === 2).map((n) => n.node),
    layer1Edges: edges.filter((e) => e.hop === 1).map((e) => e.edge),
    layer2Edges: edges.filter((e) => e.hop === 2).map((e) => e.edge),
  };
}

export function parseAnalysisBundle(bundle: FhirBundle): AnalyzeResult {
  const compositions = resourcesOf<FhirComposition>(bundle, "Composition");
  const observations = resourcesOf<FhirObservation>(bundle, "Observation");
  const conditions = resourcesOf<FhirCondition>(bundle, "Condition");
  const procedures = resourcesOf<FhirProcedure>(bundle, "Procedure");
  const riskAssessments = resourcesOf<FhirRiskAssessment>(bundle, "RiskAssessment");
  const reports = resourcesOf<FhirDiagnosticReport>(bundle, "DiagnosticReport");

  const conditionById = new Map(conditions.map((c) => [c.id, c]));
  const diseaseConditions = conditions.filter((c) => c.category?.[0]?.coding?.[0]?.code === "problem-list-item");

  const rawEntities: ParsedRawEntity[] = findAllExt(compositions[0]?.extension, RAW_MENTION_URL).map(parseRawEntity);

  const categorizedEntities: ParsedCategorizedEntities = { symptoms: [], diseases: [], findings: [], procedures: [], other: [] };
  const normalizedEntities: ParsedNormalizedEntity[] = [];
  const collectEntity = (resource: { code?: FhirCodeableConcept; extension?: FhirExtension[] }, negated: boolean) => {
    const ext = findExt(resource.extension, ENTITY_METADATA_URL);
    if (!ext) return;
    const meta = parseEntityMetadata(ext);
    const cui = resource.code?.coding?.[0]?.code ?? null;
    normalizedEntities.push({
      canonical: resource.code?.text ?? "",
      label: meta.label,
      variants: meta.variants,
      mentionCount: meta.mentionCount,
      negated,
      cui,
      cuiUrl: snomedCuiUrl(cui),
    });
    if (meta.bucket) {
      categorizedEntities[meta.bucket].push(resource.code?.text ?? "");
    }
  };
  observations.forEach((o) => collectEntity(o, (o.interpretation ?? []).some((i) => i.coding?.[0]?.code === "NEG")));
  diseaseConditions.forEach((c) => collectEntity(c, c.verificationStatus?.coding?.[0]?.code === "refuted"));
  procedures.forEach((p) => collectEntity(p, p.status === "not-done"));

  const diagnoses: ParsedDiagnosis[] = riskAssessments
    .map((risk) => {
      const conditionId = risk.condition?.reference?.replace(/^urn:uuid:/, "");
      const condition = conditionId ? conditionById.get(conditionId) : undefined;
      if (!condition) return null;
      const prediction = risk.prediction?.[0];
      const cui = condition.code?.coding?.[0]?.code ?? null;
      const subgraph = parseSubgraph(condition.extension);
      if (subgraph && subgraph.inGraph) {
        subgraph.layer1Nodes = [{ cui: cui ?? "", name: condition.code?.text ?? "" }, ...subgraph.layer1Nodes];
      }
      return {
        name: condition.code?.text ?? "",
        cui,
        cuiUrl: snomedCuiUrl(cui),
        confidence: prediction?.probabilityDecimal ?? 0,
        evidence: (condition.evidence ?? []).flatMap((e) => (e.code ?? []).map((c) => c.text ?? "")),
        reasoning: prediction?.rationale ?? null,
        consistencyNote: risk.note?.[0]?.text ?? null,
        subgraph,
      };
    })
    .filter((d): d is ParsedDiagnosis => d !== null);

  return {
    diagnoses,
    rawEntities,
    normalizedEntities,
    categorizedEntities,
    conclusion: reports[0]?.conclusion ?? null,
  };
}
