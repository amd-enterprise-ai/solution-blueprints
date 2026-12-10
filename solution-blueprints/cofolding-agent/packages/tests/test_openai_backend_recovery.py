# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Tests for recovering from a rejected forced tool call.

``tool_choice="required"`` makes the endpoint parse the whole reply as a JSON
list of tool calls, and it answers HTTP 400 when that parse fails. A reasoning
model causes this with its own output: it opens with a thinking block, which is
not JSON, so nothing parses unless the model finishes thinking and writes the
call inside the token budget.

Measured against a live Qwen3-32B: forcing a tool call was rejected 4 times out
of 4, and the same request without forcing was accepted 4 times out of 4.

Run from ``packages/``::

    python -m pytest tests/test_openai_backend_recovery.py
"""

from __future__ import annotations

import httpx
import openai
import pytest
from reinvent4_agent.backends.openai_backend import (
    CONTEXT_SAFETY_MARGIN,
    OpenAIBackend,
    _reported_room,
)


def make_backend() -> OpenAIBackend:
    """Build a backend; the constructor does not touch the network."""
    return OpenAIBackend(
        model="Qwen/Qwen3-32B",
        api_key="dummy",
        base_url="http://llm-test-bp/v1",
        system_prompt="sp",
    )


def rejection(message: str) -> openai.BadRequestError:
    """An HTTP 400 shaped like the one the endpoint actually returns."""
    request = httpx.Request("POST", "http://llm-test-bp/v1/chat/completions")
    response = httpx.Response(400, request=request, json={"error": {"message": message}})
    return openai.BadRequestError(message, response=response, body={"error": {"message": message}})


#: The real rejection, trimmed. The model opened with a thinking block, so the
#: server never reached a closing bracket.
UNPARSEABLE_TOOL_CALL = (
    "1 validation error for list[function-wrap[__log_extra_fields__()]]\n"
    "  Invalid JSON: EOF while parsing a list at line 7102 column 0 "
    '[type=json_invalid, input_value=\'[\\n\\n{\\n  "name": "fetch...\', input_type=str]'
)


def test_an_unparseable_forced_tool_call_retries_without_forcing():
    backend = make_backend()
    kwargs = {"tool_choice": "required", "messages": [], "tools": [{}]}

    assert backend._adapt_to_rejection(rejection(UNPARSEABLE_TOOL_CALL), kwargs) is True
    assert kwargs["tool_choice"] == "auto"


def test_the_retry_changes_nothing_else():
    """Only the tool choice is relaxed; the request is otherwise unchanged."""
    backend = make_backend()
    messages = [{"role": "user", "content": "hello"}]
    tools = [{"type": "function"}]
    kwargs = {"tool_choice": "required", "messages": messages, "tools": tools, "max_tokens": 4096}

    backend._adapt_to_rejection(rejection(UNPARSEABLE_TOOL_CALL), kwargs)

    assert kwargs["messages"] is messages
    assert kwargs["tools"] is tools
    assert kwargs["max_tokens"] == 4096


def reply_and_capture(backend: OpenAIBackend, error: openai.BadRequestError) -> list[dict]:
    """Make the endpoint reject the first request with *error* and accept the next.

    Returns a copy of each request as it was sent.
    """
    from types import SimpleNamespace

    message = SimpleNamespace(role="assistant", content="done", tool_calls=None, reasoning_content=None)
    response = SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason="stop")],
        usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1, completion_tokens_details=None),
    )
    sent: list[dict] = []

    def request(kwargs):
        sent.append(dict(kwargs))
        if len(sent) == 1:
            raise error
        return response

    backend._request = request
    return sent


TOOL = {"name": "list_ttps", "description": "List TTPs.", "input_schema": {"type": "object", "properties": {}}}


def test_complete_sends_the_forced_call_again_without_forcing():
    backend = make_backend()
    sent = reply_and_capture(backend, rejection(UNPARSEABLE_TOOL_CALL))

    result = backend.complete([TOOL], 4096, force_tool_use=True)

    assert result.text == "done"
    assert [request["tool_choice"] for request in sent] == ["required", "auto"]


def test_a_request_that_did_not_force_a_tool_call_is_not_retried_this_way():
    """
    Without forcing, the endpoint already returns text when it finds no call,
    so a JSON complaint means something else and must not be swallowed here.
    """
    backend = make_backend()
    kwargs = {"tool_choice": "auto", "messages": []}

    assert backend._adapt_to_rejection(rejection(UNPARSEABLE_TOOL_CALL), kwargs) is False
    assert kwargs["tool_choice"] == "auto"


@pytest.mark.parametrize(
    "message",
    [
        "This model's maximum context length is 32768 tokens",
        "The model `Qwen/Qwen3-32B` does not exist",
        "Resource not found",
    ],
)
def test_an_unrelated_rejection_is_not_treated_as_a_tool_call_parse_failure(message):
    """A real configuration error must still be reported, not retried away."""
    backend = make_backend()
    kwargs = {"tool_choice": "required", "messages": []}

    assert backend._adapt_to_rejection(rejection(message), kwargs) is False
    assert kwargs["tool_choice"] == "required"


def test_the_retry_is_offered_once_so_a_persistent_failure_still_surfaces():
    """
    After the tool choice is relaxed a second rejection no longer matches, so
    the error reaches the user instead of looping.
    """
    backend = make_backend()
    kwargs = {"tool_choice": "required", "messages": []}

    assert backend._adapt_to_rejection(rejection(UNPARSEABLE_TOOL_CALL), kwargs) is True
    assert backend._adapt_to_rejection(rejection(UNPARSEABLE_TOOL_CALL), kwargs) is False


# -- the conversation outgrowing the context window -------------------------


def overflow(used: int, requested: int, context: int) -> openai.BadRequestError:
    """The rejection vLLM returns when the prompt plus the reply do not fit."""
    return rejection(
        f"You passed {used} input tokens and requested {requested} output tokens. "
        f"However, the model's context length is only {context} tokens, resulting "
        f"in a maximum input length of {context - requested} tokens. Please reduce "
        f"the length of the input prompt. (parameter=input_tokens, value={used})"
    )


def test_a_reply_that_does_not_fit_is_asked_for_smaller():
    """
    A 4096-token reply against a 32768-token context, reporting 28673 input
    tokens.

    Those two numbers sum to one over the context, which is what vLLM reports
    instead of the prompt it measured, so the reply is halved rather than
    sized from them. See ``test_a_derived_report_is_not_used_to_size``.
    """
    backend = make_backend()
    kwargs = {"max_tokens": 4096, "messages": []}

    assert backend._adapt_to_rejection(overflow(28673, 4096, 32768), kwargs) is True
    assert kwargs["max_tokens"] == 2048


def test_a_measured_report_sizes_the_reply_with_a_margin():
    """
    The reply is sized to the room left minus a margin: the endpoint can count
    the same conversation one token larger on the retry, so the exact
    remainder can fail again.
    """
    backend = make_backend()
    kwargs = {"max_tokens": 4096, "messages": []}

    assert backend._adapt_to_rejection(overflow(30000, 4096, 32768), kwargs) is True
    assert kwargs["max_tokens"] == 32768 - 30000 - CONTEXT_SAFETY_MARGIN
    assert kwargs["max_tokens"] < 32768 - 30000


def test_the_smaller_reply_uses_the_token_parameter_the_endpoint_wants():
    """Reasoning endpoints take the cap as max_completion_tokens."""
    backend = make_backend()
    backend._token_param = "max_completion_tokens"
    kwargs = {"max_completion_tokens": 4096, "messages": []}

    assert backend._adapt_to_rejection(overflow(28673, 4096, 32768), kwargs) is True
    assert kwargs["max_completion_tokens"] == 2048


def test_a_conversation_with_no_room_left_is_reported_not_retried():
    """
    Shrinking the reply cannot save a prompt that already fills the context.
    Retrying with a few tokens would return a truncated sentence instead of
    telling the user the conversation has to be shortened.
    """
    backend = make_backend()
    kwargs = {"max_tokens": 4096, "messages": []}

    assert backend._adapt_to_rejection(overflow(32700, 4096, 32768), kwargs) is False
    assert kwargs["max_tokens"] == 4096


def test_the_reply_keeps_shrinking_while_the_endpoint_keeps_refusing():
    """
    An endpoint that reports no usable prompt size cannot be trusted to be
    satisfied by one resize. Each refusal must leave the request strictly
    smaller than the last, or the retries are the same request sent again.
    """
    backend = make_backend()
    kwargs = {"max_tokens": 4096, "messages": []}

    caps = []
    for _ in range(3):
        requested = kwargs["max_tokens"]
        assert backend._adapt_to_rejection(overflow(32769 - requested, requested, 32768), kwargs) is True
        caps.append(kwargs["max_tokens"])

    assert caps == [2048, 1024, 512]
    # One more halving would leave less than a useful reply.
    assert backend._adapt_to_rejection(overflow(32769 - 512, 512, 32768), kwargs) is False


def test_a_measured_report_that_leaves_more_room_still_shrinks():
    """A report that the sent reply fits must not send the same request again."""
    backend = make_backend()
    kwargs = {"max_tokens": 2048, "messages": []}

    assert backend._adapt_to_rejection(overflow(28000, 2048, 32768), kwargs) is True
    assert kwargs["max_tokens"] == 1024


def test_a_derived_report_is_not_used_to_size():
    """
    vLLM can report the largest prompt that would have fitted the cap, plus
    one, not the prompt it measured: a 38-token prompt sent with
    max_tokens=32760 is rejected as "You passed 9 input tokens". Sizing a reply
    from a number like that subtracts a fixed amount however large the real
    overflow is, so such a report must be refused.
    """
    assert _reported_room(9, 32760, 32768) is None
    assert _reported_room(28673, 4096, 32768) is None
    # A report that does not sum to one over the context was measured.
    assert _reported_room(7500, 1000, 8192) == 8192 - 7500 - CONTEXT_SAFETY_MARGIN


@pytest.mark.parametrize(
    ("used", "requested", "context"),
    [
        (7000, 2048, 8192),  # small window
        (30000, 4096, 32768),  # medium window
        (130000, 8192, 131072),  # large window
        (250000, 16384, 262144),  # very large window
    ],
)
def test_the_reply_is_sized_from_the_reported_context_not_a_fixed_number(used, requested, context):
    """
    Nothing here is tied to one model. Every number comes from the rejection,
    so the same code serves an 8k context and a 256k one.

    Each case reports a measured prompt size: none sums to one over its context.
    """
    assert used + requested != context + 1, "this case would be a derived report"
    backend = make_backend()
    kwargs = {"max_tokens": requested, "messages": []}

    assert backend._adapt_to_rejection(overflow(used, requested, context), kwargs) is True
    assert kwargs["max_tokens"] == context - used - CONTEXT_SAFETY_MARGIN


def test_the_openai_wording_for_the_same_condition_is_understood():
    """
    OpenAI and Azure report this differently from vLLM: the context first, then
    the split between messages and completion. An agent pointed at such an
    endpoint has to recover the same way it does against vLLM.
    """
    backend = make_backend()
    kwargs = {"max_tokens": 1000, "messages": []}
    message = (
        "This model's maximum context length is 8192 tokens. However, you "
        "requested 8500 tokens (7500 in the messages, 1000 in the completion). "
        "Please reduce the length of the messages or completion."
    )

    assert backend._adapt_to_rejection(rejection(message), kwargs) is True
    assert kwargs["max_tokens"] == 8192 - 7500 - CONTEXT_SAFETY_MARGIN


def test_a_rejection_about_something_else_is_left_alone():
    """A message with no token arithmetic in it must not be read as overflow."""
    backend = make_backend()
    kwargs = {"max_tokens": 4096, "messages": []}

    assert backend._adapt_to_rejection(rejection("Resource not found"), kwargs) is False
    assert kwargs["max_tokens"] == 4096


def test_complete_sends_a_reply_that_does_not_fit_again_smaller():
    backend = make_backend()
    sent = reply_and_capture(backend, overflow(28673, 4096, 32768))

    result = backend.complete([], 4096)

    assert result.text == "done"
    assert [request["max_tokens"] for request in sent] == [4096, 2048]
