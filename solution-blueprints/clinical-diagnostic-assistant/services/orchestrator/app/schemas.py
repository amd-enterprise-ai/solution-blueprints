# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Shared Pydantic schemas used across the pipeline and API boundary.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, computed_field

# ── API boundary ──────────────────────────────────────────────────────────────


def _snomed_cui_url(cui: Optional[str]) -> Optional[str]:
    """Shared by every model below that carries a `cui` -- single source of truth
    for the SNOMED CT ontology-browser URL format."""
    return f"http://purl.bioontology.org/ontology/SNOMEDCT/{cui}" if cui else None


class AnalyzeRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=50_000, description="Raw clinical note (SOAP or free text)")


class IntakeGateVerdict(str, Enum):
    """Step 0's rejection verdicts. "sufficient" has no member here -- a
    sufficient outcome is represented by AnalyzeResponse.intake_gate being None."""

    INSUFFICIENT = "insufficient"
    OFF_TOPIC = "off_topic"


class IntakeGateResult(BaseModel):
    verdict: IntakeGateVerdict
    # LLM-generated and partially influenced by the submitted text (a mild prompt-injection
    # surface, not a security boundary -- worst case it forces a "sufficient"/"insufficient"
    # verdict, never anything more). Any future consumer must render this as plain text, never
    # HTML/markdown.
    reason: str


class AnalyzeResponse(BaseModel):
    entities_raw: List["RawEntity"]
    entities_normalized: List["NormalizedEntity"]
    categorized_entities: "CategorizedEntities"
    diagnoses: List["Diagnosis"]
    pipeline_meta: Optional["PipelineMeta"] = None
    intake_gate: Optional[IntakeGateResult] = None
    section_map: Optional["SectionMap"] = None


# ── Step 1 – preprocessing ────────────────────────────────────────────────────


class SectionMap(BaseModel):
    subjective: Optional[str] = None
    objective: Optional[str] = None
    assessment: Optional[str] = None
    plan: Optional[str] = None
    unclassified: Optional[str] = None


class NegationSpan(BaseModel):
    text: str
    start: int
    end: int
    trigger: str  # the negation word/phrase detected


class PreprocessedText(BaseModel):
    original: str
    normalized: str
    sentences: List[str]
    section_map: SectionMap
    negations: List[NegationSpan]
    abbreviations_expanded: Dict[str, str]  # abbrev → expansion (what was substituted)


# ── Step 2 – NER ──────────────────────────────────────────────────────────────


class RawEntity(BaseModel):
    text: str
    label: str
    start: int
    end: int
    source: str  # "gliner-biomed" | "medcat"
    negated: bool = False
    cui: Optional[str] = None  # UMLS/SNOMED concept ID (medcat-sourced only)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def cui_url(self) -> Optional[str]:
        return _snomed_cui_url(self.cui)


# ── Step 3 – aggregation ──────────────────────────────────────────────────────


class AggregatedEntity(BaseModel):
    text: str
    normalized_text: str  # lowercase, stripped – for comparison only
    label: str
    start: int
    end: int
    sources: List[str]  # models that detected this
    negated: bool = False
    cui: Optional[str] = None  # UMLS/SNOMED concept ID


# ── Step 4 – semantic normalization ──────────────────────────────────────────


class NormalizedEntity(BaseModel):
    canonical: str
    label: str
    variants: List[str]
    mention_count: int
    negated: bool = False
    cui: Optional[str] = None  # UMLS/SNOMED concept ID
    embedding: Optional[List[float]] = Field(default=None, exclude=True)  # never serialised out

    @computed_field  # type: ignore[prop-decorator]
    @property
    def cui_url(self) -> Optional[str]:
        return _snomed_cui_url(self.cui)


# ── Step 5 – categorization ───────────────────────────────────────────────────


class CategorizedEntities(BaseModel):
    symptoms: List[str] = []
    diseases: List[str] = []
    findings: List[str] = []
    procedures: List[str] = []
    other: List[str] = []


# ── Steps 6-9 – diagnoses ─────────────────────────────────────────────────────


class DiagnosisSubgraphNode(BaseModel):
    cui: str
    name: str


class DiagnosisSubgraphEdge(BaseModel):
    source_cui: str
    target_cui: str
    relationship_type: str


class DiagnosisSubgraph(BaseModel):
    # False when the diagnosis's cui isn't a node in our curated graph at all — distinct
    # from "no supporting evidence found" (in_graph=True, empty layers). The curated
    # graph covers up to 75,000 concepts across 8 semantic categories, not the full
    # SNOMED vocabulary, so most diagnosis CUIs will legitimately not be in_graph.
    in_graph: bool
    layer1_nodes: List[DiagnosisSubgraphNode] = []  # direct (1-hop) neighbors of the diagnosis, unfiltered
    layer1_edges: List[DiagnosisSubgraphEdge] = []  # diagnosis -> layer1 node
    layer2_nodes: List[DiagnosisSubgraphNode] = []  # neighbors of layer1 nodes, capped (see step13's MAX_TOTAL_NODES)
    layer2_edges: List[DiagnosisSubgraphEdge] = []  # layer1 node -> layer2 node (real parent, not the diagnosis)
    # Internal signal for step14_diagnosis_grounding.py's confidence boost only -- never
    # rendered by the frontend. True when at least one layer1 neighbor is also an entity
    # this note's own extraction pipeline independently found.
    note_grounded: bool = False


class ConceptMetadata(BaseModel):
    cui: str
    preferred_name: str
    synonyms: List[str] = []

    @computed_field  # type: ignore[prop-decorator]
    @property
    def cui_url(self) -> Optional[str]:
        return _snomed_cui_url(self.cui)


class Diagnosis(BaseModel):
    name: str
    confidence: float = Field(..., ge=0.0, le=1.0)
    evidence: List[str]
    reasoning: Optional[str] = None
    consistency_note: Optional[str] = None
    cui: Optional[str] = None  # UMLS/SNOMED concept ID, attached post-consistency-check
    supporting_subgraph: Optional[DiagnosisSubgraph] = None  # None when disabled or uncoded

    @computed_field  # type: ignore[prop-decorator]
    @property
    def cui_url(self) -> Optional[str]:
        return _snomed_cui_url(self.cui)


# ── observability ─────────────────────────────────────────────────────────────


class StageTimer(BaseModel):
    stage: str
    duration_ms: float


class PipelineMeta(BaseModel):
    stage_timings: List[StageTimer]
    total_duration_ms: float
    entity_count_raw: int
    entity_count_normalized: int


# ── error ─────────────────────────────────────────────────────────────────────


class ErrorResponse(BaseModel):
    error: str
    stage: Optional[str] = None
    detail: Optional[Any] = None
