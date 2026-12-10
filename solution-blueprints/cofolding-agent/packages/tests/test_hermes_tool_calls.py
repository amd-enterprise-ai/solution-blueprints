# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Tests for reading a tool call a Hermes-template model left in message text.

Qwen3 writes a tool call as a JSON object between ``<tool_call>`` tags. vLLM's
``hermes`` parser normally converts that into a structured call. When it does
not, the block arrives as ordinary message text, the agent has nothing to run,
and it reads the text as the final answer and ends the turn. The user then
sees the markup instead of the work, although the call is complete.

Run from ``packages/``::

    python -m pytest tests/test_hermes_tool_calls.py
"""

from __future__ import annotations

import json

from reinvent4_agent.backends.openai_backend import (
    _has_text_tool_call,
    _recover_text_tool_calls,
)


def hermes(name: str, arguments: dict, *, closed: bool = True, prose: str = "") -> str:
    """A reply in the shape the model actually produced."""
    body = json.dumps({"name": name, "arguments": arguments})
    block = f"<tool_call>\n{body}\n</tool_call>" if closed else f"<tool_call>\n{body}"
    return f"{prose}\n\n{block}"


def test_a_tool_call_left_in_text_is_read_and_run():
    content = hermes("create_ttp", {"ttp": {"id": "brd4-lead-opt"}})

    calls, text = _recover_text_tool_calls(content)

    assert [call.name for call in calls] == ["create_ttp"]
    assert calls[0].arguments == {"ttp": {"id": "brd4-lead-opt"}}
    assert text is None


def test_prose_around_the_call_is_kept():
    """The model often explains itself before calling. That is worth showing."""
    content = hermes("fetch_target_info", {"query": "BRD4 human"}, prose="Looking up the target first.")

    calls, text = _recover_text_tool_calls(content)

    assert len(calls) == 1
    assert text == "Looking up the target first."


def test_several_calls_in_one_reply_are_all_read_in_order():
    content = (
        hermes("fetch_target_info", {"query": "BRD4"})
        + "\n"
        + hermes("list_shared_assets", {})
        + "\n"
        + hermes("create_ttp", {"ttp": {"id": "x"}})
    )

    calls, _ = _recover_text_tool_calls(content)

    assert [call.name for call in calls] == [
        "fetch_target_info",
        "list_shared_assets",
        "create_ttp",
    ]


def test_each_recovered_call_gets_its_own_id():
    """Ids must be distinct or the conversation history pairs up wrongly."""
    content = hermes("list_ttps", {}) + "\n" + hermes("list_jobs", {})

    calls, _ = _recover_text_tool_calls(content)

    assert len({call.id for call in calls}) == 2


def test_a_truncated_call_is_left_as_text_rather_than_half_run():
    """
    A block cut off mid-JSON cannot be trusted. Running a call with missing
    arguments would be worse than showing the user what came back.
    """
    content = '<tool_call>\n{"name": "create_ttp", "arguments": {"ttp": {"id": "brd'

    calls, text = _recover_text_tool_calls(content)

    assert calls == []
    assert text == content


def test_a_block_that_is_not_a_tool_call_is_left_alone():
    content = "<tool_call>\nnot json at all\n</tool_call>"

    calls, text = _recover_text_tool_calls(content)

    assert calls == []
    assert text == content


def test_a_complete_call_without_a_close_tag_is_read():
    """The model can stop after the JSON without writing the close tag."""
    content = hermes("create_ttp", {"ttp": {"id": "brd4-lead-opt"}}, closed=False)

    calls, _ = _recover_text_tool_calls(content)

    assert [call.name for call in calls] == ["create_ttp"]
    assert calls[0].arguments == {"ttp": {"id": "brd4-lead-opt"}}


def test_upper_case_tags_are_read():
    content = '<TOOL_CALL>\n{"name": "list_ttps", "arguments": {}}\n</TOOL_CALL>'

    assert _has_text_tool_call(content) is True
    calls, _ = _recover_text_tool_calls(content)

    assert [call.name for call in calls] == ["list_ttps"]


def test_a_bad_block_among_good_ones_is_skipped():
    content = hermes("list_ttps", {}) + "\n<tool_call>\nnot json at all\n</tool_call>\n" + hermes("list_jobs", {})

    calls, _ = _recover_text_tool_calls(content)

    assert [call.name for call in calls] == ["list_ttps", "list_jobs"]


def test_an_ordinary_answer_is_untouched():
    content = "The strongest candidate is the JQ1-like scaffold at -9.4 kcal/mol."

    calls, text = _recover_text_tool_calls(content)

    assert calls == []
    assert text == content


def test_a_mistral_style_call_still_works():
    """The Mistral recovery path still works."""
    content = '[TOOL_CALLS]score_molecules{"smiles": ["CCO"]}'

    calls, _ = _recover_text_tool_calls(content)

    assert [call.name for call in calls] == ["score_molecules"]
    assert calls[0].arguments == {"smiles": ["CCO"]}


# -- the bare JSON layout Llama 3.3 writes ----------------------------------


def bare(name: str, key: str = "parameters", **arguments) -> str:
    """A call in the shape Llama 3.3 writes when the server does not convert it."""
    return json.dumps({"type": "function", "name": name, key: arguments})


def test_a_bare_json_tool_call_is_read_and_run():
    """
    The whole reply is {"type": "function", "name": ..., "parameters": {...}}
    with no marker around it.
    """
    calls, text = _recover_text_tool_calls(bare("score_molecules", smiles=["CCO"]))

    assert [call.name for call in calls] == ["score_molecules"]
    assert calls[0].arguments == {"smiles": ["CCO"]}
    assert text is None


def test_arguments_is_accepted_as_well_as_parameters():
    """The two names mean the same thing here."""
    calls, _ = _recover_text_tool_calls(bare("create_ttp", key="arguments", ttp_id="x"))

    assert [call.name for call in calls] == ["create_ttp"]
    assert calls[0].arguments == {"ttp_id": "x"}


def test_a_list_of_bare_calls_is_read_in_order():
    content = json.dumps(
        [
            {"type": "function", "name": "fetch_target_info", "parameters": {"query": "BRD4"}},
            {"type": "function", "name": "create_ttp", "parameters": {"ttp_id": "x"}},
        ]
    )

    calls, _ = _recover_text_tool_calls(content)

    assert [call.name for call in calls] == ["fetch_target_info", "create_ttp"]


def test_a_truncated_bare_call_is_left_as_text():
    """
    A model that repeats a fragment until the token cap stops mid-argument.
    A call that only half decoded must not be run.
    """
    content = '{"type": "function", "name": "score_molecules", "parameters": {"smiles": "[\\"CCC(=O)NCC'

    calls, text = _recover_text_tool_calls(content)

    assert calls == []
    assert text == content


def test_an_answer_that_merely_contains_json_is_not_run_as_a_call():
    """
    The check has to stay narrow. An answer that quotes a result object also
    opens with a brace, and treating it as a call would invent one.
    """
    content = '{"name": "aspirin", "properties": {"mw": 180.16}}'

    assert _has_text_tool_call(content) is False
    calls, text = _recover_text_tool_calls(content)

    assert calls == []
    assert text == content


def test_only_replies_that_look_like_a_call_are_examined():
    """The check runs on every reply, so it must be cheap and not over-eager."""
    assert _has_text_tool_call('<tool_call>{"name": "x", "arguments": {}}</tool_call>') is True
    assert _has_text_tool_call("[TOOL_CALLS]x{}") is True
    assert _has_text_tool_call(bare("list_ttps")) is True
    assert _has_text_tool_call('{"best_score": 0.87}') is False
    assert _has_text_tool_call('{"parameters": {"a": 1}}') is False
    assert _has_text_tool_call("Here is the affinity you asked for.") is False
    assert _has_text_tool_call("") is False
    assert _has_text_tool_call(None) is False


def test_complete_runs_a_call_left_in_the_text():
    """complete() hands the recovered call to the agent instead of ending the turn."""
    from types import SimpleNamespace

    from reinvent4_agent.backends.openai_backend import OpenAIBackend

    backend = OpenAIBackend(model="Qwen/Qwen3-32B", api_key="dummy", base_url="http://llm/v1", system_prompt="sp")
    message = SimpleNamespace(content=hermes("list_ttps", {}), tool_calls=None, reasoning_content=None)
    response = SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason="stop")],
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=20, completion_tokens_details=None),
    )
    backend._request = lambda kwargs: response

    result = backend.complete([], 1024)

    assert [call.name for call in result.tool_calls] == ["list_ttps"]
    assert result.needs_tool_response is True
