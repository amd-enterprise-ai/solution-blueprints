# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import hashlib
import hmac
import time
from unittest.mock import AsyncMock, patch

from app.config import settings
from app.main import app
from fastapi.testclient import TestClient

client = TestClient(app)


def _sign(payload: bytes, secret: str) -> str:
    ts = int(time.time())
    message = str(ts).encode("utf-8") + b"." + payload
    digest = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()
    return f"t={ts},v1={digest}"


def test_webhook_rejects_invalid_signature(monkeypatch):
    monkeypatch.setattr(settings, "langfuse_webhook_secret", "correct-secret")
    body = b'{"dataset_name": "ddx-benchmark"}'

    resp = client.post(
        "/webhook/langfuse-run",
        content=body,
        headers={"x-langfuse-signature": "t=123,v1=wrong", "content-type": "application/json"},
    )

    assert resp.status_code == 401


def test_webhook_accepts_valid_signature_and_returns_202(monkeypatch):
    monkeypatch.setattr(settings, "langfuse_webhook_secret", "correct-secret")
    body = b'{"dataset_name": "ddx-benchmark", "run_name": "run-1"}'
    signature = _sign(body, "correct-secret")

    with patch("app.main.run_evaluation_from_config", new=AsyncMock()):
        resp = client.post(
            "/webhook/langfuse-run",
            content=body,
            headers={"x-langfuse-signature": signature, "content-type": "application/json"},
        )

    assert resp.status_code == 202
    assert resp.json()["run_name"] == "run-1"


def test_webhook_requires_dataset_name(monkeypatch):
    monkeypatch.setattr(settings, "langfuse_webhook_secret", "correct-secret")
    body = b'{"run_name": "run-1"}'
    signature = _sign(body, "correct-secret")

    resp = client.post(
        "/webhook/langfuse-run",
        content=body,
        headers={"x-langfuse-signature": signature, "content-type": "application/json"},
    )

    assert resp.status_code == 422


def test_webhook_rejects_non_json_body_with_422_not_500(monkeypatch):
    monkeypatch.setattr(settings, "langfuse_webhook_secret", "correct-secret")
    body = b"not json"
    signature = _sign(body, "correct-secret")

    resp = client.post(
        "/webhook/langfuse-run",
        content=body,
        headers={"x-langfuse-signature": signature, "content-type": "application/json"},
    )

    assert resp.status_code == 422


def test_webhook_rejects_non_object_json_body_with_422_not_500(monkeypatch):
    monkeypatch.setattr(settings, "langfuse_webhook_secret", "correct-secret")
    body = b"[1, 2, 3]"
    signature = _sign(body, "correct-secret")

    resp = client.post(
        "/webhook/langfuse-run",
        content=body,
        headers={"x-langfuse-signature": signature, "content-type": "application/json"},
    )

    assert resp.status_code == 422


def test_webhook_rejects_missing_signature_header(monkeypatch):
    monkeypatch.setattr(settings, "langfuse_webhook_secret", "correct-secret")
    body = b'{"dataset_name": "ddx-benchmark"}'

    resp = client.post(
        "/webhook/langfuse-run",
        content=body,
        headers={"content-type": "application/json"},
    )

    assert resp.status_code == 401


def test_webhook_defaults_run_name_when_omitted(monkeypatch):
    monkeypatch.setattr(settings, "langfuse_webhook_secret", "correct-secret")
    body = b'{"dataset_name": "ddx-benchmark"}'
    signature = _sign(body, "correct-secret")

    with patch("app.main.run_evaluation_from_config", new=AsyncMock()):
        resp = client.post(
            "/webhook/langfuse-run",
            content=body,
            headers={"x-langfuse-signature": signature, "content-type": "application/json"},
        )

    assert resp.status_code == 202
    assert resp.json()["run_name"].startswith("run-ddx-benchmark-")


def test_webhook_generates_distinct_run_names_across_calls_when_omitted(monkeypatch):
    # Langfuse's "Run Experiment" UI button never sends a run_name, so every
    # UI-triggered call hits this same fallback -- if it were static, two
    # separate clicks would silently merge into one dataset run instead of
    # each producing its own.
    monkeypatch.setattr(settings, "langfuse_webhook_secret", "correct-secret")
    body = b'{"dataset_name": "ddx-benchmark"}'
    signature = _sign(body, "correct-secret")

    with patch("app.main.run_evaluation_from_config", new=AsyncMock()):
        resp1 = client.post(
            "/webhook/langfuse-run",
            content=body,
            headers={"x-langfuse-signature": signature, "content-type": "application/json"},
        )
        time.sleep(0.01)
        signature2 = _sign(body, "correct-secret")
        resp2 = client.post(
            "/webhook/langfuse-run",
            content=body,
            headers={"x-langfuse-signature": signature2, "content-type": "application/json"},
        )

    assert resp1.json()["run_name"] != resp2.json()["run_name"]
