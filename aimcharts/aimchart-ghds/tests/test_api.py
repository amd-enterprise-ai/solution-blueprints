# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import subprocess
import sys
import urllib.error
from pathlib import Path
from typing import Dict

import ghds_api
import pytest
from fakes import FACTS, make_chat, make_predict, start_llm_stub
from fastapi.testclient import TestClient

SRC = Path(__file__).resolve().parent.parent / "src"
BODY = {"source": "The trial enrolled adults.", "summary": "A study of adults."}
NO_ERRORS: Dict[str, list] = {"omission": [], "fabrication": []}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "http://llm/v1")
    monkeypatch.setenv("NLI_MODEL", "nli-model")
    monkeypatch.setitem(ghds_api._state, "nli_predict", make_predict())
    monkeypatch.setattr(ghds_api, "discover_model", lambda base, key=None: "judge-model")
    monkeypatch.setattr(ghds_api, "make_chat", lambda base, model, key: make_chat())
    return TestClient(ghds_api.app)


def test_the_response_has_exactly_the_omission_and_fabrication_lists(client):
    reply = client.post("/v1/check", json=BODY)
    assert reply.status_code == 200
    assert reply.json() == NO_ERRORS


def test_a_confirmed_omission_comes_back_with_the_missing_fact(client, monkeypatch):
    monkeypatch.setattr(ghds_api, "make_chat", lambda base, model, key: make_chat(missing_facts={FACTS[0]}))
    monkeypatch.setitem(ghds_api._state, "nli_predict", make_predict(unentailed={FACTS[0]}))
    omissions = client.post("/v1/check", json=BODY).json()["omission"]
    assert [e["text"] for e in omissions] == [FACTS[0]]
    assert set(omissions[0]) == {"text", "reason"}


def test_an_unsupported_sentence_comes_back_as_a_fabrication(client, monkeypatch):
    monkeypatch.setitem(ghds_api._state, "nli_predict", make_predict(unentailed={BODY["summary"]}))
    fabrications = client.post("/v1/check", json=BODY).json()["fabrication"]
    assert [e["text"] for e in fabrications] == [BODY["summary"]]


def test_the_support_threshold_can_be_set_in_the_environment(client, monkeypatch):
    monkeypatch.setitem(ghds_api._state, "nli_predict", lambda premise, hypothesis: {"entailment": 0.01})
    assert client.post("/v1/check", json=BODY).json()["fabrication"] == []
    monkeypatch.setenv("SUPPORT_THRESHOLD", "0.05")
    assert len(client.post("/v1/check", json=BODY).json()["fabrication"]) == 1


@pytest.mark.parametrize("field", ["source", "summary"])
def test_empty_text_is_rejected(client, field):
    assert client.post("/v1/check", json={**BODY, field: ""}).status_code == 422


def test_oversize_input_is_413(client, monkeypatch):
    monkeypatch.setenv("MAX_INPUT_CHARS", "10")
    assert client.post("/v1/check", json=BODY).status_code == 413


def test_input_exactly_at_the_size_limit_is_accepted(client, monkeypatch):
    monkeypatch.setenv("MAX_INPUT_CHARS", str(max(len(BODY["source"]), len(BODY["summary"]))))
    assert client.post("/v1/check", json=BODY).status_code == 200


def test_not_ready_until_the_nli_model_is_loaded(client, monkeypatch):
    monkeypatch.setitem(ghds_api._state, "nli_predict", None)
    assert client.post("/v1/check", json=BODY).status_code == 503


def test_unparsable_llm_reply_is_502(client, monkeypatch):
    monkeypatch.setattr(ghds_api, "make_chat", lambda base, model, key: lambda prompt, max_tokens=500: "no json")
    reply = client.post("/v1/check", json=BODY)
    assert reply.status_code == 502
    assert "parse" in reply.json()["detail"]


def test_unreachable_llm_is_502(client, monkeypatch):
    def chat(prompt, max_tokens=500):
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(ghds_api, "make_chat", lambda base, model, key: chat)
    assert client.post("/v1/check", json=BODY).status_code == 502


def test_requests_from_older_clients_that_still_send_checks_are_accepted(client):
    assert client.post("/v1/check", json={**BODY, "checks": ["omission", "claims"]}).status_code == 200


def test_end_to_end_through_the_real_llm_client(monkeypatch):
    stub = make_chat()
    base, seen, stop = start_llm_stub(lambda prompt: stub(prompt))
    try:
        monkeypatch.setenv("LLM_BASE_URL", base)
        monkeypatch.setenv("NLI_MODEL", "nli-model")
        monkeypatch.setitem(ghds_api._state, "nli_predict", make_predict())
        body = TestClient(ghds_api.app).post("/v1/check", json=BODY).json()
    finally:
        stop()
    assert body == NO_ERRORS
    assert any(request[0] == "GET" and request[1].endswith("/models") for request in seen)  # model discovered
    assert all(request[3]["temperature"] == 0 for request in seen if request[0] == "POST")


def test_importing_the_api_does_not_load_torch():
    code = f"import sys; sys.path.insert(0, {str(SRC)!r}); import ghds_api; assert 'torch' not in sys.modules"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


@pytest.mark.parametrize("field", ["source", "summary"])
def test_whitespace_only_text_is_rejected_before_any_model_call(client, monkeypatch, field):
    def no_calls(base, model, key):
        raise AssertionError("the LLM must not be called")

    monkeypatch.setattr(ghds_api, "make_chat", no_calls)
    assert client.post("/v1/check", json={**BODY, field: "  \n\t "}).status_code == 422


def test_an_llm_timeout_is_502(client, monkeypatch):
    def chat(prompt, max_tokens=500):
        raise TimeoutError("timed out")

    monkeypatch.setattr(ghds_api, "make_chat", lambda base, model, key: chat)
    reply = client.post("/v1/check", json=BODY)
    assert reply.status_code == 502
    assert "LLM" in reply.json()["detail"]


def test_a_failed_nli_load_is_shown_in_ready_and_logged(client, monkeypatch, caplog):
    monkeypatch.setitem(ghds_api._state, "nli_predict", None)
    monkeypatch.setitem(ghds_api._state, "nli_error", None)
    monkeypatch.setenv("NLI_MODEL", "nli-model")

    def broken(path):
        raise OSError("no such model")

    monkeypatch.setattr(ghds_api, "make_nli_predict", broken)
    monkeypatch.setattr(ghds_api, "models_reachable", lambda base, key: True)
    with caplog.at_level("ERROR"):
        ghds_api._load_nli()
    reply = client.get("/ready")
    assert reply.status_code == 503
    assert "no such model" in reply.json()["detail"]
    assert "no such model" in caplog.text


@pytest.mark.parametrize("value", ["abc", "nan", "-1", "2"])
def test_an_invalid_support_threshold_is_a_clear_503_not_a_500(client, monkeypatch, value):
    monkeypatch.setenv("SUPPORT_THRESHOLD", value)
    reply = client.post("/v1/check", json=BODY)
    assert reply.status_code == 503
    assert "SUPPORT_THRESHOLD" in reply.json()["detail"]
    monkeypatch.setattr(ghds_api, "models_reachable", lambda base, key: True)
    assert client.get("/ready").status_code == 503


def test_the_llm_concurrency_comes_from_the_environment(client, monkeypatch):
    seen = {}

    def fake_check(source, summary, predict, chat, support_threshold, max_concurrency):
        seen["max_concurrency"] = max_concurrency
        return NO_ERRORS

    monkeypatch.setattr(ghds_api, "check_summary", fake_check)
    assert client.post("/v1/check", json=BODY).status_code == 200
    assert seen["max_concurrency"] == 6
    monkeypatch.setenv("LLM_CONCURRENCY", "2")
    client.post("/v1/check", json=BODY)
    assert seen["max_concurrency"] == 2


@pytest.mark.parametrize("value", ["0", "-3", "many", "1.5"])
def test_an_invalid_llm_concurrency_is_a_clear_503(client, monkeypatch, value):
    monkeypatch.setenv("LLM_CONCURRENCY", value)
    reply = client.post("/v1/check", json=BODY)
    assert reply.status_code == 503
    assert "LLM_CONCURRENCY" in reply.json()["detail"]


def test_the_service_logs_at_info_level_so_the_nli_thread_count_is_visible():
    import logging

    logger = logging.getLogger("ghds")
    assert logger.isEnabledFor(logging.INFO)
    assert logger.handlers or logging.getLogger().handlers
