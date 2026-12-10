# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""An argument only a person may set is left out of the model's tool schema and dropped from its calls."""

from __future__ import annotations

import asyncio
import copy
from typing import Any

import pytest
from reinvent4_agent import agent as agent_module
from reinvent4_agent.agent import Agent
from reinvent4_agent.backends import ChatResult, ToolCall, ToolResult
from reinvent4_agent.coordinator import ReviewerHandoff, _build_monitor_action_prompt
from reinvent4_agent.system_prompt import DRIVER_SYSTEM_PROMPT, REVIEWER_SYSTEM_PROMPT, SYSTEM_PROMPT

STOP = {
    "name": "stop_optimization",
    "description": "Stop a job.",
    "input_schema": {
        "type": "object",
        "properties": {"job_id": {"type": "string"}, "force": {"type": "boolean", "default": False}},
        "required": ["job_id", "force"],
    },
}
OTHER = {
    "name": "other_tool",
    "description": "Has an argument named force too.",
    "input_schema": {
        "type": "object",
        "properties": {"force": {"type": "boolean"}, "path": {"type": "string"}},
        "required": ["force"],
    },
}


class FakeMCP:
    def __init__(self) -> None:
        self.tools = [copy.deepcopy(STOP), copy.deepcopy(OTHER)]
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def list_tools(self) -> list[dict[str, Any]]:
        return list(self.tools)

    def resolve_tool_name(self, name: str) -> str | None:
        return {"stop_optimization": "stop_optimization", "stop-optimization": "stop_optimization"}.get(
            name, name if name == "other_tool" else None
        )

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
            call = ToolCall(id="t1", name=self.tool, arguments=self.arguments)
            return ChatResult(tool_calls=[call], needs_tool_response=True)
        return ChatResult(text="Done.")


def run_call(tool: str, arguments: dict[str, Any]) -> tuple[FakeMCP, ScriptedBackend]:
    mcp = FakeMCP()
    backend = ScriptedBackend(tool, arguments)
    asyncio.run(Agent(mcp, backend).chat("Go"))  # type: ignore[arg-type]
    return mcp, backend


def test_the_model_is_not_offered_the_force_argument_of_stop_optimization():
    mcp, backend = run_call("other_tool", {"force": True})
    offered = {tool["name"]: tool for tool in backend.offered}
    schema = offered["stop_optimization"]["input_schema"]
    assert "force" not in schema["properties"]
    assert schema["properties"]["job_id"] == {"type": "string"}
    assert schema["required"] == ["job_id"]


def test_removing_the_argument_leaves_the_cached_schema_alone():
    mcp, _ = run_call("other_tool", {"force": True})
    assert mcp.tools[0] == STOP
    assert "force" in mcp.tools[0]["input_schema"]["properties"]


def test_another_tool_keeps_an_argument_of_the_same_name_in_its_schema():
    _, backend = run_call("other_tool", {"force": True})
    offered = {tool["name"]: tool for tool in backend.offered}
    properties = dict(offered["other_tool"]["input_schema"]["properties"])
    properties.pop("retry")
    assert properties == OTHER["input_schema"]["properties"]
    assert offered["other_tool"]["input_schema"]["required"] == OTHER["input_schema"]["required"]


@pytest.mark.parametrize("force", [True, "true", "True", False])
@pytest.mark.parametrize("name", ["stop_optimization", "stop-optimization"])
def test_a_stop_the_model_issues_reaches_the_server_without_force(name, force):
    mcp, _ = run_call(name, {"job_id": "845238a8", "force": force})
    assert mcp.calls == [("stop_optimization", {"job_id": "845238a8"})]


def test_the_dropped_argument_is_logged(caplog):
    with caplog.at_level("INFO", logger=agent_module.logger.name):
        run_call("stop_optimization", {"job_id": "845238a8", "force": True})
    assert any("dropped the argument(s) force" in record.getMessage() for record in caplog.records)


def test_the_arguments_of_another_tool_pass_through_untouched():
    mcp, _ = run_call("other_tool", {"force": True, "path": "a.pdb"})
    assert mcp.calls == [("other_tool", {"force": True, "path": "a.pdb"})]


def test_a_stop_without_force_is_not_changed():
    arguments = {"job_id": "845238a8"}
    mcp, _ = run_call("stop_optimization", arguments)
    assert mcp.calls == [("stop_optimization", {"job_id": "845238a8"})]


def test_an_envelope_around_all_arguments_cannot_carry_force_to_the_server():
    """The server ignores keys it does not know, so job_id is missing and the call is refused there."""
    arguments = {"type": "object", "value": {"job_id": "845238a8", "force": True}}
    mcp, _ = run_call("stop_optimization", arguments)
    assert mcp.calls == [("stop_optimization", arguments)]


def test_the_prompts_do_not_tell_the_model_about_force():
    rejected = _build_monitor_action_prompt("goal", "845238a8", ReviewerHandoff(verdict="reject"), "text")
    unparsed = _build_monitor_action_prompt("goal", "845238a8", None, "text")
    start = SYSTEM_PROMPT.index("stop_optimization refuses")
    stop_guidance = SYSTEM_PROMPT[start : start + 1200]
    # The TTP template field `force` elsewhere in the system prompt is unrelated to stopping.
    for text in (stop_guidance, rejected, unparsed):
        assert "force" not in text.lower()
    assert "Jobs panel" in stop_guidance
    assert "Jobs panel" in rejected


def test_the_prompts_tell_the_model_not_to_write_latex():
    for prompt in (DRIVER_SYSTEM_PROMPT, REVIEWER_SYSTEM_PROMPT):
        assert "not LaTeX" in prompt or "does not render LaTeX" in prompt
        assert "µM" in prompt and "nM" in prompt
        assert "$...$" in prompt
