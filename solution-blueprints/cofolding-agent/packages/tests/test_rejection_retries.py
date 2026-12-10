# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Tests for adapting a rejected request more than once.

A turn can be rejected twice for the same reason::

    You passed 28673 input tokens and requested 4096 output tokens.
    However, the model's context length is only 32768 tokens ...

    -> resized, sent again

    You passed 28738 input tokens and requested 4031 output tokens.
    However, the model's context length is only 32768 tokens ...

The second rejection calls for a second adaptation, so it must be read rather
than reported to the user. Both rejections report a derived prompt size (each
sums with its requested cap to one over the context), so each halves the reply.

Run from ``packages/``::

    python -m pytest tests/test_rejection_retries.py
"""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import openai
import pytest
from reinvent4_agent.backends import EndpointError
from reinvent4_agent.backends.openai_backend import (
    CONTEXT_SAFETY_MARGIN,
    MAX_REJECTION_ADAPTATIONS,
    MIN_USEFUL_OUTPUT_TOKENS,
    OpenAIBackend,
)

CONTEXT = 32768


def overflow_message(used: int, requested: int, context: int = CONTEXT) -> str:
    """The wording vLLM uses."""
    return (
        f"You passed {used} input tokens and requested {requested} output tokens. "
        f"However, the model's context length is only {context} tokens, resulting "
        f"in a maximum input length of {context - requested} tokens. Please reduce "
        f"the length of the input prompt."
    )


def rejection(message: str) -> openai.BadRequestError:
    request = httpx.Request("POST", "http://llm-test-bp/v1/chat/completions")
    response = httpx.Response(400, request=request, json={"error": {"message": message}})
    return openai.BadRequestError(message, response=response, body={"error": {"message": message}})


def fake_response() -> SimpleNamespace:
    message = SimpleNamespace(role="assistant", content="done", tool_calls=None, reasoning_content=None)
    return SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason="stop")],
        usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1, completion_tokens_details=None),
    )


def make_backend(replies: list) -> tuple[OpenAIBackend, list[dict]]:
    """A backend whose transport replays *replies*, recording each request.

    Each entry is either an exception to raise or a response to return.
    """
    backend = OpenAIBackend(
        model="meta-llama/Llama-3.3-70B-Instruct",
        api_key="dummy",
        base_url="http://llm-test-bp/v1",
        system_prompt="sp",
    )
    sent: list[dict] = []
    remaining = list(replies)

    def fake_request(kwargs):
        sent.append(dict(kwargs))
        outcome = remaining.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    backend._request = fake_request
    return backend, sent


TOOL = {"name": "list_ttps", "description": "List TTPs.", "input_schema": {"type": "object", "properties": {}}}

UNPARSEABLE_TOOL_CALL = "Invalid JSON: EOF while parsing a list at line 7102 column 0 [type=json_invalid]"


def test_a_second_overflow_is_adapted_instead_of_raised():
    backend, sent = make_backend(
        [
            rejection(overflow_message(28673, 4096)),
            rejection(overflow_message(28738, 4031)),
            fake_response(),
        ]
    )

    result = backend.complete(tools=[], max_tokens=4096)

    assert result.text == "done"
    assert len(sent) == 3, "the second rejection must be adapted, not raised"
    assert sent[0]["max_tokens"] == 4096
    assert sent[1]["max_tokens"] == 2048
    assert sent[2]["max_tokens"] == 1024


def test_derived_reports_converge_to_a_useful_reply():
    """
    Sizing from a derived report would shave about 65 tokens per attempt
    (4096 -> 4031 -> 3966 -> 3901) and stay far above the floor. Halving
    reaches the smallest useful reply within the attempt bound.
    """
    rejections = [rejection(overflow_message(CONTEXT + 1 - cap, cap)) for cap in (4096, 2048, 1024)]
    backend, sent = make_backend([*rejections, fake_response()])

    assert backend.complete(tools=[], max_tokens=4096).text == "done"

    caps = [request["max_tokens"] for request in sent]
    assert caps == [4096, 2048, 1024, 512]
    assert len(sent) == MAX_REJECTION_ADAPTATIONS + 1
    assert caps[-1] >= MIN_USEFUL_OUTPUT_TOKENS, "the floor must still be a usable reply"


def test_a_measured_report_sizes_the_retry_from_its_numbers():
    backend, sent = make_backend([rejection(overflow_message(30000, 4096)), fake_response()])

    backend.complete(tools=[], max_tokens=4096)

    assert sent[1]["max_tokens"] == CONTEXT - 30000 - CONTEXT_SAFETY_MARGIN


def test_each_retry_asks_for_less_than_the_one_before():
    """A repeat that did not shrink would be a loop, not a recovery."""
    backend, sent = make_backend(
        [
            rejection(overflow_message(28673, 4096)),
            rejection(overflow_message(28738, 4031)),
            fake_response(),
        ]
    )

    backend.complete(tools=[], max_tokens=4096)

    caps = [request["max_tokens"] for request in sent]
    assert caps == sorted(caps, reverse=True)
    assert len(set(caps)) == len(caps)


def test_different_adaptations_follow_one_another():
    """A forced tool call the server cannot read, then a reply that does not fit."""
    backend, sent = make_backend(
        [
            rejection(UNPARSEABLE_TOOL_CALL),
            rejection(overflow_message(28673, 4096)),
            fake_response(),
        ]
    )

    result = backend.complete([TOOL], 4096, force_tool_use=True)

    assert result.text == "done"
    assert [request["tool_choice"] for request in sent] == ["required", "auto", "auto"]
    assert sent[2]["max_tokens"] == 2048


# -- the bound holds ---------------------------------------------------------


def test_an_endpoint_that_always_rejects_stops_and_reports():
    rejections = [rejection(overflow_message(28673 + i, 4096 - i)) for i in range(MAX_REJECTION_ADAPTATIONS + 1)]
    backend, sent = make_backend(rejections)

    with pytest.raises(EndpointError):
        backend.complete(tools=[], max_tokens=4096)

    assert len(sent) == MAX_REJECTION_ADAPTATIONS + 1, "the bound must cap the attempts"


def test_a_rejection_that_cannot_be_adapted_is_reported_at_once():
    """No point sending the same request again when nothing was changed."""
    backend, sent = make_backend([rejection("Something else went wrong entirely.")])

    with pytest.raises(EndpointError):
        backend.complete(tools=[], max_tokens=4096)

    assert len(sent) == 1


def test_a_request_that_succeeds_is_sent_once():
    backend, sent = make_backend([fake_response()])

    assert backend.complete(tools=[], max_tokens=4096).text == "done"
    assert len(sent) == 1


def adaptable_rejections(count: int) -> list[openai.BadRequestError]:
    """Overflow rejections that can always be adapted: the cap never nears the floor."""
    return [rejection(overflow_message(1 + i, 1_000_000, 1_000_000)) for i in range(count)]


def test_the_attempt_bound_is_exact_when_every_rejection_can_be_adapted(caplog):
    backend, sent = make_backend([*adaptable_rejections(MAX_REJECTION_ADAPTATIONS + 2), fake_response()])

    with caplog.at_level("INFO"), pytest.raises(EndpointError):
        backend.complete(tools=[], max_tokens=1_000_000)

    assert len(sent) == MAX_REJECTION_ADAPTATIONS + 1
    adaptations = [r for r in caplog.records if "Asking for" in r.getMessage()]
    assert len(adaptations) == MAX_REJECTION_ADAPTATIONS, "no adaptation for a request that is never sent"


def test_a_success_on_the_last_allowed_attempt_is_returned():
    backend, sent = make_backend([*adaptable_rejections(MAX_REJECTION_ADAPTATIONS), fake_response()])

    assert backend.complete(tools=[], max_tokens=1_000_000).text == "done"
    assert len(sent) == MAX_REJECTION_ADAPTATIONS + 1


# -- the reported error is the last one, not the first -----------------------


def test_the_reported_error_is_the_final_rejection():
    """The first rejection's numbers are stale by the time the turn gives up."""
    rejections = [rejection(overflow_message(28673 + i, 4096 - i)) for i in range(MAX_REJECTION_ADAPTATIONS + 1)]
    backend, _ = make_backend(rejections)

    with pytest.raises(EndpointError) as caught:
        backend.complete(tools=[], max_tokens=4096)

    assert str(28673 + MAX_REJECTION_ADAPTATIONS) in str(caught.value)
