# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
One-time (or re-run-safely, since it upserts on `provider`) script: registers
this deployment's medgemma endpoint as a Langfuse "LLM Connection" (Settings ->
LLM Connections), so Langfuse's own UI (Playground, Langfuse-native
LLM-as-judge features) can call it directly. Distinct from this project's own
SDK-based usage tracing (the orchestrator's and this evaluator's own generation
spans) -- this is Langfuse calling medgemma itself, with no app code involved.

Usage:
    python register_llm_connection.py
"""
from __future__ import annotations

import os
from typing import Any


def register(client: Any) -> None:
    llm_base_url = os.environ.get("LLM_BASE_URL", "http://medgemma:8000")
    llm_model = os.environ.get("LLM_MODEL", "google/medgemma-27b-it")
    client.llm_connections.upsert(
        provider="medgemma",
        adapter="openai",
        secret_key="not-required",
        base_url=f"{llm_base_url}/v1",
        custom_models=[llm_model],
    )


def main() -> None:
    # Note: `LangfuseAPI` is not re-exported from the top-level `langfuse`
    # package in the pinned SDK (langfuse==4.14.4) -- only `langfuse.api`
    # exposes it (the class's own docstring example says
    # `from langfuse import LangfuseAPI`, but that import fails with this
    # version).
    from langfuse.api import LangfuseAPI

    client = LangfuseAPI(
        base_url=os.environ.get("LANGFUSE_HOST", "http://localhost:80"),
        username=os.environ["LANGFUSE_PUBLIC_KEY"],
        password=os.environ["LANGFUSE_SECRET_KEY"],
    )
    register(client)
    print("Registered medgemma as a Langfuse LLM Connection (provider='medgemma').")


if __name__ == "__main__":
    main()
