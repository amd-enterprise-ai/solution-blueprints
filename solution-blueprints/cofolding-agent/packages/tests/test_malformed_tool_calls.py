# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""A tool call written as text that is not valid JSON.

The model can write a call as bare JSON that does not decode, for example
with an unclosed string in a nested argument.  No tool can run from it, and
the raw JSON is not an answer for the user, so the agent asks the model to
send the call again, and tells it why the call did not decode.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from reinvent4_agent.agent import (
    MALFORMED_TOOL_CALL_ANSWER,
    MALFORMED_TOOL_CALL_PROMPT,
    MAX_MALFORMED_TOOL_CALL_RETRIES,
    Agent,
)
from reinvent4_agent.backends.openai_backend import OpenAIBackend

#: What Llama 3.3 wrote in a staging run: ``smiles`` and ``ttp`` are JSON
#: strings inside the call, and the ``ttp`` string is not closed.
MALFORMED_CALL = (
    '{"type": "function", "name": "score_molecules", "parameters": {"smiles'
    '": "[\\"CC1=C(SC2=C1C(=N[C@H](C3=NN=C(N32)C)CC(=O)OC(C)(C)C)C4=CC=C(C=C'
    '4)Cl)C\\", \\"CC1=C(SC2=C1C(=NC(C3=NN=C(N32)C)CC(=O)OC(C)(C)C)C4=CC=C(C='
    'C4)Cl)C\\", \\"CC1=C(SC2=C1C(=NC(C3=NN=C(N32)C)CC(=O)NCC)C4=CC=C(C=C4)Cl'
    ')C\\"], "ttp": "{\\"target\\": {\\"structure_path\\": \\"uploads/agent/4ZC9.'
    'cif\\", \\"structure_chain\\": \\"A\\", \\"pdb_id\\": \\"4ZC9\\"}, \\"scoring\\":'
    ' {\\"objectives\\": [{\\"name\\": \\"Boltz\\", \\"type\\": \\"external\\", \\"ser'
    'vice\\": \\"boltz\\", \\"service_params\\": {\\"affinity_mode\\": \\"pKi\\"}, \\'
    '"weight\\": 1.0}]}}"}}'
)

#: Where :data:`MALFORMED_CALL` stops decoding.
PARSE_ERROR = "Expecting ',' delimiter at character 288"

RETRY_PROMPT = MALFORMED_TOOL_CALL_PROMPT.format(error=PARSE_ERROR)

VALID_CALL = json.dumps(
    {"type": "function", "name": "score_molecules", "parameters": {"smiles": ["CCO"], "ttp": "brd4"}}
)


class _Message:
    def __init__(self, content: str | None) -> None:
        self.role = "assistant"
        self.content = content
        self.tool_calls = None


class _Choice:
    def __init__(self, message: _Message) -> None:
        self.message = message
        self.finish_reason = "stop"


class _Usage:
    prompt_tokens = 100
    completion_tokens = 20
    completion_tokens_details = None


class _Response:
    def __init__(self, content: str) -> None:
        self.choices = [_Choice(_Message(content))]
        self.usage = _Usage()


class _MCP:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def list_tools(self) -> list[dict[str, Any]]:
        return [{"name": "score_molecules", "description": "", "input_schema": {"type": "object"}}]

    def resolve_tool_name(self, name: str) -> str | None:
        return name if name == "score_molecules" else None

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> str:
        self.calls.append((name, arguments))
        return '{"scores": [0.5]}'


class _Events:
    """Records what the agent hands to the UI."""

    def __init__(self) -> None:
        self.seen: list[str] = []

    def __getattr__(self, name: str) -> Any:
        if not name.startswith("on_"):
            raise AttributeError(name)
        return lambda *args, **kwargs: self.seen.append(repr((name, args, kwargs)))


def _backend(replies: list[str]) -> tuple[OpenAIBackend, list[dict[str, Any]]]:
    backend = OpenAIBackend(
        model="meta-llama/Llama-3.3-70B-Instruct",
        api_key="dummy",
        base_url="http://localhost:8000/v1",
        system_prompt="sp",
    )
    sent: list[dict[str, Any]] = []
    queue = list(replies)

    def request(kwargs: dict[str, Any]) -> _Response:
        sent.append({**kwargs, "messages": [dict(m) for m in kwargs["messages"]]})
        return _Response(queue.pop(0))

    backend._request = request  # type: ignore[method-assign]
    return backend, sent


def test_the_staging_reply_is_a_tool_call_that_cannot_be_read() -> None:
    assert len(MALFORMED_CALL) == 581
    backend, _ = _backend([MALFORMED_CALL])

    result = backend.complete([], 4096)

    assert result.malformed_tool_call
    assert result.malformed_tool_call_error == PARSE_ERROR
    assert not result.needs_tool_response
    assert result.tool_calls == []


def test_an_ordinary_answer_is_not_a_malformed_tool_call() -> None:
    backend, _ = _backend(["JQ1 binds BRD4 BD1."])

    assert not backend.complete([], 4096).malformed_tool_call


def test_the_model_is_asked_again_and_the_tool_runs() -> None:
    backend, sent = _backend([MALFORMED_CALL, VALID_CALL, "Ranked by affinity."])
    mcp = _MCP()
    events = _Events()

    answer = asyncio.run(Agent(mcp, backend, event_handler=events).chat("score JQ1 and two analogs"))

    assert answer == "Ranked by affinity."
    assert not any(PARSE_ERROR in e or "4ZC9" in e for e in events.seen)
    assert mcp.calls == [("score_molecules", {"smiles": ["CCO"], "ttp": "brd4"})]
    retry = sent[1]
    assert retry["messages"][-1] == {"role": "user", "content": RETRY_PROMPT}
    assert retry["messages"][-2]["role"] == "assistant"
    assert sent[0]["tool_choice"] == "required"
    assert sent[2]["tool_choice"] == "auto"


def test_the_retry_does_not_force_a_tool_call() -> None:
    """
    A forced request makes vLLM read the whole reply as a list of calls; in
    staging such a retry ran for about 105 s and ended in HTTP 400.
    """
    backend, sent = _backend([MALFORMED_CALL, VALID_CALL, "Ranked by affinity."])

    asyncio.run(Agent(_MCP(), backend).chat("score JQ1 and two analogs"))

    assert [request["tool_choice"] for request in sent] == ["required", "auto", "auto"]


def test_the_retry_prompt_names_the_error_and_the_structure_path() -> None:
    backend, sent = _backend([MALFORMED_CALL, VALID_CALL, "Ranked by affinity."])

    asyncio.run(Agent(_MCP(), backend).chat("score JQ1 and two analogs"))

    prompt = sent[1]["messages"][-1]["content"]
    assert f"({PARSE_ERROR})" in prompt
    assert "structure_path" in prompt
    assert len(prompt) < 300


def test_the_history_alternates_after_the_retry() -> None:
    """Mistral and DeepSeek templates refuse two user or two assistant turns in a row."""
    backend, sent = _backend([MALFORMED_CALL, VALID_CALL, "Ranked by affinity."])

    asyncio.run(Agent(_MCP(), backend).chat("score JQ1 and two analogs"))

    assert [m["role"] for m in sent[1]["messages"]] == ["system", "user", "assistant", "user"]
    roles = [m["role"] for m in sent[-1]["messages"] if m["role"] != "tool"]
    assert roles == ["system", "user", "assistant"]


def test_the_raw_json_is_never_the_answer() -> None:
    backend, sent = _backend([MALFORMED_CALL] * (MAX_MALFORMED_TOOL_CALL_RETRIES + 1))
    mcp = _MCP()

    answer = asyncio.run(Agent(mcp, backend).chat("score JQ1 and two analogs"))

    assert answer == MALFORMED_TOOL_CALL_ANSWER
    assert len(sent) == MAX_MALFORMED_TOOL_CALL_RETRIES + 1
    assert mcp.calls == []
    prompts = [m for m in sent[-1]["messages"] if m == {"role": "user", "content": RETRY_PROMPT}]
    assert len(prompts) == MAX_MALFORMED_TOOL_CALL_RETRIES
    # Once the turn has ended, only the answer the user saw stays in the history.
    assert backend._messages[1:] == [
        {"role": "user", "content": "score JQ1 and two analogs"},
        {"role": "assistant", "content": MALFORMED_TOOL_CALL_ANSWER},
    ]
