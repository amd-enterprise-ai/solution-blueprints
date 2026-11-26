# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Pipeline Orchestrator

Wires the intake gate and all 14 pipeline steps together. Each step is wrapped in a timer stage.
Intermediate outputs are logged in debug mode.
"""

from __future__ import annotations

import logging
import sys

from app.clients.embedding_client import EmbeddingClient
from app.clients.llm_client import LLMClient
from app.clients.medcat_client import MedCATClient
from app.clients.neo4j_client import Neo4jClient
from app.clients.ner_client import NERClient
from app.config import settings
from app.schemas import AnalyzeResponse, CategorizedEntities, PipelineMeta, StageTimer
from app.utils.timing import PipelineTimer
from langfuse import get_client

from .step0_intake_gate import check_intake_sufficiency
from .step1_preprocess import preprocess
from .step2_ner import extract_entities
from .step3_aggregate import aggregate_entities
from .step4_embeddings import normalize_entities
from .step5_categorize import categorize_entities
from .step6_graph_context import build_graph_context
from .step7_candidates import generate_candidates
from .step8_reasoning import reason_over_candidates
from .step9_ranking import rank_diagnoses
from .step10_consistency import check_consistency
from .step11_diagnosis_filter import filter_low_confidence
from .step12_diagnosis_coding import attach_diagnosis_codes
from .step13_diagnosis_subgraph import attach_supporting_subgraphs
from .step14_diagnosis_grounding import apply_graph_grounding

logger = logging.getLogger(__name__)


class PipelineOrchestrator:
    """
    Holds shared client instances and executes the pipeline.
    Instantiate once at application startup (lifespan).
    """

    def __init__(self) -> None:
        self.ner = NERClient()
        self.embedder = EmbeddingClient()
        self.llm = LLMClient()
        self.medcat = MedCATClient(base_url=settings.medcat_base_url) if settings.medcat_enabled else None
        self.neo4j = (
            Neo4jClient(settings.neo4j_uri, settings.neo4j_username, settings.neo4j_password)
            if settings.graph_enabled
            else None
        )

    async def run(self, text: str) -> AnalyzeResponse:
        timer = PipelineTimer()
        debug = settings.debug_pipeline

        # Starting the root span is guarded in ISOLATION from running the pipeline below --
        # a real pipeline exception must propagate normally exactly once, never be mistaken
        # for a tracing failure and cause the pipeline body to run a second time.
        span_cm = None
        try:
            span_cm = get_client().start_as_current_observation(as_type="span", name="analyze_pipeline")
            span_cm.__enter__()
        except Exception as exc:
            logger.warning("[Tracing] Failed to start root span, continuing without it: %s", exc)
            span_cm = None

        try:
            # ── Step 0: Intake Sufficiency / Guardrail Gate ──────────────────────
            with timer.stage("step0_intake_gate"):
                gate_result = await check_intake_sufficiency(text, self.llm)

            if gate_result is not None:
                return AnalyzeResponse(
                    entities_raw=[],
                    entities_normalized=[],
                    categorized_entities=CategorizedEntities(),
                    diagnoses=[],
                    intake_gate=gate_result,
                    pipeline_meta=PipelineMeta(
                        stage_timings=[StageTimer(stage=k, duration_ms=v) for k, v in timer.timings().items()],
                        total_duration_ms=timer.total_ms(),
                        entity_count_raw=0,
                        entity_count_normalized=0,
                    ),
                )

            # ── Step 1: Advanced Preprocessing ───────────────────────────────────
            with timer.stage("step1_preprocess"):
                preprocessed = await preprocess(
                    text,
                    expand_abbreviations=settings.expand_abbreviations,
                    use_medgemma=getattr(settings, "preprocess_use_medgemma", False),
                    llm_client=self.llm,
                )
            logger.info(
                "[Step 1] sentences=%d sections=%s negations=%d abbrevs=%d",
                len(preprocessed.sentences),
                [k for k, v in preprocessed.section_map.model_dump().items() if v],
                len(preprocessed.negations),
                len(preprocessed.abbreviations_expanded),
            )
            if debug:
                logger.debug("[Step 1] Normalized text:\n%s", preprocessed.normalized[:500])

            # ── Step 2: Hybrid NER (GLiNER + MedCAT) ─────────────────────────────
            with timer.stage("step2_ner"):
                raw_entities = await extract_entities(
                    preprocessed,
                    ner_client=self.ner,
                    medcat_client=self.medcat,
                )
            logger.info("[Step 2] Raw entities after hybrid merge: %d", len(raw_entities))
            if debug:
                for e in raw_entities:
                    logger.debug(
                        "  [%s|%s] %s (neg=%s, cui=%s, conf=%.2f)",
                        e.source,
                        e.label,
                        e.text,
                        e.negated,
                        e.cui,
                        getattr(e, "confidence", 1.0),
                    )

            # ── Step 3: Aggregation ───────────────────────────────────────────────
            with timer.stage("step3_aggregate"):
                aggregated = aggregate_entities(raw_entities)
            logger.info("[Step 3] Aggregated entities: %d", len(aggregated))

            # ── Step 4: Semantic Normalization ────────────────────────────────────
            with timer.stage("step4_embeddings"):
                normalized = await normalize_entities(aggregated, self.embedder)
            logger.info("[Step 4] Normalized clusters: %d", len(normalized))

            # ── Step 5: Categorization ────────────────────────────────────────────
            with timer.stage("step5_categorize"):
                categorized = await categorize_entities(normalized, self.llm)
            logger.info(
                "[Step 5] symptoms=%d diseases=%d findings=%d procedures=%d",
                len(categorized.symptoms),
                len(categorized.diseases),
                len(categorized.findings),
                len(categorized.procedures),
            )

            # ── Step 6: Graph Context ─────────────────────────────────────────────
            with timer.stage("step6_graph_context"):
                graph_hints = await build_graph_context(categorized, normalized, self.neo4j)
            logger.info("[Step 6] Graph hints: %d", len(graph_hints))

            # ── Step 7: Candidate Generation ──────────────────────────────────────
            with timer.stage("step7_candidates"):
                candidates = await generate_candidates(categorized, self.llm, graph_hints=graph_hints)
            logger.info("[Step 7] Candidates: %d", len(candidates))

            # ── Step 8: LLM Reasoning ─────────────────────────────────────────────
            with timer.stage("step8_reasoning"):
                diagnoses = await reason_over_candidates(
                    original_note=preprocessed.normalized,
                    categorized=categorized,
                    candidates=candidates,
                    client=self.llm,
                    graph_hints=graph_hints,
                )
            logger.info("[Step 8] Diagnoses from reasoning: %d", len(diagnoses))

            # ── Step 9: Ranking ───────────────────────────────────────────────────
            with timer.stage("step9_ranking"):
                diagnoses = rank_diagnoses(diagnoses)
            logger.info("[Step 9] Diagnoses after ranking: %d", len(diagnoses))

            # ── Step 10: Consistency Check ────────────────────────────────────────
            with timer.stage("step10_consistency"):
                diagnoses = await check_consistency(diagnoses, categorized, self.llm)
            logger.info("[Step 10] Diagnoses after consistency check: %d", len(diagnoses))

            # ── Step 11: Diagnosis Confidence Filter ──────────────────────────────
            with timer.stage("step11_diagnosis_filter"):
                diagnoses = filter_low_confidence(diagnoses)
            logger.info("[Step 11] Diagnoses after confidence floor: %d", len(diagnoses))

            # ── Step 12: Diagnosis Coding ──────────────────────────────────────────
            with timer.stage("step12_diagnosis_coding"):
                diagnoses = await attach_diagnosis_codes(diagnoses, normalized, self.medcat)
            logger.info("[Step 12] %d/%d diagnoses coded", sum(1 for d in diagnoses if d.cui), len(diagnoses))

            # ── Step 13: Diagnosis Subgraph ────────────────────────────────────────
            with timer.stage("step13_diagnosis_subgraph"):
                diagnoses = await attach_supporting_subgraphs(diagnoses, normalized, self.neo4j)
            logger.info(
                "[Step 13] %d/%d diagnoses have a supporting subgraph",
                sum(1 for d in diagnoses if d.supporting_subgraph is not None),
                len(diagnoses),
            )

            # ── Step 14: Diagnosis Grounding ───────────────────────────────────────
            with timer.stage("step14_diagnosis_grounding"):
                diagnoses = apply_graph_grounding(diagnoses)
            logger.info("[Step 14] Diagnoses after graph grounding: %d", len(diagnoses))

            # ── Assemble response ──────────────────────────────────────────────────
            # Steps whose client is None ran as real no-ops (graceful standard-profile short-circuit, see
            # __init__) -- their near-zero recorded duration is accurate but still implies they
            # "ran" to anyone reading Stage Timings; drop them so this section only ever shows
            # steps that actually did something.
            skipped = set()
            if self.neo4j is None:
                skipped |= {"step6_graph_context", "step13_diagnosis_subgraph"}
            if self.medcat is None:
                skipped.add("step12_diagnosis_coding")
            timings = {k: v for k, v in timer.timings().items() if k not in skipped}
            meta = PipelineMeta(
                stage_timings=[StageTimer(stage=k, duration_ms=v) for k, v in timings.items()],
                total_duration_ms=timer.total_ms(),
                entity_count_raw=len(raw_entities),
                entity_count_normalized=len(normalized),
            )

            return AnalyzeResponse(
                entities_raw=raw_entities,
                entities_normalized=normalized,
                categorized_entities=categorized,
                diagnoses=diagnoses,
                pipeline_meta=meta,
                section_map=preprocessed.section_map,
            )
        finally:
            if span_cm is not None:
                try:
                    span_cm.__exit__(*sys.exc_info())
                except Exception as exc:
                    logger.warning("[Tracing] Failed to close root span: %s", exc)
