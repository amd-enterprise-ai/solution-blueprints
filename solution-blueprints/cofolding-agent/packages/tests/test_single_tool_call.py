# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Tests for asking the endpoint for one tool call per reply.

Some servers refuse a conversation that holds a reply with more than one tool
call. vLLM's ``llama3_json`` parser answers::

    400 'This model only supports single tool-calls at once!'

The turn dies on the request AFTER the calls, so the work has already run by
then and the failure looks unrelated to the reply that caused it. With
``parallel_tool_calls=False`` the model writes one call per reply.

Run from ``packages/``::

    python -m pytest tests/test_single_tool_call.py
"""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import openai
import pytest
from reinvent4_agent.backends.openai_backend import OpenAIBackend


def make_backend() -> OpenAIBackend:
    """Build a backend; the constructor does not touch the network."""
    return OpenAIBackend(
        model="meta-llama/Llama-3.3-70B-Instruct",
        api_key="dummy",
        base_url="http://llm-test-bp/v1",
        system_prompt="sp",
    )


def rejection(message: str) -> openai.BadRequestError:
    request = httpx.Request("POST", "http://llm-test-bp/v1/chat/completions")
    response = httpx.Response(400, request=request, json={"error": {"message": message}})
    return openai.BadRequestError(message, response=response, body={"error": {"message": message}})


def test_an_endpoint_that_rejects_the_hint_is_retried_without_it():
    """
    The parameter is a hint, not a requirement. An endpoint that does not know
    it must not cost the turn.
    """
    backend = make_backend()
    kwargs = {
        "parallel_tool_calls": False,
        "tool_choice": "required",
        "messages": [],
        "max_tokens": 4096,
    }

    message = "Unrecognized request argument supplied: parallel_tool_calls"
    assert backend._adapt_to_rejection(rejection(message), kwargs) is True
    assert "parallel_tool_calls" not in kwargs


def test_dropping_the_hint_changes_nothing_else():
    backend = make_backend()
    messages = [{"role": "user", "content": "hello"}]
    kwargs = {
        "parallel_tool_calls": False,
        "tool_choice": "required",
        "messages": messages,
        "max_tokens": 4096,
    }

    backend._adapt_to_rejection(rejection("unknown parameter parallel_tool_calls"), kwargs)

    assert kwargs["tool_choice"] == "required"
    assert kwargs["messages"] is messages
    assert kwargs["max_tokens"] == 4096


def test_the_hint_is_dropped_once_so_a_second_rejection_surfaces():
    """After the parameter is gone the same rejection no longer matches."""
    backend = make_backend()
    kwargs = {"parallel_tool_calls": False, "messages": []}

    assert backend._adapt_to_rejection(rejection("bad parallel_tool_calls"), kwargs) is True
    assert backend._adapt_to_rejection(rejection("bad parallel_tool_calls"), kwargs) is False


def test_a_rejection_about_something_else_keeps_the_hint():
    """Only a complaint that names the parameter may drop it."""
    backend = make_backend()
    kwargs = {"parallel_tool_calls": False, "tool_choice": "required", "messages": []}

    assert backend._adapt_to_rejection(rejection("Resource not found"), kwargs) is False
    assert kwargs["parallel_tool_calls"] is False


def test_the_single_tool_call_refusal_is_not_silently_retried():
    """
    "This model only supports single tool-calls at once" names no parameter we
    can change after the fact: the reply that caused it is already in the
    history. It must reach the user rather than be retried into a loop.
    """
    backend = make_backend()
    kwargs = {"parallel_tool_calls": False, "tool_choice": "required", "messages": []}

    refusal = "This model only supports single tool-calls at once!"
    assert backend._adapt_to_rejection(rejection(refusal), kwargs) is False


TOOL = {"name": "list_ttps", "description": "List TTPs.", "input_schema": {"type": "object", "properties": {}}}


def _sent_kwargs(tools: list, *, force_tool_use: bool = False) -> dict:
    backend = make_backend()
    message = SimpleNamespace(role="assistant", content="done", tool_calls=None, reasoning_content=None)
    response = SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason="stop")],
        usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1, completion_tokens_details=None),
    )
    sent: list[dict] = []
    backend._request = lambda kwargs: sent.append(dict(kwargs)) or response
    backend.complete(tools, 1024, force_tool_use=force_tool_use)
    return sent[0]


@pytest.mark.parametrize("force_tool_use", [False, True])
def test_a_request_with_tools_asks_for_one_call(force_tool_use):
    assert _sent_kwargs([TOOL], force_tool_use=force_tool_use)["parallel_tool_calls"] is False


def test_a_request_without_tools_does_not_send_the_hint():
    assert "parallel_tool_calls" not in _sent_kwargs([])


def test_complete_sends_the_request_again_without_the_hint():
    backend = make_backend()
    message = SimpleNamespace(role="assistant", content="done", tool_calls=None, reasoning_content=None)
    response = SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason="stop")],
        usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1, completion_tokens_details=None),
    )
    sent: list[dict] = []

    def request(kwargs):
        sent.append(dict(kwargs))
        if len(sent) == 1:
            raise rejection("Unrecognized request argument supplied: parallel_tool_calls")
        return response

    backend._request = request

    result = backend.complete([TOOL], 1024)

    assert result.text == "done"
    assert sent[0]["parallel_tool_calls"] is False
    assert "parallel_tool_calls" not in sent[1]
