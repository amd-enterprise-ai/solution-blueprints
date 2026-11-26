# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import os

# NOTE: Helm sets LLM_BASE_URL from the `aimchart-llm.url` subchart helper,
# which already includes the "/v1" suffix. Don't append /v1 again when
# building request paths.
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "http://localhost:8000/v1")
LLM_MODEL = os.getenv("LLM_MODEL", "Qwen/Qwen3-32B")
LLM_API_KEY = os.getenv("LLM_API_KEY", "no-key-required")
# Qwen3's chain-of-thought "thinking" mode is ON by default and can add tens of
# seconds + thousands of tokens per turn -- unwanted for a fast retail
# assistant. Disabled by default (see as_llm._thinking_kwargs); set
# LLM_ENABLE_THINKING=true to restore the server default.
LLM_ENABLE_THINKING = os.getenv("LLM_ENABLE_THINKING", "false").strip().lower() in ("1", "true", "yes")

# VLM (Mistral-Small-3.2-24B) for image understanding on the product_search
# route. Helm wires VLM_BASE_URL from `retail.serviceUrls` -> `vlm`, which uses
# the SAME `aimchart-llm.url` helper as the LLM, so it likewise already carries
# the "/v1" suffix -- don't append it again in as_vlm.py.
# The model name env is `VLM_MODEL_NAME` in values.yaml (asymmetric with
# LLM_MODEL); both `VLM_MODEL` and `VLM_MODEL_NAME` are accepted so the
# chart's existing env var name works without changes.
VLM_BASE_URL = os.getenv("VLM_BASE_URL", "http://localhost:8100/v1")
VLM_MODEL = os.getenv("VLM_MODEL") or os.getenv("VLM_MODEL_NAME", "mistralai/Mistral-Small-3.2-24B-Instruct-2506")
VLM_API_KEY = os.getenv("VLM_API_KEY", "no-key-required")

SESSION_STORE_URL = os.getenv("SESSION_STORE_URL", "http://localhost:8003")
# how many past messages to pull from session-store as context for each turn
HISTORY_LIMIT = int(os.getenv("HISTORY_LIMIT", "20"))

# Helm wires PRODUCT_SEARCH_URL into assistant-server's $computed env block
# (main-deployment.yaml). Plain http, no /v1 -- product-search is not an
# OpenAI-compatible endpoint, it exposes POST /search directly.
PRODUCT_SEARCH_URL = os.getenv("PRODUCT_SEARCH_URL", "http://localhost:8001")
# how many catalog hits to fold into the responder's context / return as cards
SEARCH_TOP_K = int(os.getenv("SEARCH_TOP_K", "8"))

# safety-gate (input/output guardrails). Helm wires SAFETY_GATE_URL into
# assistant-server's $computed env block (main-deployment.yaml). Plain http,
# no /v1 -- safety-gate exposes POST /check directly. SAFETY_ENABLED is an
# escape hatch to disable both guard checks without redeploying the chart;
# SAFETY_TIMEOUT bounds each guard call (the client fails open on timeout).
SAFETY_GATE_URL = os.getenv("SAFETY_GATE_URL", "http://localhost:8002")
SAFETY_ENABLED = os.getenv("SAFETY_ENABLED", "true").strip().lower() in ("1", "true", "yes")
SAFETY_TIMEOUT = float(os.getenv("SAFETY_TIMEOUT_SECONDS", "20"))

# Conversational preference clarification: before showing product_search/
# bundle results, the assistant may ask one short clarifying question (color,
# fit, occasion, ...) and filter/score results by the answer -- see
# assistant_server/search/. Off by default; product-search's own structured-
# filter plumbing is unconditional infrastructure and needs no flag of its
# own -- this is the only switch, gating whether assistant-server ever asks
# or ever sends a filter.
PREFERENCE_CLARIFY_ENABLED = os.getenv("PREFERENCE_CLARIFY_ENABLED", "false").strip().lower() in ("1", "true", "yes")

HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "8000"))
