# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Keeping the conversation inside the context window.

In a staging session the second prompt ended with HTTP 400: the prompt
alone was longer than the 32768-token context of the model, and a smaller
reply could not help.  The system prompt and the tool schemas take about
two thirds of that context.  The history below has the roles, tools and
sizes of that session, message by message.  The system prompt is filler
text that keeps the system prompt and the tool schemas at their size of
that time, so later edits of either do not change the test.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import httpx
import openai
import pytest
from reinvent4_agent.agent import MALFORMED_TOOL_CALL_ANSWER, Agent, _with_retry_argument
from reinvent4_agent.backends import EndpointError
from reinvent4_agent.backends.openai_backend import CHARS_PER_TOKEN, OpenAIBackend
from reinvent4_mcp import server

CONTEXT = 32768

#: Characters of the system message and the tool schemas, as JSON, in the
#: staging session.
STAGING_SYSTEM_AND_TOOLS_CHARS = 36998 + 33367

#: The last rejection of the staging session, as the endpoint wrote it.
STAGING_REJECTION = (
    "You passed 32257 input tokens and requested 512 output tokens. However, the model's context "
    "length is only 32768 tokens, resulting in a maximum input length of 32256 tokens. Please reduce "
    "the length of the input prompt. (parameter=input_tokens, value=32257)"
)

FIRST_PROMPT = (
    "Cofold JQ1 with BRD4 bromodomain 1 using Boltz-2. Report the confidence score, the ligand ipTM "
    "and the predicted binding affinity, and show me the predicted structure."
)

SECOND_PROMPT = (
    "Now score JQ1 and these two analogs against the same BRD4 BD1 target with Boltz-2 in one batch, "
    "and rank them by predicted affinity: CC1=C(SC2=C1C(=NC(C3=NN=C(N32)C)CC(=O)OC(C)(C)C)C4=CC=C(C=C4)Cl)C "
    "and CC1=C(SC2=C1C(=NC(C3=NN=C(N32)C)CC(=O)NCC)C4=CC=C(C=C4)Cl)C"
)

#: (role, tool called, characters of the content or of the call's arguments)
#: for each message of the staging history.  1, 7 and 9 are tool calls the
#: model wrote as text that could not be read; 2 and 8 ask for them again.
STAGING_HISTORY = [
    ("user", None, 167),
    ("assistant", None, 616),
    ("user", None, 71),
    ("assistant", "fetch_compound", 15),
    ("tool", None, 478),
    ("assistant", "fetch_target_info", 36),
    ("tool", None, 2905),
    ("assistant", None, 1998),
    ("user", None, 71),
    ("assistant", None, 2019),
    ("user", None, 262),
    ("assistant", "score_molecules", 2059),
    ("tool", None, 484),
    ("assistant", "create_ttp", 1907),
    ("tool", None, 875),
    ("assistant", "score_molecules", 305),
    ("tool", None, 361),
    ("assistant", "list_shared_assets", 2),
    ("tool", None, 12125),
    ("assistant", "profile_interactions", 597),
    ("tool", None, 12125),
]


def _arguments(size: int) -> str:
    """Tool-call arguments of ``size`` characters, long ones with a protein sequence in them."""
    if size < 100:
        return "{}" if size <= 2 else json.dumps({"q": "x" * (size - 9)})
    return json.dumps({"ttp": {"target": {"protein_sequence": "M" * (size - 45)}}})


def staging_history() -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    last_call = ""
    for index, (role, tool, size) in enumerate(STAGING_HISTORY):
        if role == "user":
            text = {0: FIRST_PROMPT, 10: SECOND_PROMPT}.get(index, "u" * size)
            messages.append({"role": "user", "content": text})
        elif role == "assistant" and tool is None:
            messages.append({"role": "assistant", "content": "{" + "a" * (size - 1)})
        elif role == "assistant":
            last_call = f"call{index}"
            function = {"name": tool, "arguments": _arguments(size)}
            messages.append(
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [{"id": last_call, "type": "function", "function": function}],
                }
            )
        else:
            messages.append({"role": "tool", "tool_call_id": last_call, "content": "r" * size})
    assert [len(m.get("content") or m.get("tool_calls")[0]["function"]["arguments"]) for m in messages[1:]] == [
        size for _, _, size in STAGING_HISTORY[1:]
    ]
    return messages


def server_tools() -> list[dict[str, Any]]:
    tools = asyncio.run(server.mcp.list_tools())
    return [{"name": t.name, "description": t.description, "input_schema": t.inputSchema} for t in tools]


def mcp_tools() -> list[dict[str, Any]]:
    """The tools as the agent offers them, with the retry flag it adds."""
    return [_with_retry_argument(t) for t in server_tools()]


def staging_system_prompt() -> str:
    tools = len(json.dumps(OpenAIBackend._convert_tools(mcp_tools())))
    empty = len(json.dumps([{"role": "system", "content": ""}]))
    return "S" * (STAGING_SYSTEM_AND_TOOLS_CHARS - tools - empty)


SYSTEM_PROMPT = staging_system_prompt()


def endpoint_tokens(kwargs: dict[str, Any]) -> float:
    """What the fake endpoint counts for a prompt."""
    return (len(json.dumps(kwargs["messages"])) + len(json.dumps(kwargs.get("tools", [])))) / CHARS_PER_TOKEN


def overflow_rejection(max_tokens: int) -> openai.BadRequestError:
    """vLLM's rejection, which reports the largest prompt the cap allows plus one."""
    message = (
        f"You passed {CONTEXT - max_tokens + 1} input tokens and requested {max_tokens} output tokens. "
        f"However, the model's context length is only {CONTEXT} tokens, resulting in a maximum input "
        f"length of {CONTEXT - max_tokens} tokens. Please reduce the length of the input prompt. "
        f"(parameter=input_tokens, value={CONTEXT - max_tokens + 1})"
    )
    request = httpx.Request("POST", "http://llm-test-bp/v1/chat/completions")
    response = httpx.Response(400, request=request, json={"error": {"message": message}})
    return openai.BadRequestError(message, response=response, body={"error": {"message": message}})


def reply(content: str, prompt_tokens: int = 1) -> SimpleNamespace:
    message = SimpleNamespace(role="assistant", content=content, tool_calls=None, model_extra={})
    return SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason="stop")],
        usage=SimpleNamespace(prompt_tokens=prompt_tokens, completion_tokens=1, completion_tokens_details=None),
    )


def make_backend(*, scale: float = 1.0) -> tuple[OpenAIBackend, list[dict[str, Any]]]:
    """A backend whose endpoint rejects a prompt that does not fit, counting ``scale`` times the estimate."""
    backend = OpenAIBackend(
        model="meta-llama/Llama-3.3-70B-Instruct",
        api_key="dummy",
        base_url="http://llm-test-bp/v1",
        system_prompt=SYSTEM_PROMPT,
    )
    sent: list[dict[str, Any]] = []

    def request(kwargs: dict[str, Any]) -> SimpleNamespace:
        sent.append(json.loads(json.dumps(kwargs)))
        prompt_tokens = endpoint_tokens(kwargs) * scale
        if prompt_tokens + kwargs["max_tokens"] > CONTEXT:
            raise overflow_rejection(kwargs["max_tokens"])
        return reply("JQ1 ranks first.", int(prompt_tokens))

    backend._request = request  # type: ignore[method-assign]
    return backend, sent


def test_the_rejection_has_the_staging_wording() -> None:
    assert str(overflow_rejection(512)) == STAGING_REJECTION


def test_the_staging_prompt_does_not_fit_without_the_history_being_shortened() -> None:
    backend, _ = make_backend()
    backend._messages += staging_history()
    tools = mcp_tools()
    prompt = {"messages": backend._history_messages(), "tools": backend._convert_tools(tools)}

    assert endpoint_tokens(prompt) > CONTEXT - 512


def test_old_tool_results_are_shortened_until_the_prompt_fits() -> None:
    backend, sent = make_backend()
    history = staging_history()
    backend._messages += json.loads(json.dumps(history))

    result = backend.complete(mcp_tools(), 4096)

    assert result.text == "JQ1 ranks first."
    final = sent[-1]
    assert endpoint_tokens(final) + final["max_tokens"] <= CONTEXT
    assert final["max_tokens"] >= 512
    messages = final["messages"]
    assert messages[0] == {"role": "system", "content": SYSTEM_PROMPT}
    assert messages[11] == {"role": "user", "content": SECOND_PROMPT}
    # The last two exchanges are untouched.
    assert messages[18:22] == history[17:21]
    stubs = [m["content"] for m in messages if m["role"] == "tool" and m["content"].startswith("[result of")]
    assert "[result of fetch_target_info omitted to fit the context: 2905 characters]" in stubs
    # The backend keeps the shortened history for the next request.
    assert backend._messages[7]["content"].startswith("[result of fetch_target_info")


def test_long_arguments_of_old_calls_are_shortened_and_stay_json() -> None:
    backend, sent = make_backend()
    history = staging_history()
    backend._messages += json.loads(json.dumps(history))

    backend.complete(mcp_tools(), 4096)

    call = sent[-1]["messages"][12]["tool_calls"][0]["function"]
    assert call["name"] == "score_molecules"
    arguments = json.loads(call["arguments"])
    assert arguments["ttp"]["target"]["protein_sequence"].endswith("characters omitted to fit the context]")
    assert len(call["arguments"]) < 1500


def test_an_endpoint_that_counts_more_than_the_estimate_gets_a_second_pass() -> None:
    """The first pass leaves no room for the difference, so the second one halves the reply."""
    backend, sent = make_backend(scale=1.01)
    backend._messages += staging_history()

    backend.complete(mcp_tools(), 4096)

    final = sent[-1]
    assert endpoint_tokens(final) * 1.01 + final["max_tokens"] <= CONTEXT
    assert final["max_tokens"] >= 512
    assert len(sent) == 1 + 3 + 2


def test_the_count_of_an_earlier_reply_sizes_the_shortened_history() -> None:
    backend, sent = make_backend(scale=1.03)
    tools = mcp_tools()
    backend._messages.append({"role": "user", "content": "hello"})
    backend.complete(tools, 4096)
    backend._messages[1:] = staging_history()

    backend.complete(tools, 4096)

    final = sent[-1]
    assert endpoint_tokens(final) * 1.03 + final["max_tokens"] <= CONTEXT
    assert len(sent) == 2 + 3 + 1


def test_a_prompt_that_cannot_be_shortened_enough_is_reported() -> None:
    backend, sent = make_backend(scale=1.6)
    backend._messages += staging_history()

    with pytest.raises(EndpointError, match="maximum input length"):
        backend.complete(mcp_tools(), 4096)

    assert len(sent) <= 1 + 3 + 2


def rejecting_backend(rejection: Any) -> tuple[OpenAIBackend, list[dict[str, Any]]]:
    """A backend with the staging history whose endpoint answers every request with ``rejection(kwargs)``."""
    backend, sent = make_backend()
    backend._messages += staging_history()

    def request(kwargs: dict[str, Any]) -> SimpleNamespace:
        sent.append(json.loads(json.dumps(kwargs)))
        raise rejection(kwargs)

    backend._request = request  # type: ignore[method-assign]
    return backend, sent


def bad_request(message: str) -> openai.BadRequestError:
    request = httpx.Request("POST", "http://llm-test-bp/v1/chat/completions")
    response = httpx.Response(400, request=request, json={"error": {"message": message}})
    return openai.BadRequestError(message, response=response, body={"error": {"message": message}})


def test_an_unrelated_rejection_does_not_shorten_the_history() -> None:
    backend, sent = rejecting_backend(lambda kwargs: bad_request("Invalid value for 'temperature': 7."))
    history = json.loads(json.dumps(backend._messages))

    with pytest.raises(EndpointError, match="temperature"):
        backend.complete(mcp_tools(), 4096)

    assert len(sent) == 1
    assert backend._messages == history


def _measured_overflow(kwargs: dict[str, Any]) -> openai.BadRequestError:
    """A rejection that measured a 30000-token prompt, so a reply under 2768 tokens fits."""
    cap = kwargs["max_tokens"]
    return bad_request(
        f"You passed 30000 input tokens and requested {cap} output tokens. However, the model's context "
        f"length is only {CONTEXT} tokens, resulting in a maximum input length of {CONTEXT - cap} tokens. "
        f"Please reduce the length of the input prompt. (parameter=input_tokens, value=30000)"
    )


@pytest.mark.parametrize(
    "rejection,caps",
    [
        (lambda kwargs: overflow_rejection(kwargs["max_tokens"]), [8192, 4096, 2048, 1024]),
        (_measured_overflow, [8192, 2704, 1352, 676]),
    ],
    ids=["derived", "measured"],
)
def test_an_overflow_that_a_smaller_reply_fits_only_lowers_the_reply_cap(rejection, caps) -> None:
    backend, sent = rejecting_backend(rejection)
    history = json.loads(json.dumps(backend._messages))

    with pytest.raises(EndpointError):
        backend.complete(mcp_tools(), 8192)

    assert [request["max_tokens"] for request in sent] == caps
    assert all(request["messages"] == sent[0]["messages"] for request in sent)
    assert backend._messages == history


# -- refused tool calls ------------------------------------------------------

#: A tool call written as text that does not decode, whatever its brackets.
REFUSED_CALL = '{"type": "function", "name": "score_molecules", "parameters": {"smiles": "[\\"CCO\\"], "ttp": 1}}'


class _MCP:
    async def list_tools(self) -> list[dict[str, Any]]:
        return [{"name": "fetch_compound", "description": "", "input_schema": {"type": "object"}}]

    def resolve_tool_name(self, name: str) -> str | None:
        return name

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> str:
        return '{"smiles": "CCO"}'


def scripted_backend(replies: list[str]) -> tuple[OpenAIBackend, list[dict[str, Any]]]:
    backend = OpenAIBackend(
        model="meta-llama/Llama-3.3-70B-Instruct", api_key="dummy", base_url="http://x/v1", system_prompt="sp"
    )
    sent: list[dict[str, Any]] = []
    queue = list(replies)

    def request(kwargs: dict[str, Any]) -> SimpleNamespace:
        sent.append(json.loads(json.dumps(kwargs)))
        return reply(queue.pop(0))

    backend._request = request  # type: ignore[method-assign]
    return backend, sent


def _refused_or_retry_prompt(message: dict[str, Any]) -> bool:
    content = message.get("content") or ""
    return content == REFUSED_CALL or content.startswith("Your tool call was not valid JSON")


def test_refused_calls_leave_the_history_once_a_real_call_follows() -> None:
    call = json.dumps({"name": "fetch_compound", "parameters": {"name": "JQ1"}})
    backend, sent = scripted_backend([REFUSED_CALL, call, "Found JQ1.", "Second answer."])
    agent = Agent(_MCP(), backend)

    asyncio.run(agent.chat(FIRST_PROMPT))
    asyncio.run(agent.chat(SECOND_PROMPT))

    assert any(_refused_or_retry_prompt(m) for m in sent[1]["messages"])
    for request in sent[2:]:
        assert not any(_refused_or_retry_prompt(m) for m in request["messages"])
    roles = [m["role"] for m in sent[-1]["messages"]]
    assert roles == ["system", "user", "assistant", "tool", "assistant", "user"]


def test_refused_calls_leave_the_history_when_the_turn_gives_up() -> None:
    backend, sent = scripted_backend([REFUSED_CALL] * 3 + ["Second answer."])
    agent = Agent(_MCP(), backend)

    assert asyncio.run(agent.chat(FIRST_PROMPT)) == MALFORMED_TOOL_CALL_ANSWER
    asyncio.run(agent.chat(SECOND_PROMPT))

    assert sent[-1]["messages"] == [
        {"role": "system", "content": "sp"},
        {"role": "user", "content": FIRST_PROMPT},
        {"role": "assistant", "content": MALFORMED_TOOL_CALL_ANSWER},
        {"role": "user", "content": SECOND_PROMPT},
    ]


# -- refused tool calls of a turn that does not finish -----------------------


def test_refused_calls_leave_the_history_when_the_turn_fails() -> None:
    backend, sent = scripted_backend([])

    def request(kwargs: dict[str, Any]) -> SimpleNamespace:
        sent.append(kwargs)
        if len(sent) == 1:
            return reply(REFUSED_CALL)
        raise EndpointError("The endpoint rejected the request.")

    backend._request = request  # type: ignore[method-assign]
    agent = Agent(_MCP(), backend)

    with pytest.raises(EndpointError):
        asyncio.run(agent.chat(FIRST_PROMPT))

    assert backend._messages == [
        {"role": "system", "content": "sp"},
        {"role": "user", "content": FIRST_PROMPT},
    ]


def test_refused_calls_of_a_stopped_turn_leave_the_history_before_the_next_turn() -> None:
    import contextlib
    import threading

    backend = OpenAIBackend(
        model="meta-llama/Llama-3.3-70B-Instruct", api_key="dummy", base_url="http://x/v1", system_prompt="sp"
    )
    sent: list[dict[str, Any]] = []
    replies = [REFUSED_CALL, "Late answer.", "Second answer."]
    asked_again = threading.Event()
    release = threading.Event()

    def request(kwargs: dict[str, Any]) -> SimpleNamespace:
        sent.append(json.loads(json.dumps(kwargs)))
        if len(sent) == 2:
            asked_again.set()
            release.wait(5)
        return reply(replies.pop(0))

    backend._request = request  # type: ignore[method-assign]
    agent = Agent(_MCP(), backend)

    async def stop_then_chat() -> str:
        turn = asyncio.create_task(agent.chat(FIRST_PROMPT))
        await asyncio.to_thread(asked_again.wait, 5)
        turn.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await turn
        release.set()
        return await agent.chat(SECOND_PROMPT)

    assert asyncio.run(stop_then_chat()) == "Second answer."

    assert any(_refused_or_retry_prompt(m) for m in sent[1]["messages"])
    assert not any(_refused_or_retry_prompt(m) for m in sent[-1]["messages"])
