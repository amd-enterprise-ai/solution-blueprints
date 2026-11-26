# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Centralised configuration via environment variables.
"""

from __future__ import annotations

from typing import List

from pydantic import Field
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # Display title, set from the chart's com.amd.aim.title annotation; the UI reads it from /sys/health.
    app_title: str = Field("Clinical Diagnostic Assistant", env="APP_TITLE")

    # ── downstream service URLs ────────────────────────────────────────────
    llm_base_url: str = Field("http://localhost:8000", env="LLM_BASE_URL")
    ner_base_url: str = Field("http://localhost:8001", env="NER_BASE_URL")
    embedding_base_url: str = Field("http://localhost:8002", env="EMBEDDING_BASE_URL")
    medcat_base_url: str = Field("http://localhost:8004", env="MEDCAT_BASE_URL")
    # Off in the standard profile: no MedCAT service is deployed, so concept linking (step 2) and diagnosis
    # coding (step 12) are skipped instead of retrying against a missing service.
    medcat_enabled: bool = Field(True, env="MEDCAT_ENABLED")

    # ── LLM parameters ────────────────────────────────────────────────────
    llm_model: str = Field("google/medgemma-27b-it", env="LLM_MODEL")
    llm_temperature: float = Field(0.1, env="LLM_TEMPERATURE")
    llm_max_tokens: int = Field(2048, env="LLM_MAX_TOKENS")
    llm_timeout: float = Field(120.0, env="LLM_TIMEOUT")
    llm_api_key: str = Field("", env="LLM_API_KEY")

    # ── NER / embedding timeouts ──────────────────────────────────────────
    ner_timeout: float = Field(30.0, env="NER_TIMEOUT")
    embedding_timeout: float = Field(30.0, env="EMBEDDING_TIMEOUT")
    http_max_retries: int = Field(2, env="HTTP_MAX_RETRIES")

    # ── clustering / ranking thresholds ──────────────────────────────────
    entity_similarity_threshold: float = Field(0.85, env="ENTITY_SIMILARITY_THRESHOLD")
    diagnosis_min_confidence: float = Field(0.25, env="DIAGNOSIS_MIN_CONFIDENCE")

    # ── text preprocessing ────────────────────────────────────────────────
    expand_abbreviations: bool = Field(True, env="EXPAND_ABBREVIATIONS")

    # ── Medgemma Langfuse tracing ────────────────────────────────────────────
    # Credentials (LANGFUSE_PUBLIC_KEY/SECRET_KEY/HOST) and the environment tag
    # (LANGFUSE_TRACING_ENVIRONMENT) are read directly by the Langfuse SDK itself, not
    # through this Settings class. LANGFUSE_TRACING_ENABLED below is ALSO a native
    # Langfuse SDK env var, checked independently by the SDK itself -- setting it to
    # "false" disables the whole client (including the root span and
    # propagate_attributes), not just this app's own trace_name-gated LLMClient calls.
    # This Settings field exists so LLMClient can check the flag directly without
    # importing the SDK's internal env-var reader. Note: pydantic-settings treats
    # "0"/"no"/"off" as false, while the SDK only checks `!= "false"` -- keep this env
    # var literally "true"/"false" so the two never disagree.
    langfuse_tracing_enabled: bool = Field(True, env="LANGFUSE_TRACING_ENABLED")

    # ── Intake sufficiency / guardrail gate ────────────────────────────────
    # Runs before Step 1 (see step0_intake_gate.py). Fails open on any
    # internal error -- this flag is the only way to disable it outright,
    # e.g. for a bulk eval run.
    sufficiency_gate_enabled: bool = Field(True, env="SUFFICIENCY_GATE_ENABLED")
    sufficiency_gate_timeout: float = Field(15.0, env="SUFFICIENCY_GATE_TIMEOUT")

    # ── CORS ──────────────────────────────────────────────────────────────
    # Comma-separated list of allowed origins.
    # Set to "*" for fully open (dev only).
    # When running behind nginx, the ui service origin is the only one needed.
    cors_origins: str = Field("*", env="CORS_ORIGINS")

    # ── observability ─────────────────────────────────────────────────────
    log_level: str = Field("INFO", env="LOG_LEVEL")
    debug_pipeline: bool = Field(False, env="DEBUG_PIPELINE")

    # ── service ───────────────────────────────────────────────────────────
    app_port: int = Field(8003, env="APP_PORT")

    # ── Knowledge Graph (Neo4j) — optional, degrades gracefully when off ──
    graph_enabled: bool = Field(True, env="GRAPH_ENABLED")
    neo4j_uri: str = Field("bolt://localhost:7687", env="NEO4J_URI")
    neo4j_username: str = Field("neo4j", env="NEO4J_USERNAME")
    neo4j_password: str = Field("", env="NEO4J_PASSWORD")
    kg_traversal_max_hints: int = Field(50, env="KG_TRAVERSAL_MAX_HINTS")
    # ge=0.0: step14_diagnosis_grounding.py's whole design is "boost-only, never a
    # penalty" -- a negative value here would silently invert that invariant and could
    # push Diagnosis.confidence below its own schema floor (assignment bypasses
    # pydantic validation, only construction enforces it). Caught loudly at startup
    # instead of silently corrupting every request's ranking.
    diagnosis_grounding_boost: float = Field(0.05, ge=0.0, env="DIAGNOSIS_GROUNDING_BOOST")

    def cors_origins_list(self) -> List[str]:
        """Parse CORS_ORIGINS env var into a list."""
        raw = self.cors_origins.strip()
        if raw == "*":
            return ["*"]
        return [o.strip() for o in raw.split(",") if o.strip()]

    model_config = {"env_file": ".env", "case_sensitive": False}


settings = Settings()
