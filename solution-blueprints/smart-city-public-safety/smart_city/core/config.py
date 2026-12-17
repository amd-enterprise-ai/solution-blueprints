# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Load config/main.yaml into validated settings, resolving ${VAR} and ${VAR:-default}
references from the environment.
"""

import os
import re
from typing import List

import yaml
from pydantic import BaseModel, Field


class LLMConfig(BaseModel):
    """Connection to the OpenAI-compatible endpoint that serves the report LLM."""

    base_url: str = "http://vllm-llm:8000"
    # Empty resolves the model from the endpoint's /v1/models on first use. Set it to
    # pin one: a vLLM --served-model-name alias, or a provider slug for a hosted API.
    model: str = ""
    # Optional API key, required for hosted providers such as OpenRouter.
    # Set via LLM_API_KEY env var; leave empty for local vLLM (no auth).
    api_key: str = ""


class RAGConfig(BaseModel):
    """Milvus + embedding config for RAG."""

    milvus_host: str = "milvus"
    milvus_port: int = 19530
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    # Base URL of the embedding service (TEI, or any OpenAI-compatible /v1/embeddings
    # endpoint). Empty selects the local sentence-transformers model.
    embed_base_url: str = ""
    chunk_size: int = 500
    chunk_overlap: int = 50
    # Directory whose files are ingested into Milvus on startup
    docs_ingest_path: str = "/app/smart_city/docs/policy"
    # Comma-separated glob patterns for ingestible file types
    docs_glob: str = "**/*.md,**/*.pdf"


class StorageConfig(BaseModel):
    """Database connection config."""

    database_url: str = ""


class APIConfig(BaseModel):
    """Settings of the API application."""

    # Display title. The chart passes its com.amd.aim.title annotation in as APP_TITLE,
    # and the dashboard reads it from the health endpoint.
    title: str = "Smart City Public Safety"
    # "instinct" or "radeon". The chart passes its platform in as GPU_PLATFORM, and the
    # dashboard labels the GPU after it where the driver reports no product name.
    gpu_platform: str = ""
    cors_origins: List[str] = Field(
        default_factory=lambda: [
            "http://localhost:5173",
            "http://localhost:3000",
        ]
    )


class AppSettings(BaseModel):
    """Root application settings assembled from all YAML sections."""

    llm: LLMConfig = LLMConfig()
    rag: RAGConfig = RAGConfig()
    storage: StorageConfig = StorageConfig()
    api: APIConfig = APIConfig()


def _resolve_env_vars(value: str) -> str:
    """Resolve ${VAR} and ${VAR:-default} references from the environment.

    ``${VAR}`` becomes an empty string when VAR is unset. ``${VAR:-default}`` becomes
    the default only when VAR is unset; an empty value is kept.
    """

    def _replace(match: re.Match) -> str:
        content = match.group(1)
        if ":-" in content:
            var_name, default = content.split(":-", 1)
            env_val = os.environ.get(var_name)
            return env_val if env_val is not None else default
        return os.environ.get(content, "")

    return re.sub(r"\$\{([^}]+)\}", _replace, value)


def _resolve_dict(obj):
    """Resolve environment references in every string of a nested dict or list."""
    if isinstance(obj, dict):
        return {k: _resolve_dict(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_resolve_dict(i) for i in obj]
    if isinstance(obj, str):
        return _resolve_env_vars(obj)
    return obj


def _load_yaml(path: str) -> dict:
    """Load a YAML file and resolve its environment references.

    Raises:
        FileNotFoundError: If the YAML file does not exist.
    """
    if not os.path.exists(path):
        raise FileNotFoundError(f"Config file not found: {path}")
    with open(path, "r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}
    return _resolve_dict(raw)


def load_config(
    main_yaml_path: str = "smart_city/config/main.yaml",
) -> AppSettings:
    """Load and validate main.yaml into AppSettings.

    Raises:
        FileNotFoundError: If the config file is missing.
        pydantic.ValidationError: If config values fail validation.
    """
    return AppSettings(**_load_yaml(main_yaml_path))
