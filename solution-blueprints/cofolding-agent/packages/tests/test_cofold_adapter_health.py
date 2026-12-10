# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""The gateway's cofold status reads the real /health answer of the Boltz2 adapter.

The adapter runs against a fake AIM (see test_boltz_adapter). Its /health answers
are served over HTTP to the reader the UI uses, so both sides are checked together.
"""

# flake8: noqa: F811 - fixtures imported from test_boltz_adapter are used as arguments

from __future__ import annotations

import asyncio
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

pytest.importorskip("fastapi")

from reinvent4_agent.web import cofold_status  # noqa: E402
from test_boltz_adapter import adapter, aim, client  # noqa: E402,F401


def serve(status: int, body: bytes):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def read_panel(monkeypatch, response):
    """What the UI gets when the service answers *response* on /health."""
    server = serve(response.status_code, response.content)
    url = f"http://127.0.0.1:{server.server_port}/health"
    monkeypatch.setattr(cofold_status, "boltz_health_url", lambda: url)
    try:
        return asyncio.run(cofold_status.cofold_status())
    finally:
        server.shutdown()
        server.server_close()


def test_an_idle_adapter_is_available_and_not_active(aim, client, monkeypatch):
    panel = read_panel(monkeypatch, client.get("/health"))
    assert panel["available"] is True
    assert panel["status"] == "ok"
    assert panel["workers"] == {"total": 1, "busy": 0, "loading": 0, "failed": 0}
    assert panel["active"] is False


def test_a_busy_adapter_shows_running_and_queued_molecules(aim, client, monkeypatch):
    assert client.get("/health").status_code == 200
    running = adapter._TrackedRequest(id="r1", molecules=4, started=0.0, started_at=0.0, stage="running", done=1)
    running.molecule_started = adapter.time.monotonic()
    adapter._requests["r1"] = running
    panel = read_panel(monkeypatch, client.get("/health"))
    assert panel["available"] is True
    assert panel["workers"]["busy"] == 1
    assert panel["gpus"] == {"total": 1, "busy": 1}
    assert panel["queueLength"] == 2
    (request,) = panel["requests"]
    assert (request["molecules"], request["done"], request["running"], request["queued"]) == (4, 1, 1, 2)
    assert request["state"] == "running"
    assert panel["active"] is True


def test_a_loading_adapter_shows_loading_not_unavailable(aim, client, monkeypatch):
    aim.health_status = 503
    response = client.get("/health")
    assert response.status_code == 503
    waiting = adapter._TrackedRequest(id="r2", molecules=2, started=0.0, started_at=0.0)
    adapter._requests["r2"] = waiting
    panel = read_panel(monkeypatch, client.get("/health"))
    assert panel["available"] is True
    assert panel["status"] == "loading"
    assert panel["workers"] == {"total": 1, "busy": 0, "loading": 1, "failed": 0}
    assert panel["queueLength"] == 2
    assert panel["active"] is True


def test_an_adapter_that_lost_its_model_is_unavailable(aim, client, monkeypatch):
    assert client.get("/health").status_code == 200
    aim.health_error = True
    response = client.get("/health")
    assert response.status_code == 503
    assert response.json()["status"] == "unavailable"
    assert read_panel(monkeypatch, response) == {"available": False}


@pytest.mark.parametrize("status, body", [(500, b'{"status": "loading"}'), (503, b"not json"), (503, b"[]")])
def test_other_failures_are_unavailable(monkeypatch, status, body):
    class Response:
        status_code = status
        content = body

    assert read_panel(monkeypatch, Response) == {"available": False}


def test_no_answer_is_unavailable(monkeypatch):
    monkeypatch.setattr(cofold_status, "boltz_health_url", lambda: "http://127.0.0.1:9/health")
    assert asyncio.run(cofold_status.cofold_status()) == {"available": False}
