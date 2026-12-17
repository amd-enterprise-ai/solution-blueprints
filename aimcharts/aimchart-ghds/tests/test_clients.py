# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import pytest
from fakes import start_llm_stub
from ghds.clients import discover_model, make_chat, models_reachable


@pytest.fixture
def llm_server():
    base, seen, stop = start_llm_stub()
    yield base, seen
    stop()


def test_chat_sends_a_deterministic_request_and_returns_the_reply(llm_server):
    base, seen = llm_server
    assert make_chat(base, "stub-model")("say hi", max_tokens=42) == "hello"
    method, path, auth, payload = seen[0]
    assert (method, path, auth) == ("POST", "/v1/chat/completions", None)
    assert payload["model"] == "stub-model"
    assert payload["temperature"] == 0
    assert payload["max_tokens"] == 42
    assert payload["messages"] == [{"role": "user", "content": "say hi"}]


def test_api_key_is_sent_as_a_bearer_token(llm_server):
    base, seen = llm_server
    make_chat(base, "m", api_key="secret")("x")
    assert seen[0][2] == "Bearer secret"


def test_model_is_discovered_from_the_models_endpoint(llm_server):
    base, _ = llm_server
    assert discover_model(base) == "stub-model"


def test_models_reachable_is_true_for_a_live_server_and_false_for_a_dead_one(llm_server):
    base, _ = llm_server
    assert models_reachable(base) is True
    assert models_reachable("http://127.0.0.1:9/v1") is False
