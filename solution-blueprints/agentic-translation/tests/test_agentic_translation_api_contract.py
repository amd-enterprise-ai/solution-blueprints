# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import io
import json
import os
import sys
import types
from unittest.mock import Mock, patch

import pytest


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("LLM_API_BASE_URL", "http://llm/v1")
    monkeypatch.setenv("API_PORT", "5000")
    fake_translation = types.ModuleType("agentic_translation")
    fake_translation.select_translate_method = lambda **_: iter(())
    fake_chat_models = types.ModuleType("langchain.chat_models")
    fake_chat_models.init_chat_model = Mock()
    fake_langchain = types.ModuleType("langchain")
    fake_langchain.chat_models = fake_chat_models
    monkeypatch.setitem(sys.modules, "agentic_translation", fake_translation)
    monkeypatch.setitem(sys.modules, "langchain", fake_langchain)
    monkeypatch.setitem(sys.modules, "langchain.chat_models", fake_chat_models)
    import werkzeug.urls

    if not hasattr(werkzeug.urls, "url_quote"):
        monkeypatch.setattr(werkzeug.urls, "url_quote", lambda value, *_, **__: value, raising=False)
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app", "src"))
    import api

    api.ASR_ENABLED = True
    api.ASR_BASE_URL = "http://asr/v1"
    api.ASR_MODEL = "Qwen/Qwen3-ASR-1.7B"
    test_client = None
    try:
        test_client = api.app.test_client()
    except ImportError as exc:
        pytest.skip(f"Flask/Werkzeug installation is incompatible: {exc}")
    return test_client, api


def test_transcribe_returns_asr_text(client):
    test_client, api = client
    upstream = Mock(status_code=200)
    upstream.json.return_value = {"text": "Hello from voice input"}

    with patch.object(api.requests, "post", return_value=upstream) as post:
        response = test_client.post(
            "/transcribe",
            data={"audio": (io.BytesIO(b"audio"), "sample.wav")},
            content_type="multipart/form-data",
        )

    assert response.status_code == 200
    assert json.loads(response.data) == {"text": "Hello from voice input"}
    assert post.call_args.args[0] == "http://asr/v1/audio/transcriptions"
    assert post.call_args.kwargs["data"]["model"] == "Qwen/Qwen3-ASR-1.7B"


def test_transcribe_removes_qwen_markers_but_preserves_language_text(client):
    test_client, api = client
    upstream = Mock(status_code=200)
    upstream.json.return_value = {
        "text": (
            "The language English is used here. "
            "language English<asr_text>First segment. "
            "language None<asr_text>Second segment."
        )
    }

    with patch.object(api.requests, "post", return_value=upstream):
        response = test_client.post(
            "/transcribe",
            data={"audio": (io.BytesIO(b"audio"), "sample.wav")},
            content_type="multipart/form-data",
        )

    assert response.status_code == 200
    assert json.loads(response.data) == {"text": "The language English is used here. First segment. Second segment."}


def test_transcribe_rejects_missing_audio(client):
    test_client, _ = client

    response = test_client.post("/transcribe")

    assert response.status_code == 400
    assert "audio file is required" in response.json["error"]


def test_transcribe_rejects_unsupported_audio_type(client):
    test_client, _ = client

    response = test_client.post(
        "/transcribe",
        data={"audio": (io.BytesIO(b"not audio"), "sample.txt")},
        content_type="multipart/form-data",
    )

    assert response.status_code == 415
    assert "Unsupported audio format" in response.json["error"]


def test_transcribe_rejects_audio_over_configured_limit(client):
    test_client, api = client
    api.MAX_AUDIO_UPLOAD_BYTES = 4

    response = test_client.post(
        "/transcribe",
        data={"audio": (io.BytesIO(b"audio"), "sample.wav")},
        content_type="multipart/form-data",
    )

    assert response.status_code == 413
    assert "4 MiB or smaller" in response.json["error"]
