# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""The model can mark a call as the retry of a failed one.

The agent offers a ``retry`` flag on every tool. The UI reads it from the
recorded call, and the tool never receives it.
"""

from __future__ import annotations

import ast
import asyncio
import copy
from pathlib import Path
from typing import Any

import pytest
from reinvent4_agent.agent import (
    MAX_IDENTICAL_FAILURES,
    RETRY_ARGUMENT,
    Agent,
    _with_retry_argument,
    _without_human_only_arguments,
)
from reinvent4_agent.backends import ChatResult, ToolCall, ToolResult
from reinvent4_agent.system_prompt import DRIVER_SYSTEM_PROMPT, REVIEWER_SYSTEM_PROMPT
from reinvent4_agent.web import campaign
from reinvent4_agent.web.events import WebSocketEventHandler

FETCH = {
    "name": "fetch_compound",
    "description": "Look up a compound.",
    "input_schema": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
}
LOCAL = {
    "name": "campaign_log",
    "description": "Keep a note.",
    "input_schema": {"type": "object", "properties": {"note": {"type": "string"}}},
}


class FakeMCP:
    def __init__(self) -> None:
        self.tools = [copy.deepcopy(FETCH)]
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def list_tools(self) -> list[dict[str, Any]]:
        return list(self.tools)

    def resolve_tool_name(self, name: str) -> str | None:
        return name if name == "fetch_compound" else None

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> str:
        self.calls.append((name, arguments))
        return "{}"


class ScriptedBackend:
    def __init__(self, tool: str, arguments: dict[str, Any]) -> None:
        self.tool = tool
        self.arguments = arguments
        self.offered: list[dict[str, Any]] = []
        self.calls = 0

    def repair_dangling_tool_use(self) -> None:
        pass

    def add_user_message(self, content: str) -> None:
        pass

    def add_tool_results(self, results: list[ToolResult]) -> None:
        pass

    def complete(self, tools: list[dict[str, Any]], max_tokens: int, *, force_tool_use: bool = False) -> ChatResult:
        self.offered = tools
        self.calls += 1
        if self.calls == 1:
            return ChatResult(
                tool_calls=[ToolCall(id="t1", name=self.tool, arguments=self.arguments)], needs_tool_response=True
            )
        return ChatResult(text="Done.")


def run_call(
    tool: str, arguments: dict[str, Any], **agent_options: Any
) -> tuple[FakeMCP, ScriptedBackend, list[dict[str, Any]], list[dict[str, Any]]]:
    mcp = FakeMCP()
    backend = ScriptedBackend(tool, arguments)
    events: list[dict[str, Any]] = []
    agent = Agent(mcp, backend, event_handler=WebSocketEventHandler(sink=events.append), **agent_options)  # type: ignore[arg-type]
    local_calls: list[dict[str, Any]] = []
    agent.local_tools["campaign_log"] = (LOCAL, lambda a: local_calls.append(a) or '{"ok": true}')
    asyncio.run(agent.chat("Go"))
    return mcp, backend, events, local_calls


def test_every_offered_tool_has_the_retry_flag():
    _, backend, _, _ = run_call("fetch_compound", {"name": "aspirin"})
    offered = {tool["name"]: tool["input_schema"]["properties"] for tool in backend.offered}
    assert offered["fetch_compound"][RETRY_ARGUMENT]["type"] == "boolean"
    assert offered["campaign_log"][RETRY_ARGUMENT]["type"] == "boolean"
    assert offered["fetch_compound"]["name"] == {"type": "string"}


def test_the_flag_says_at_the_call_what_it_is_for():
    """Without a description the model does not set the flag: the prompt alone is too far away."""
    _, backend, _, _ = run_call("fetch_compound", {"name": "aspirin"})
    for tool in backend.offered:
        description = tool["input_schema"]["properties"][RETRY_ARGUMENT].get("description", "")
        assert "retries" in description, tool["name"]
        # It repeats on every tool, so it stays short.
        assert len(description) <= 90, len(description)


def test_the_prompts_tell_the_model_to_mark_a_retry():
    """The rule needs the emphatic wording and a worked example: a plain mention did not work."""
    for prompt in (DRIVER_SYSTEM_PROMPT, REVIEWER_SYSTEM_PROMPT):
        assert "MUST carry `retry: true`" in prompt
        assert "Set it on no other call." in prompt
    # Each prompt shows a failed call and the same call again with the flag.
    assert '`profile_interactions({"smiles": ["CCO"], ..., "retry": true})`' in DRIVER_SYSTEM_PROMPT
    assert '`get_ttp({"ttp_id": "x", "retry": true})`' in REVIEWER_SYSTEM_PROMPT


#: The agent sends the system prompt and every tool schema with each request. The AIM serves a
#: 131072-token window, but the stock profile serves 32768, so this keeps room for the
#: conversation there. Measured with the backend's own estimate, which is the one it acts on.
MAX_PROMPT_TOKENS = 25_000


def test_the_prompt_and_the_tool_schemas_leave_room_for_the_conversation():
    import json

    from reinvent4_agent.backends.openai_backend import CHARS_PER_TOKEN, OpenAIBackend
    from reinvent4_mcp import server

    tools = [
        _without_human_only_arguments({"name": t.name, "description": t.description, "input_schema": t.inputSchema})
        for t in asyncio.run(server.mcp.list_tools())
    ] + [campaign.TOOL_DEFINITION]
    schemas = json.dumps(OpenAIBackend._convert_tools([_with_retry_argument(t) for t in tools]))
    tokens = (len(DRIVER_SYSTEM_PROMPT) + len(schemas)) / CHARS_PER_TOKEN

    assert tokens < MAX_PROMPT_TOKENS, f"{round(tokens)} tokens of prompt and tool schemas"


def test_the_flag_is_not_required_and_the_cached_schema_is_unchanged():
    mcp, backend, _, _ = run_call("fetch_compound", {"name": "aspirin"})
    offered = {tool["name"]: tool for tool in backend.offered}
    assert offered["fetch_compound"]["input_schema"]["required"] == ["name"]
    assert mcp.tools[0] == FETCH


def test_the_reviewer_also_gets_the_flag_on_its_allowed_tools():
    _, backend, _, _ = run_call("fetch_compound", {"name": "aspirin"}, allowed_tools={"fetch_compound"})
    assert [tool["name"] for tool in backend.offered] == ["fetch_compound"]
    assert RETRY_ARGUMENT in backend.offered[0]["input_schema"]["properties"]


@pytest.mark.parametrize("flag", [True, "true", {"type": "boolean", "value": True}, False])
def test_the_tool_never_receives_the_flag(flag):
    mcp, _, _, _ = run_call("fetch_compound", {"name": "aspirin", "retry": flag})
    assert mcp.calls == [("fetch_compound", {"name": "aspirin"})]


def test_a_local_tool_never_receives_the_flag():
    _, _, _, local_calls = run_call("campaign_log", {"note": "goal", "retry": True})
    assert local_calls == [{"note": "goal"}]


def test_the_recorded_call_keeps_the_flag_for_the_ui():
    _, _, events, _ = run_call("fetch_compound", {"name": "aspirin", "retry": True})
    calls = [event for event in events if event.get("type") == "tool_call"]
    assert [call["arguments"] for call in calls] == [{"name": "aspirin", "retry": True}]


def test_scoping_the_tools_twice_gives_the_same_list():
    mcp = FakeMCP()
    agent = Agent(mcp, ScriptedBackend("fetch_compound", {}))  # type: ignore[arg-type]
    assert asyncio.run(agent._scoped_tools()) == asyncio.run(agent._scoped_tools())


class FailingMCP(FakeMCP):
    async def call_tool(self, name: str, arguments: dict[str, Any]) -> str:
        self.calls.append((name, arguments))
        raise RuntimeError("no such compound")


class RepeatingBackend(ScriptedBackend):
    """Calls the same failing tool every round, with the retry flag on every call but the first."""

    def complete(self, tools: list[dict[str, Any]], max_tokens: int, *, force_tool_use: bool = False) -> ChatResult:
        self.calls += 1
        arguments = dict(self.arguments) if self.calls == 1 else {**self.arguments, "retry": True}
        call = ToolCall(id=f"t{self.calls}", name=self.tool, arguments=arguments)
        return ChatResult(tool_calls=[call], needs_tool_response=True)


def test_the_retry_flag_does_not_make_a_repeated_failure_look_like_a_new_call():
    mcp = FailingMCP()
    backend = RepeatingBackend("fetch_compound", {"name": "asprinn"})
    asyncio.run(Agent(mcp, backend).chat("Go"))  # type: ignore[arg-type]
    assert len(mcp.calls) == MAX_IDENTICAL_FAILURES


def _server_tool_parameters() -> dict[str, list[str]]:
    """The parameter names of every tool the MCP server registers, read from its source."""
    source = Path(__file__).resolve().parents[1] / "reinvent4_mcp" / "server.py"
    tree = ast.parse(source.read_text())
    tools: dict[str, list[str]] = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and any(
            isinstance(d, ast.Call) and isinstance(d.func, ast.Name) and d.func.id == "tool"
            for d in node.decorator_list
        ):
            args = node.args
            tools[node.name] = [a.arg for a in [*args.posonlyargs, *args.args, *args.kwonlyargs]]
    return tools


def test_no_tool_has_an_argument_named_like_the_retry_flag():
    """The agent removes the flag from every call, so a tool argument of that name would never arrive."""
    tools = _server_tool_parameters()
    assert len(tools) > 20
    assert {name: params for name, params in tools.items() if RETRY_ARGUMENT in params} == {}
    assert RETRY_ARGUMENT not in campaign.TOOL_DEFINITION["input_schema"]["properties"]
