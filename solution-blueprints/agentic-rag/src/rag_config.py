# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import os
import sys
import time
import urllib.parse
from functools import lru_cache
from typing import Final, cast

import requests

# All configuration is read from environment variables set by the Helm template.
# Service URLs and model names have NO hardcoded defaults: a missing value
# surfaces as an explicit error rather than masking a misconfiguration.

__all__ = [
    "TITLE",
    "API_PORT",
    "MCP_URL",
    "EMBEDDING_URL",
    "VLLM_API_KEY",
    "VLLM_MODEL",
    "CHROMADB_URL",
    "CHROMADB_HOST",
    "CHROMADB_PORT",
    "CHUNK_SIZE",
    "CHUNK_OVERLAP",
    "EMBED_MAX_TOKENS",
    "get_embed_tokenizer",
    "get_embed_model",
    "get_gen_model",
    "get_vllm_base_url",
    "TOP_K_DOCS",
    "MAX_SEARCHES",
    "LLM_TEMPERATURE",
    "MIN_TOP_K",
    "MAX_TOP_K",
    "MIN_MAX_SEARCHES",
    "MAX_MAX_SEARCHES",
    "MIN_TEMPERATURE",
    "MAX_TEMPERATURE",
    "validate_runtime_config",
    "MAX_RETRIES",
    "INITIAL_DELAY",
    "BACKOFF_FACTOR",
    "EMBEDDING_TIMEOUT",
]

TITLE = "Agentic RAG (MCP Architecture)"
API_PORT = int(os.getenv("API_PORT", "7860"))

# MCP_URL: The MCP Streamable HTTP endpoint used for tool discovery and invocation.
MCP_URL: Final[str] = cast(str, os.getenv("MCP_URL", "http://localhost:8000/mcp"))

# Required by components that talk to the embedding service (knowledge-mcp).
# Empty when not set; consumers fail loudly via get_embed_model().
EMBEDDING_URL: Final[str] = os.getenv("EMBEDDING_URL", "")

VLLM_API_KEY = os.getenv("VLLM_API_KEY", "")
VLLM_MODEL = os.getenv("VLLM_MODEL", "")  # Optional override; bypasses /models auto-detection.

# ChromaDB connection: supports either a full URL or separate host/port
CHROMADB_URL = cast(str, os.getenv("CHROMADB_URL", ""))
CHROMADB_HOST = cast(str, os.getenv("CHROMADB_HOST", ""))
CHROMADB_PORT = int(os.getenv("CHROMADB_PORT", "8000"))

# Chunking parameters for document splitting.
# CHUNK_SIZE/CHUNK_OVERLAP are interpreted as TOKENS when the embedding-model
# tokenizer is available (default), otherwise as a conservative char-count.
CHUNK_SIZE = int(os.getenv("CHUNK_SIZE", "300"))
CHUNK_OVERLAP = int(os.getenv("CHUNK_OVERLAP", "60"))
TOP_K_DOCS = int(os.getenv("TOP_K_DOCS", "6"))  # Number of chunks to retrieve per query
MAX_SEARCHES = int(os.getenv("MAX_SEARCHES", "3"))
LLM_TEMPERATURE = float(os.getenv("LLM_TEMPERATURE", "0"))

# Request values are bounded to prevent accidental high-cost retrieval/generation.
MIN_TOP_K = 1
MAX_TOP_K = 50
MIN_MAX_SEARCHES = 1
MAX_MAX_SEARCHES = 10
MIN_TEMPERATURE = 0.0
MAX_TEMPERATURE = 2.0

# Hard upper bound enforced by the embedding model (e.g. 512 for e5-large).
# Inputs are truncated below this to leave margin for special / instruction tokens.
EMBED_MAX_TOKENS = int(os.getenv("EMBED_MAX_TOKENS", "512"))

# Retry parameters for transient service failures (e.g. embedding calls)
MAX_RETRIES = int(os.getenv("MAX_RETRIES", "3"))
INITIAL_DELAY = float(os.getenv("INITIAL_DELAY", "1.0"))
BACKOFF_FACTOR = float(os.getenv("BACKOFF_FACTOR", "2.0"))
EMBEDDING_TIMEOUT: int = int(os.getenv("EMBEDDING_TIMEOUT", "120"))

# Number of retries when auto-detecting model names at startup.
# The init container already gates the main pod on /health, so this is a
# safety net for transient blips rather than a long startup wait.
INIT_RETRIES = int(os.getenv("INIT_RETRIES", "3"))


def _bounded(value, name: str, lower, upper):
    if value < lower or value > upper:
        raise ValueError(f"{name} must be between {lower} and {upper}")
    return value


def validate_runtime_config(
    top_k: int = TOP_K_DOCS,
    max_searches: int = MAX_SEARCHES,
    temperature: float = LLM_TEMPERATURE,
) -> tuple[int, int, float]:
    """Validate request/runtime controls before they reach retrieval or the LLM."""
    return (
        int(_bounded(int(top_k), "top_k", MIN_TOP_K, MAX_TOP_K)),
        int(_bounded(int(max_searches), "max_searches", MIN_MAX_SEARCHES, MAX_MAX_SEARCHES)),
        float(_bounded(float(temperature), "temperature", MIN_TEMPERATURE, MAX_TEMPERATURE)),
    )


def _detect_model(base_url: str, with_auth: bool = False) -> str:
    """Query an OpenAI-compatible /models endpoint and return the first model id.

    Raises RuntimeError after INIT_RETRIES failed attempts. The Helm init
    container guarantees the service is reachable before the app starts, so
    failures here indicate a real misconfiguration rather than a startup race.
    """
    base = base_url if base_url.endswith("/") else f"{base_url}/"
    url = urllib.parse.urljoin(base, "models")
    headers = {"Authorization": f"Bearer {VLLM_API_KEY}"} if with_auth and VLLM_API_KEY else {}
    last_err = ""
    for retry in range(INIT_RETRIES):
        if retry != 0:
            time.sleep(2**retry)
        try:
            r = requests.get(url, headers=headers, timeout=5.0)
            if r.status_code == 200:
                data = r.json().get("data", [])
                if data:
                    return data[0]["id"]
                last_err = f"{url} returned no models"
            else:
                last_err = f"{url} returned HTTP {r.status_code}"
        except Exception as e:
            last_err = f"{url}: {e}"
            print(f"Model auto-detection failed for {base_url}: {e}", file=sys.stderr)
    raise RuntimeError(f"Failed to auto-detect model after {INIT_RETRIES} attempts: {last_err}")


@lru_cache(maxsize=1)
def get_vllm_base_url() -> str:
    url = os.getenv("VLLM_URL", "")
    if not url:
        raise RuntimeError("VLLM_URL env var must be set")
    url = url.rstrip("/")
    if not url.endswith("/v1"):
        url = f"{url}/v1"
    return url


@lru_cache(maxsize=1)
def get_embed_model() -> str:
    """Return the embedding model name auto-detected from EMBEDDING_URL."""
    if not EMBEDDING_URL:
        raise RuntimeError("EMBEDDING_URL env var must be set")
    base = EMBEDDING_URL.rstrip("/")
    if base.endswith("/embeddings"):
        base = base[: -len("/embeddings")]
    return _detect_model(base)


@lru_cache(maxsize=1)
def get_gen_model() -> str:
    """Return the generation model name; respects VLLM_MODEL override."""
    if VLLM_MODEL:
        return VLLM_MODEL
    return _detect_model(get_vllm_base_url(), with_auth=True)


# Lazy tokenizer loader for token-aware chunking + input truncation.
_TOKENIZER_CACHE: dict = {}


def get_embed_tokenizer():
    """Return a HuggingFace tokenizer for EMBED_MODEL, or None if unavailable.

    Loaded once and cached. A None result is also cached so we don't retry
    repeatedly when transformers/sentencepiece aren't installed or the model
    can't be downloaded.
    """
    if "tokenizer" in _TOKENIZER_CACHE:
        return _TOKENIZER_CACHE["tokenizer"]
    model = get_embed_model()
    try:
        from transformers import AutoTokenizer

        tok = AutoTokenizer.from_pretrained(model)
    except Exception as e:
        print(
            f"Could not load tokenizer for {model}: {e}. "
            "Falling back to char-based chunking (less accurate for non-English text).",
            file=sys.stderr,
        )
        tok = None
    _TOKENIZER_CACHE["tokenizer"] = tok
    return tok
