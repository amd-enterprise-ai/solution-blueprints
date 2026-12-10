# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Tests for the chat socket of the web gateway.

The MCP server and the LLM are replaced by a fake agent, so these tests need
the web dependencies (FastAPI) but no GPU and no network.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from fastapi import WebSocketDisconnect  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from reinvent4_agent.web import server  # noqa: E402


class FakeBackend:
    def __init__(self) -> None:
        self.history: list[dict] = []
        self.reasoning_effort: str | None = None

    def export_history(self) -> list[dict]:
        return list(self.history)

    def import_history(self, messages: list[dict]) -> None:
        self.history = list(messages)


class FakeAgent:
    """Stands in for ``Agent``.

    A question starting with "quick" is answered at once; any other turn waits
    until the test ends it.
    """

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.cancelled = False
        self.total_input_tokens = 0
        self.total_output_tokens = 0
        self.backend = FakeBackend()

    async def chat(self, content: str) -> str:
        self.started.set()
        self.backend.history.append({"role": "user", "content": content})
        if not content.startswith("quick"):
            try:
                await asyncio.sleep(3600)
            except asyncio.CancelledError:
                self.cancelled = True
                raise
        answer = f"## Scored {content.split()[-1]}\n\nbody" if "heading" in content else f"answer to {content}"
        self.backend.history.append({"role": "assistant", "content": answer})
        return answer


@pytest.fixture
def agents(monkeypatch, tmp_path):
    monkeypatch.setenv("REINVENT4_WEB_SESSION_DIR", str(tmp_path / "sessions"))
    # Tests about the model say so themselves; the rest must not inherit a
    # control directory from the machine they run on.
    monkeypatch.delenv(server.chat_models.CONTROL_DIR_ENV, raising=False)
    made: list[FakeAgent] = []

    async def start(self) -> None:
        self.ready = True

    def new_agent(self, handler) -> FakeAgent:
        agent = FakeAgent()
        made.append(agent)
        return agent

    monkeypatch.setattr(server.AgentGateway, "start", start)
    monkeypatch.setattr(server.AgentGateway, "new_agent", new_agent)
    return made


def receive_until(ws, event_type):
    while True:
        event = ws.receive_json()
        if event["type"] == event_type:
            return event


# -- origin check ----------------------------------------------------------


@pytest.mark.parametrize(
    "origin, host",
    [
        (None, "localhost:8080"),
        ("http://localhost:8080", "localhost:8080"),
        ("http://127.0.0.1:5173", "127.0.0.1:5173"),
        ("http://[::1]:8080", "[::1]:8080"),
        ("http://node42:8080", "node42:8080"),
        ("https://cofolding.example.com", "cofolding.example.com"),
        ("http://cofolding.example.com", "cofolding.example.com:80"),
        ("https://cofolding.example.com:8443", "cofolding.example.com:8443"),
    ],
)
def test_the_ui_and_local_pages_may_open_the_chat(origin, host):
    assert server.origin_allowed(origin, host)


@pytest.mark.parametrize(
    "origin, host",
    [
        ("https://example.com", "localhost:8080"),
        ("null", "localhost:8080"),
        ("http://evil.localhost.example", "localhost:8080"),
        # Another page on the same machine, on another port.
        ("http://localhost:3000", "localhost:8080"),
        ("http://127.0.0.1:5173", "localhost:8000"),
        ("http://localhost", "localhost:8080"),
        ("https://cofolding.example.com", "cofolding.example.com:8443"),
        ("ftp://localhost:21", "localhost:21"),
        ("http://localhost:8080", None),
        ("http://localhost:8080", "localhost:notaport"),
    ],
)
def test_other_web_pages_may_not_open_the_chat(origin, host):
    assert not server.origin_allowed(origin, host)


def test_an_extra_origin_can_be_allowed(monkeypatch):
    monkeypatch.setenv("REINVENT4_WEB_ALLOWED_ORIGINS", "http://proxy.example:9000")
    assert server.origin_allowed("http://proxy.example:9000", "localhost:8080")


def test_a_foreign_origin_is_refused_by_the_socket(agents):
    headers = {"origin": "https://example.com"}
    with (
        TestClient(server.create_app()) as client,
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect("/api/chat", headers=headers) as ws,
    ):
        ws.receive_json()
    assert agents == []


# -- access token ----------------------------------------------------------


def test_without_a_token_configured_nothing_is_required(agents):
    with TestClient(server.create_app()) as client:
        assert client.get("/api/health").status_code == 200


def test_a_configured_token_is_required_on_http(agents, monkeypatch):
    monkeypatch.setenv("REINVENT4_WEB_TOKEN", "s3cret")
    with TestClient(server.create_app()) as client:
        assert client.get("/api/session").status_code == 401
        assert client.get("/api/session", headers={"X-DD-Token": "wrong"}).status_code == 401
        assert client.get("/api/session", headers={"X-DD-Token": "s3cret"}).status_code == 200


def test_a_configured_token_is_required_on_the_chat_socket(agents, monkeypatch):
    monkeypatch.setenv("REINVENT4_WEB_TOKEN", "s3cret")
    with TestClient(server.create_app()) as client:
        with pytest.raises(WebSocketDisconnect), client.websocket_connect("/api/chat") as ws:
            ws.receive_json()
        assert agents == []
        with client.websocket_connect("/api/chat", headers={"X-DD-Token": "s3cret"}) as ws:
            ws.send_text("[]")
            assert receive_until(ws, "notice")


# -- messages --------------------------------------------------------------


@pytest.mark.parametrize("frame", ["[]", "null", "5", "not json"])
def test_a_message_that_is_not_an_object_is_reported(agents, frame):
    with TestClient(server.create_app()) as client, client.websocket_connect("/api/chat") as ws:
        receive_until(ws, "ready")
        ws.send_text(frame)
        assert receive_until(ws, "notice")["message"] == "Malformed message."


# -- sessions --------------------------------------------------------------


def test_a_new_connection_starts_a_session(agents):
    with TestClient(server.create_app()) as client, client.websocket_connect("/api/chat") as ws:
        receive_until(ws, "ready")
        session = receive_until(ws, "session")
        assert session["id"].startswith("s-")
        assert session["lastSeq"] == 0
        # Listed only once something was asked, so idle tabs leave no trace.
        assert client.get("/api/sessions").json() == []
        ws.send_json({"type": "user_message", "content": "quick hello"})
        receive_until(ws, "user_message")
        listed = client.get("/api/sessions").json()
        assert [s["id"] for s in listed] == [session["id"]]
        assert listed[0]["title"] == "quick hello"
        assert listed[0]["turns"] == 1


def test_a_disconnect_leaves_the_turn_running_and_a_reconnect_replays_it(agents):
    with TestClient(server.create_app()) as client:
        with client.websocket_connect("/api/chat") as ws:
            session_id = receive_until(ws, "session")["id"]
            ws.send_json({"type": "user_message", "content": "Design a ligand"})
            assert receive_until(ws, "status")["state"] == "busy"
        time.sleep(0.2)
        assert not agents[0].cancelled

        with client.websocket_connect(f"/api/chat?session={session_id}") as ws:
            session = receive_until(ws, "session")
            assert session["busy"] is True
            replayed = receive_until(ws, "user_message")
            assert replayed["content"] == "Design a ligand"
            assert replayed["seq"] == 1
        assert len(agents) == 1


def test_a_reconnect_only_gets_the_events_it_missed(agents):
    with TestClient(server.create_app()) as client:
        with client.websocket_connect("/api/chat") as ws:
            session_id = receive_until(ws, "session")["id"]
            ws.send_json({"type": "user_message", "content": "quick one"})
            answer = receive_until(ws, "assistant_message")
            idle = receive_until(ws, "status")
            assert idle["state"] == "idle"

        with client.websocket_connect(f"/api/chat?session={session_id}&after={answer['seq']}") as ws:
            receive_until(ws, "session")
            assert ws.receive_json() == idle


def test_cancel_stops_the_running_turn(agents):
    with TestClient(server.create_app()) as client, client.websocket_connect("/api/chat") as ws:
        receive_until(ws, "session")
        ws.send_json({"type": "user_message", "content": "Design a ligand"})
        receive_until(ws, "status")
        ws.send_json({"type": "cancel"})
        assert receive_until(ws, "cancelled")
        assert receive_until(ws, "status")["state"] == "idle"
        assert agents[0].cancelled


def test_a_message_sets_the_reasoning_effort_of_its_turn(agents):
    with TestClient(server.create_app()) as client, client.websocket_connect("/api/chat") as ws:
        receive_until(ws, "session")
        ws.send_json({"type": "user_message", "content": "quick one", "effort": "high"})
        assert receive_until(ws, "user_message")["effort"] == "high"
        receive_until(ws, "assistant_message")
        assert receive_until(ws, "status")["state"] == "idle"
        assert agents[0].backend.reasoning_effort == "high"
        ws.send_json({"type": "user_message", "content": "quick two"})
        assert "effort" not in receive_until(ws, "user_message")
        receive_until(ws, "assistant_message")
        assert agents[0].backend.reasoning_effort == "high"


@pytest.mark.parametrize("effort", ["max", "", 3, ["high"]])
def test_an_unknown_effort_is_refused(agents, effort):
    with TestClient(server.create_app()) as client, client.websocket_connect("/api/chat") as ws:
        session_id = receive_until(ws, "session")["id"]
        ws.send_json({"type": "user_message", "content": "quick one", "effort": effort})
        assert "Unknown effort" in receive_until(ws, "notice")["message"]
        assert client.get(f"/api/sessions/{session_id}/events").json()["events"] == []
        assert agents[0].backend.reasoning_effort is None


def test_a_second_question_during_a_turn_is_refused_to_that_browser_only(agents):
    with TestClient(server.create_app()) as client, client.websocket_connect("/api/chat") as ws:
        session_id = receive_until(ws, "session")["id"]
        ws.send_json({"type": "user_message", "content": "Design a ligand"})
        receive_until(ws, "status")
        ws.send_json({"type": "user_message", "content": "and another"})
        assert "still working" in receive_until(ws, "notice")["message"]
        events = client.get(f"/api/sessions/{session_id}/events").json()["events"]
        assert [e["type"] for e in events] == ["user_message", "status"]
        ws.send_json({"type": "cancel"})
        receive_until(ws, "cancelled")


def test_a_session_survives_a_gateway_restart(agents):
    with TestClient(server.create_app()) as client, client.websocket_connect("/api/chat") as ws:
        session_id = receive_until(ws, "session")["id"]
        ws.send_json({"type": "user_message", "content": "quick hello"})
        receive_until(ws, "assistant_message")
        receive_until(ws, "status")

    with TestClient(server.create_app()) as client:
        listed = client.get("/api/sessions").json()
        assert listed[0]["id"] == session_id
        assert listed[0]["title"] == "quick hello"
        assert listed[0]["turns"] == 1
        with client.websocket_connect(f"/api/chat?session={session_id}") as ws:
            receive_until(ws, "session")
            assert receive_until(ws, "assistant_message")["content"] == "answer to quick hello"
        restored = agents[-1].backend.history
        assert [m["role"] for m in restored] == ["user", "assistant"]


def test_an_unknown_session_starts_a_new_one_and_says_so(agents):
    with TestClient(server.create_app()) as client:
        with client.websocket_connect("/api/chat?session=s-20260101-000000-abcdef") as ws:
            session = receive_until(ws, "session")
            assert session["id"] != "s-20260101-000000-abcdef"
            assert "no longer exists" in receive_until(ws, "notice")["message"]


def test_the_first_answer_heading_names_the_session(agents):
    """A raw SMILES tells the user nothing; the answer's own heading does."""
    with TestClient(server.create_app()) as client:
        with client.websocket_connect("/api/chat") as ws:
            session_id = receive_until(ws, "session")["id"]
            ws.send_json({"type": "user_message", "content": "quick heading c1ccccc1"})
            receive_until(ws, "assistant_message")
        assert client.get("/api/sessions").json()[0]["title"] == "Scored c1ccccc1"

        client.patch(f"/api/sessions/{session_id}", json={"title": "My run"})
        with client.websocket_connect(f"/api/chat?session={session_id}") as ws:
            receive_until(ws, "session")
            ws.send_json({"type": "user_message", "content": "quick heading CCO"})
            receive_until(ws, "assistant_message")
        assert client.get("/api/sessions").json()[0]["title"] == "My run"


def test_sessions_can_be_renamed_and_deleted(agents):
    with TestClient(server.create_app()) as client:
        with client.websocket_connect("/api/chat") as ws:
            session_id = receive_until(ws, "session")["id"]
        assert client.patch(f"/api/sessions/{session_id}", json={"title": "BRD4 run"}).json()["title"] == "BRD4 run"
        assert client.patch(f"/api/sessions/{session_id}", json={"title": " "}).status_code == 422
        deleted = client.delete(f"/api/sessions/{session_id}")
        assert deleted.status_code == 200
        assert client.get("/api/sessions").json() == []
        deleted_again = client.delete(f"/api/sessions/{session_id}")
        assert deleted_again.status_code == 404


def test_a_session_with_a_running_turn_cannot_be_deleted(agents):
    with TestClient(server.create_app()) as client, client.websocket_connect("/api/chat") as ws:
        session_id = receive_until(ws, "session")["id"]
        ws.send_json({"type": "user_message", "content": "Design a ligand"})
        receive_until(ws, "status")
        rejected = client.delete(f"/api/sessions/{session_id}")
        assert rejected.status_code == 409
        ws.send_json({"type": "cancel"})
        receive_until(ws, "cancelled")


@pytest.mark.parametrize("bad", ["../etc", "s-1", "abc"])
def test_malformed_session_ids_are_not_found(agents, bad):
    with TestClient(server.create_app()) as client:
        assert client.get(f"/api/sessions/{bad}/events").status_code == 404


# -- which model serves ----------------------------------------------------


CATALOGUE = [
    {
        "key": "qwen",
        "id": "Qwen/Qwen3.8-27B",
        "label": "Qwen3.8 27B",
        "efforts": ["low", "medium", "high"],
        "defaultEffort": "low",
    },
    {
        "key": "gemma",
        "id": "google/gemma-4-31B-it",
        "label": "Gemma 4 31B",
        "efforts": [],
        "defaultEffort": None,
    },
]


@pytest.fixture
def laptop(agents, monkeypatch):
    """No supervisor, and the model the agent was configured with."""
    monkeypatch.delenv(server.chat_models.CONTROL_DIR_ENV, raising=False)
    monkeypatch.setenv("REINVENT4_AGENT_MODEL", "Qwen/Qwen3.8-27B")
    return agents


@pytest.fixture
def control(agents, monkeypatch, tmp_path):
    """A control directory with Qwen up and ready, as on a single-node deployment."""
    directory = tmp_path / "model-control"
    directory.mkdir()
    monkeypatch.setenv(server.chat_models.CONTROL_DIR_ENV, str(directory))
    monkeypatch.setenv("REINVENT4_AGENT_MODEL", "Qwen/Qwen3.8-27B")
    (directory / server.chat_models.STATE_FILE).write_text(
        json.dumps({"model": "qwen", "state": "ready", "job": "23208674", "at": 1793102522})
    )
    return directory


def wanted(directory):
    return (directory / server.chat_models.WANT_FILE).read_text().strip()


def test_both_models_are_listed_with_the_one_that_serves(control):
    with TestClient(server.create_app()) as client:
        assert client.get("/api/models").json() == {
            "current": "qwen",
            "state": "ready",
            "switchable": True,
            "models": CATALOGUE,
        }


def test_without_a_supervisor_only_the_catalogued_configured_model_is_reported(laptop):
    with TestClient(server.create_app()) as client:
        assert client.get("/api/models").json() == {
            "current": "qwen",
            "state": "ready",
            "switchable": False,
            "models": CATALOGUE[:1],
        }


def test_without_a_supervisor_an_uncatalogued_model_is_reported_with_a_derived_label(laptop, monkeypatch):
    monkeypatch.setenv("REINVENT4_AGENT_MODEL", "meta-llama/Llama-3.3-70B-Instruct")
    with TestClient(server.create_app()) as client:
        assert client.get("/api/models").json() == {
            "current": "llama-3.3-70b-instruct",
            "state": "ready",
            "switchable": False,
            "models": [
                {
                    "key": "llama-3.3-70b-instruct",
                    "id": "meta-llama/Llama-3.3-70B-Instruct",
                    "label": "Llama-3.3-70B-Instruct",
                    "efforts": [],
                    "defaultEffort": None,
                }
            ],
        }


def test_the_session_reports_the_product_title(agents, monkeypatch):
    monkeypatch.delenv("APP_TITLE", raising=False)
    with TestClient(server.create_app()) as client:
        assert client.get("/api/session").json()["title"] == "Cofolding Agent"
    monkeypatch.setenv("APP_TITLE", "My Agent")
    with TestClient(server.create_app()) as client:
        assert client.get("/api/session").json()["title"] == "My Agent"
    monkeypatch.setenv("APP_TITLE", "")
    with TestClient(server.create_app()) as client:
        assert client.get("/api/session").json()["title"] == "Cofolding Agent"


def test_with_a_supervisor_the_catalogue_ignores_the_configured_model(control, monkeypatch):
    monkeypatch.setenv("REINVENT4_AGENT_MODEL", "meta-llama/Llama-3.3-70B-Instruct")
    with TestClient(server.create_app()) as client:
        body = client.get("/api/models").json()
    assert body["switchable"] is True
    assert body["models"] == CATALOGUE


def test_the_session_reports_the_model_that_serves(control):
    with TestClient(server.create_app()) as client:
        assert client.get("/api/session").json()["model"] == "Qwen/Qwen3.8-27B"
        (control / server.chat_models.STATE_FILE).write_text(json.dumps({"model": "gemma", "state": "ready"}))
        assert client.get("/api/session").json()["model"] == "google/gemma-4-31B-it"
        with client.websocket_connect("/api/chat") as ws:
            assert receive_until(ws, "ready")["model"] == "google/gemma-4-31B-it"


def test_choosing_the_other_model_asks_the_supervisor_for_it(control):
    with TestClient(server.create_app()) as client:
        response = client.post("/api/models", json={"key": "gemma"})
        assert response.status_code == 202
        assert response.json() == {
            "current": "gemma",
            "state": "loading",
            "switchable": True,
            "models": CATALOGUE,
        }
        assert wanted(control) == "gemma"


def test_choosing_the_model_that_already_serves_does_nothing(control):
    with TestClient(server.create_app()) as client:
        response = client.post("/api/models", json={"key": "qwen"})
        assert response.status_code == 200
        assert response.json()["state"] == "ready"
        assert not (control / server.chat_models.WANT_FILE).exists()


def test_the_model_can_be_asked_for_again_while_it_is_loading(control):
    """A swap that failed or is still coming up is not a no-op."""
    (control / server.chat_models.STATE_FILE).write_text(json.dumps({"model": "gemma", "state": "failed"}))
    with TestClient(server.create_app()) as client:
        assert client.post("/api/models", json={"key": "gemma"}).status_code == 202
        assert wanted(control) == "gemma"


@pytest.mark.parametrize("key", ["llama", "", None, 3, "Gemma"])
def test_an_unknown_model_is_refused(control, key):
    with TestClient(server.create_app()) as client:
        assert client.post("/api/models", json={"key": key}).status_code == 400
        assert not (control / server.chat_models.WANT_FILE).exists()


def test_without_a_supervisor_nothing_can_be_switched(laptop):
    with TestClient(server.create_app()) as client:
        assert client.post("/api/models", json={"key": "gemma"}).status_code == 503


def test_a_running_turn_is_not_interrupted_by_a_swap(control):
    with TestClient(server.create_app()) as client, client.websocket_connect("/api/chat") as ws:
        receive_until(ws, "session")
        ws.send_json({"type": "user_message", "content": "Design a ligand"})
        receive_until(ws, "status")
        response = client.post("/api/models", json={"key": "gemma"})
        assert response.status_code == 409
        assert not (control / server.chat_models.WANT_FILE).exists()
        ws.send_json({"type": "cancel"})
        receive_until(ws, "cancelled")
        receive_until(ws, "status")
        assert client.post("/api/models", json={"key": "gemma"}).status_code == 202


def test_an_effort_is_dropped_while_a_model_without_efforts_serves(agents, control):
    (control / server.chat_models.STATE_FILE).write_text(json.dumps({"model": "gemma", "state": "ready"}))
    with TestClient(server.create_app()) as client, client.websocket_connect("/api/chat") as ws:
        receive_until(ws, "session")
        ws.send_json({"type": "user_message", "content": "quick one", "effort": "high"})
        assert "effort" not in receive_until(ws, "user_message")
        receive_until(ws, "assistant_message")
        assert agents[0].backend.reasoning_effort is None


def test_the_request_follows_the_model_that_serves(control, monkeypatch):
    """What an agent sends is decided per request, not when it was built."""
    gateway = server.AgentGateway(server.WebConfig())
    assert gateway.model == "Qwen/Qwen3.8-27B"
    choice = gateway.model_choice()
    assert (choice.model, choice.extra_body, choice.supports_reasoning_effort) == ("Qwen/Qwen3.8-27B", {}, True)
    assert gateway.model_takes_effort()

    (control / server.chat_models.STATE_FILE).write_text(json.dumps({"model": "gemma", "state": "ready"}))
    choice = gateway.model_choice()
    assert choice.model == "google/gemma-4-31B-it"
    assert choice.extra_body == {"chat_template_kwargs": {"enable_thinking": True}}
    assert not choice.supports_reasoning_effort
    assert not gateway.model_takes_effort()
    assert gateway.model == "google/gemma-4-31B-it"


def test_a_model_outside_the_catalogue_is_served_as_configured(laptop, monkeypatch):
    monkeypatch.setenv("REINVENT4_AGENT_MODEL", "claude-sonnet-4")
    gateway = server.AgentGateway(server.WebConfig())
    assert gateway.model == "claude-sonnet-4"
    assert gateway.model_choice().model == "claude-sonnet-4"
    assert gateway.model_takes_effort()


# -- direct tool calls -----------------------------------------------------


@pytest.fixture
def tools(agents, monkeypatch):
    calls: list[tuple[str, dict]] = []

    async def call_tool(self, name, arguments):
        calls.append((name, arguments))
        if name == "get_ttp" and arguments.get("ttp_id") == "missing":
            raise ValueError("No TTP named missing")
        return '{"jobs": [{"job_id": "abc123", "state": "running"}]}'

    monkeypatch.setattr(server.AgentGateway, "call_tool", call_tool)
    monkeypatch.setattr(
        server.AgentGateway, "tool_names", property(lambda self: sorted(server.DIRECT_TOOLS | {"create_ttp"}))
    )
    return calls


def test_a_panel_can_call_a_read_tool(tools):
    with TestClient(server.create_app()) as client:
        body = client.post("/api/tools/list_jobs", json={"arguments": {}}).json()
        assert body["result"]["jobs"][0]["job_id"] == "abc123"
        assert tools == [("list_jobs", {})]


def test_tools_that_create_or_delete_are_left_to_the_agent(tools):
    with TestClient(server.create_app()) as client:
        assert client.post("/api/tools/delete_ttp", json={"arguments": {}}).status_code == 403
        assert client.post("/api/tools/score_molecules", json={"arguments": {}}).status_code == 403
        assert tools == []


def test_a_failing_tool_reports_its_error(tools):
    with TestClient(server.create_app()) as client:
        response = client.post("/api/tools/get_ttp", json={"arguments": {"ttp_id": "missing"}})
        assert response.status_code == 502
        assert "No TTP named missing" in response.json()["detail"]


def test_a_panel_stop_reaches_the_server_with_force(agents, monkeypatch):
    calls: list[tuple[str, dict]] = []

    class FakeMCP:
        async def call_tool(self, name, arguments):
            calls.append((name, arguments))
            return "{}"

    async def start(self) -> None:
        self.ready = True
        self._mcp = FakeMCP()
        self._tools = [{"name": "stop_optimization"}]

    monkeypatch.setattr(server.AgentGateway, "start", start)
    with TestClient(server.create_app()) as client:
        arguments = {"job_id": "abc123", "force": True}
        assert client.post("/api/tools/stop_optimization", json={"arguments": arguments}).status_code == 200
        assert calls == [("stop_optimization", arguments)]


def test_tool_arguments_must_be_an_object(tools):
    with TestClient(server.create_app()) as client:
        assert client.post("/api/tools/list_jobs", json={"arguments": []}).status_code == 422


# -- job files -------------------------------------------------------------


def test_job_files_are_served_by_name_only(agents, monkeypatch, tmp_path):
    job = tmp_path / "jobs" / "job_abc123"
    job.mkdir(parents=True)
    (job / "results_1.csv").write_text("SMILES,total_score\nCCO,0.5\n")
    (job / "secret.txt").write_text("no")
    monkeypatch.setenv("REINVENT4_JOBS_DIR", str(tmp_path / "jobs"))
    with TestClient(server.create_app()) as client:
        assert client.get("/api/jobs/abc123/files/results_1.csv").text.startswith("SMILES")
        assert client.get("/api/jobs/abc123/files/secret.txt").status_code == 404
        assert client.get("/api/jobs/abc123/files/..%2Fsecret.txt").status_code == 404
        assert client.get("/api/jobs/ABC/files/results_1.csv").status_code == 404


def test_a_job_file_symlink_cannot_leave_the_jobs_directory(agents, monkeypatch, tmp_path):
    jobs = tmp_path / "jobs"
    (jobs / "job_abc123").mkdir(parents=True)
    (tmp_path / "secret.csv").write_text("SMILES\nCCO\n")
    (jobs / "job_abc123" / "results_1.csv").symlink_to(tmp_path / "secret.csv")
    monkeypatch.setenv("REINVENT4_JOBS_DIR", str(jobs))
    with TestClient(server.create_app()) as client:
        assert client.get("/api/jobs/abc123/files/results_1.csv").status_code == 404


# -- uploads ---------------------------------------------------------------

PDB = b"ATOM      1  N   ALA A   1      11.104   6.134  -6.504  1.00  0.00           N\nEND\n"


@pytest.fixture
def shared(agents, monkeypatch, tmp_path):
    root = tmp_path / "shared"
    root.mkdir()
    monkeypatch.setattr(server.shared_files, "SHARED_ROOT", root)
    return root


def test_an_uploaded_structure_is_stored_and_served(shared):
    with TestClient(server.create_app()) as client:
        response = client.post("/api/uploads?session=new&name=my%20pocket.pdb", content=PDB)
        assert response.status_code == 200
        body = response.json()
        assert body["name"] == "my_pocket.pdb"
        assert body["size"] == len(PDB)
        assert body["path"] == (shared / "uploads" / "new" / "my_pocket.pdb").as_posix()
        assert body["url"] == "/api/artifacts/uploads/new/my_pocket.pdb"
        assert client.get(body["url"]).content == PDB


def test_an_upload_goes_to_its_session_folder(shared):
    session_id = "s-20260101-000000-abcdef"
    with TestClient(server.create_app()) as client:
        body = client.post(f"/api/uploads?session={session_id}&name=ligands.sdf", content=b"x\n$$$$\n").json()
    assert (shared / "uploads" / session_id / "ligands.sdf").read_bytes() == b"x\n$$$$\n"
    assert body["url"] == f"/api/artifacts/uploads/{session_id}/ligands.sdf"


@pytest.mark.parametrize("name", ["../../etc/passwd.pdb", "..\\up.cif", "/abs/x.csv"])
def test_an_upload_name_cannot_leave_the_folder(shared, name):
    with TestClient(server.create_app()) as client:
        body = client.post("/api/uploads", params={"session": "new", "name": name}, content=PDB).json()
    stored = Path(body["path"])
    assert stored.parent == shared / "uploads" / "new"
    assert stored.is_file()


@pytest.mark.parametrize(
    "params",
    [
        {"session": "new", "name": "notes.txt"},
        {"session": "new", "name": "script.pdb.exe"},
        {"session": "new", "name": ".pdb"},
        {"session": "new"},
        {"session": "../x", "name": "a.pdb"},
        {"name": "a.pdb"},
    ],
)
def test_an_upload_needs_an_allowed_name_and_a_session(shared, params):
    with TestClient(server.create_app()) as client:
        assert client.post("/api/uploads", params=params, content=PDB).status_code == 422
    assert not (shared / "uploads").exists()


def test_an_empty_or_oversized_upload_is_refused(shared, monkeypatch):
    monkeypatch.setattr(server, "MAX_UPLOAD_BYTES", 10)
    with TestClient(server.create_app()) as client:
        assert client.post("/api/uploads?session=new&name=a.pdb", content=b"").status_code == 422
        assert client.post("/api/uploads?session=new&name=a.pdb", content=PDB).status_code == 413


class FakeResponse:
    def __init__(self, data: bytes) -> None:
        self.data = data

    def read(self, limit: int = -1) -> bytes:
        return self.data if limit < 0 else self.data[:limit]

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        return None


@pytest.fixture
def rcsb(monkeypatch):
    requested: list[str] = []

    def urlopen(url, timeout=None):
        requested.append(url)
        if "0XXX" in url:
            raise server.urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        if "9BAD" in url:
            raise server.urllib.error.URLError("no route to host")
        return FakeResponse(b"data_5UF0\n#\n")

    monkeypatch.setattr(server.urllib.request, "urlopen", urlopen)
    return requested


def test_a_pdb_entry_is_fetched_from_rcsb(shared, rcsb):
    with TestClient(server.create_app()) as client:
        response = client.post("/api/uploads/rcsb", json={"id": "5uf0", "session": "new"})
        assert response.status_code == 200
        body = response.json()
        assert rcsb == ["https://files.rcsb.org/download/5UF0.cif"]
        assert body["name"] == "5UF0.cif"
        assert body["url"] == "/api/artifacts/uploads/new/5UF0.cif"
        assert client.get(body["url"]).content == b"data_5UF0\n#\n"


@pytest.mark.parametrize(
    "body",
    [
        {"id": "BRD4", "session": "new"},
        {"id": "5uf", "session": "new"},
        {"id": 5, "session": "new"},
        {"id": "5UF0", "session": "x"},
        {"id": "5UF0", "session": 1},
    ],
)
def test_a_pdb_id_and_session_are_validated(shared, rcsb, body):
    with TestClient(server.create_app()) as client:
        assert client.post("/api/uploads/rcsb", json=body).status_code == 422
    assert rcsb == []


# -- a conversation's data and deleting it ---------------------------------

DATA_SID = "s-20260101-000000-aaaaaa"


def _result(seq, name, arguments, result):
    return [
        {
            "type": "tool_call",
            "id": f"c{seq}",
            "name": name,
            "arguments": arguments,
            "seq": seq,
            "ts": "2026-01-01T10:00:00+00:00",
        },
        {
            "type": "tool_result",
            "id": f"c{seq}",
            "name": name,
            "result": json.dumps(result),
            "isError": False,
            "panels": [],
            "seq": seq + 1,
            "ts": "2026-01-01T10:00:00+00:00",
        },
    ]


@pytest.fixture
def stored(shared, monkeypatch, tmp_path):
    """A saved conversation with an upload, a finished job and a running one, all under tmp_path."""
    jobs = tmp_path / "jobs"
    monkeypatch.setenv("REINVENT4_JOBS_DIR", str(jobs))
    upload = shared / "uploads" / DATA_SID / "pocket.pdb"
    upload.parent.mkdir(parents=True)
    upload.write_bytes(PDB)
    for job_id, state in (("abc12345", "completed"), ("def67890", "running")):
        (jobs / f"job_{job_id}").mkdir(parents=True)
        (jobs / f"job_{job_id}" / "job_metadata.json").write_text(json.dumps({"job_id": job_id, "state": state}))
        (jobs / f"job_{job_id}" / "results_1.csv").write_text("SMILES,total_score\nCCO,0.5\n")
    events = [
        {
            "type": "user_message",
            "content": f"Structure: /shared/uploads/{DATA_SID}/pocket.pdb",
            "seq": 1,
            "ts": "2026-01-01T09:00:00+00:00",
        },
        *_result(2, "run_optimization", {"ttp_id": "brd4"}, {"job_id": "abc12345", "state": "running"}),
        *_result(4, "run_optimization", {"ttp_id": "brd4"}, {"job_id": "def67890", "state": "running"}),
    ]
    directory = tmp_path / "sessions" / DATA_SID
    directory.mkdir(parents=True)
    stamp = "2026-01-01T09:00:00+00:00"
    (directory / "meta.json").write_text(
        json.dumps({"id": DATA_SID, "title": "BRD4", "created": stamp, "updated": stamp, "turns": 1})
    )
    (directory / "events.jsonl").write_text("".join(json.dumps(event) + "\n" for event in events))
    return {"shared": shared, "jobs": jobs, "upload": upload}


def test_the_data_of_a_conversation_is_listed(stored):
    with TestClient(server.create_app()) as client:
        body = client.get(f"/api/sessions/{DATA_SID}/data").json()
    items = {item["id"]: item for group in body["groups"] for item in group["items"]}
    assert items[f"upload:uploads/{DATA_SID}/pocket.pdb"]["deletable"]
    assert items["job:abc12345"]["deletable"]
    assert items["job:def67890"]["reason"] == "Still running: stop the run first"
    assert items["ttp:brd4"]["deletable"] is False
    assert body["busy"] is False
    assert body["totals"]["conversationBytes"] > 0


def test_purging_removes_the_selection_but_never_a_running_job(stored):
    picked = [f"upload:uploads/{DATA_SID}/pocket.pdb", "job:abc12345", "job:def67890"]
    with TestClient(server.create_app()) as client:
        response = client.post(f"/api/sessions/{DATA_SID}/purge", json={"items": picked})
        assert response.status_code == 200
        body = response.json()
        assert client.get(f"/api/sessions/{DATA_SID}/events").status_code == 404
    assert sorted(entry["id"] for entry in body["removed"]) == sorted(picked[:2])
    assert {entry["id"]: entry["reason"] for entry in body["kept"]}[
        "job:def67890"
    ] == "Still running: stop the run first"
    assert body["freedBytes"] > len(PDB)
    assert not stored["upload"].exists()
    assert not (stored["jobs"] / "job_abc12345").exists()
    assert (stored["jobs"] / "job_def67890" / "results_1.csv").exists()


def test_purging_with_nothing_picked_deletes_only_the_conversation(stored):
    with TestClient(server.create_app()) as client:
        body = client.post(f"/api/sessions/{DATA_SID}/purge", json={"items": []}).json()
    assert body["removed"] == [] and body["freedBytes"] == 0
    assert stored["upload"].exists()
    assert (stored["jobs"] / "job_abc12345").exists()


def test_purging_a_conversation_with_a_running_turn_is_refused_and_removes_nothing(agents, shared):
    with TestClient(server.create_app()) as client, client.websocket_connect("/api/chat") as ws:
        session_id = receive_until(ws, "session")["id"]
        upload = shared / "uploads" / session_id / "pocket.pdb"
        upload.parent.mkdir(parents=True)
        upload.write_bytes(PDB)
        ws.send_json({"type": "user_message", "content": "Design a ligand"})
        receive_until(ws, "status")
        response = client.post(
            f"/api/sessions/{session_id}/purge", json={"items": [f"upload:uploads/{session_id}/pocket.pdb"]}
        )
        assert response.status_code == 409
        assert upload.exists()
        assert client.get(f"/api/sessions/{session_id}/events").status_code == 200
        ws.send_json({"type": "cancel"})
        receive_until(ws, "cancelled")


@pytest.mark.parametrize("body", [{"items": "job:abc12345"}, {"items": [1]}, ["job:abc12345"]])
def test_a_purge_needs_a_list_of_item_ids(stored, body):
    with TestClient(server.create_app()) as client:
        assert client.post(f"/api/sessions/{DATA_SID}/purge", json=body).status_code == 422
    assert stored["upload"].exists()


def test_the_data_of_an_unknown_conversation_is_not_found(agents):
    with TestClient(server.create_app()) as client:
        assert client.get("/api/sessions/s-20990101-000000-abcdef/data").status_code == 404
        assert client.get("/api/sessions/..%2Fetc/data").status_code == 404
        assert client.post("/api/sessions/s-20990101-000000-abcdef/purge", json={"items": []}).status_code == 404


def test_rcsb_failures_are_reported(shared, rcsb):
    with TestClient(server.create_app()) as client:
        assert client.post("/api/uploads/rcsb", json={"id": "0XXX", "session": "new"}).status_code == 404
        response = client.post("/api/uploads/rcsb", json={"id": "9BAD", "session": "new"})
        assert response.status_code == 502
        assert "9BAD" in response.json()["detail"]


# -- state-changing routes ---------------------------------------------------

CROSS_SITE = {"origin": "https://example.com"}
SAME_SITE = {"origin": "http://testserver:80"}

# One request per group of state-changing routes, as (method, path, json body).
STATE_CHANGING_REQUESTS = [
    ("POST", "/api/tools/create_ttp", {"arguments": {}}),
    ("POST", "/api/models", {"key": "x"}),
    ("PATCH", "/api/sessions/s-20260101-000000-aaaaaa", {"title": "t"}),
    ("DELETE", "/api/sessions/s-20260101-000000-aaaaaa", None),
    ("POST", "/api/sessions/s-20260101-000000-aaaaaa/purge", {"items": []}),
    ("POST", "/api/uploads/rcsb", {"id": "xx", "session": "s-20260101-000000-aaaaaa"}),
    ("POST", "/api/archive", {"paths": []}),
]


def send(client, method, path, body, headers):
    if body is None:
        return client.request(method, path, headers=headers)
    return client.request(method, path, json=body, headers=headers)


@pytest.mark.parametrize("method, path, body", STATE_CHANGING_REQUESTS)
def test_a_cross_site_page_cannot_change_state(agents, method, path, body):
    with TestClient(server.create_app()) as client:
        response = send(client, method, path, body, CROSS_SITE)
        assert response.status_code == 403


@pytest.mark.parametrize("method, path, body", STATE_CHANGING_REQUESTS)
@pytest.mark.parametrize("headers", [SAME_SITE, {}, {"origin": "http://testserver"}])
def test_the_ui_and_clients_without_origin_pass_the_guard(agents, method, path, body, headers):
    with TestClient(server.create_app()) as client:
        response = send(client, method, path, body, headers)
        assert response.status_code not in (403, 415)


def test_a_null_origin_is_refused(agents):
    with TestClient(server.create_app()) as client:
        assert client.post("/api/archive", json={"paths": []}, headers={"origin": "null"}).status_code == 403


@pytest.mark.parametrize("content_type", ["text/plain", "application/x-www-form-urlencoded", "multipart/form-data"])
def test_a_json_route_refuses_another_content_type(agents, content_type):
    with TestClient(server.create_app()) as client:
        response = client.post("/api/archive", content=b'{"paths": []}', headers={"content-type": content_type})
        assert response.status_code == 415


def test_a_json_route_refuses_a_missing_content_type(agents):
    with TestClient(server.create_app()) as client:
        assert client.post("/api/archive", content=b'{"paths": []}').status_code == 415


@pytest.mark.parametrize("content_type", ["application/json; charset=utf-8", "Application/JSON"])
def test_json_with_a_charset_or_another_case_is_accepted(agents, content_type):
    with TestClient(server.create_app()) as client:
        response = client.post("/api/archive", content=b'{"paths": []}', headers={"content-type": content_type})
        assert response.status_code not in (403, 415)


def test_an_upload_keeps_its_raw_body_but_needs_a_known_origin(agents):
    url = "/api/uploads?session=s-20260101-000000-aaaaaa&name=x.txt"
    raw = {"content-type": "application/octet-stream"}
    with TestClient(server.create_app()) as client:
        assert client.post(url, content=b"data", headers={**raw, **CROSS_SITE}).status_code == 403
        # The suffix is refused (422), so the request got past the guard.
        assert client.post(url, content=b"data", headers={**raw, **SAME_SITE}).status_code == 422


def test_an_extra_origin_may_change_state(agents, monkeypatch):
    monkeypatch.setenv("REINVENT4_WEB_ALLOWED_ORIGINS", "https://cofolding.example.com")
    with TestClient(server.create_app()) as client:
        response = client.post("/api/archive", json={"paths": []}, headers={"origin": "https://cofolding.example.com"})
        assert response.status_code not in (403, 415)


def test_reading_routes_ignore_the_origin(agents):
    with TestClient(server.create_app()) as client:
        assert client.get("/api/sessions", headers=CROSS_SITE).status_code == 200


# -- Origin and local ports ---------------------------------------------------


def passed_the_guards(response):
    return response.status_code not in (403, 415)


def test_a_page_on_another_local_port_cannot_change_state(agents):
    headers = {"host": "localhost:8080", "origin": "http://localhost:3000"}
    with TestClient(server.create_app()) as client:
        assert client.post("/api/archive", json={"paths": []}, headers=headers).status_code == 403
        assert client.get("/api/sessions", headers={"host": "localhost:8080"}).status_code == 200


def test_a_page_on_another_local_port_cannot_open_the_socket(agents):
    headers = {"host": "localhost:8080", "origin": "http://localhost:3000"}
    with (
        TestClient(server.create_app()) as client,
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect("/api/chat", headers=headers) as ws,
    ):
        ws.receive_json()
    assert agents == []


@pytest.mark.parametrize(
    "headers",
    [
        # kubectl port-forward on any local port, and the Vite dev proxy
        {"host": "localhost:8080", "origin": "http://localhost:8080"},
        {"host": "127.0.0.1:5173", "origin": "http://127.0.0.1:5173"},
        {"host": "[::1]:9000", "origin": "http://[::1]:9000"},
        # a client without Origin, such as curl or a probe
        {"host": "localhost:8000"},
    ],
)
def test_port_forward_and_dev_proxy_requests_pass(agents, headers):
    with TestClient(server.create_app()) as client:
        assert client.get("/api/health", headers=headers).status_code in (200, 503)
        assert passed_the_guards(client.post("/api/archive", json={"paths": []}, headers=headers))


def test_a_listed_origin_with_a_port_still_works(agents, monkeypatch):
    monkeypatch.setenv("REINVENT4_WEB_ALLOWED_ORIGINS", "http://my-proxy:9000")
    headers = {"host": "localhost:8080", "origin": "http://my-proxy:9000"}
    with TestClient(server.create_app()) as client:
        assert passed_the_guards(client.post("/api/archive", json={"paths": []}, headers=headers))
