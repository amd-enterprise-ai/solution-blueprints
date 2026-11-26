# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import sys
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from register_llm_connection import register  # noqa: E402


def test_register_upserts_medgemma_as_an_openai_adapter_connection(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "http://medgemma:8000")
    monkeypatch.setenv("LLM_MODEL", "google/medgemma-27b-it")

    client = MagicMock()
    register(client)

    client.llm_connections.upsert.assert_called_once_with(
        provider="medgemma",
        adapter="openai",
        secret_key="not-required",
        base_url="http://medgemma:8000/v1",
        custom_models=["google/medgemma-27b-it"],
    )


def test_register_defaults_llm_base_url_and_model_when_unset(monkeypatch):
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)

    client = MagicMock()
    register(client)

    call = client.llm_connections.upsert.call_args.kwargs
    assert call["base_url"] == "http://medgemma:8000/v1"
    assert call["custom_models"] == ["google/medgemma-27b-it"]
