# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Tool calls written as text with a bracket slip.

Llama 3.3 wrote ``score_molecules`` calls as text in a staging session, and
each one had one bracket wrong, near the long protein sequence it copied
into the call.  Only closers are repaired: a closer that does not match is
dropped, and missing closers are added at the end.  The texts below are the
replies exactly as the endpoint returned them.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from reinvent4_agent.agent import MALFORMED_TOOL_CALL_PROMPT, Agent
from reinvent4_agent.backends.openai_backend import (
    OpenAIBackend,
    _recover_text_tool_calls,
    _repair_brackets,
)

BRD4_DANRE_SEQUENCE = (
    "MGDGLDAVQMSGSSSSQGQPSSQAPSSFNPNPPETSNPTRPKRQTNQLQYLLKVVLKSLWKHQFAWPFHAPVDAVKLNLPDYYKIIKNPMDMGTIK"
    "KRLESAFYTSAQECIQDFNTMFTNCYIYNKPGDDIVLMAEALEKVFLTKISEMPQQEVEISTTAGKGRGRGRRDPDMNMKVGPVLEPLTASPQTRG"
    "LSNLTPGPQTRGPPQGPPTLPPQPIVQIQALPPRVPPSLPTIPLHAPQLGPPFSLGPTDCNPPAPIITAVPPPTQTALPPVHIQQSAAPPILQTPI"
    "SIPNKRKSQKRKADTTTPTANDQLNESSPAESKSGKTLPRRDNTRPSKLPKKEAPDSQHHWTAAPGTPSPKQQEQLRYCSGIVKDMFAKKHAAYAW"
    "PFYKPVDVDTLGLHDYHDIIKHPMDLSTIKDKLETRQYREAQEFAADVRLMFSNCYKYNPPDHEVVAMARKLQDVFEMRFAKMPDEPEEMLAPAPA"
    "PVLHPAPVKTQPVMATASSSDTSSDSSSESESSTDDSEEERAQRLAELQEQLKAVHEQLAALSQPQASKPKKKEKEKKEKKKDKHKKKAGVMPALE"
    "EILEPPPALKPQGKPKNKDPLPKKSKKLSKKEGGKSNRSMAPPGAAPPTLQPVPGLDTEEDLGLTGGAAMAGMAAGEKCKPMSYEEKRQLSLDINK"
    "LPGDKLGRVVHIIQSREPSLKNSNPDEIEIDFETLKPSTLRELERYVSSCLRKKKKPAVPEKSMEAISAVKTKGTSSDSGSSSESSSSESEDSETG"
    "MASKPKKRGRGEGKKAHHQTTAPGMPLPQVPLQPQTPALQPSIQLKQQQPQHPSPAAYMPPPVTALEPSQLLENPFDPLAHFMHLPHHANDSSSPA"
    "PPHLNAHPPGGPVSPETHPFLNQHPILPSPALHNALPQQPSRPSNRAAPLPPKPLQQSTSQQQPPPQQTLVPPQQLQPQQQQPAPPQQQHLPHHPL"
    "HAPQQMRPRPLSPPTLTPQGLLSSQPPQMLLEDDEEPVPSMSLPMYLQHLQPNRLQATPTSLMQSLQSRPQPPGQPSLLQSVQVQSHLPPPQLPVQ"
    "TQVQPQQPAPHQPSPQLSQHQARHMQQLGFPQGPLQTAQTQPGQHKVSMPSTKAQQIIQQQQATQHHSPRQHKADSYNSAHLRDNPSPLMMHSPQI"
    "PQYSLVHQSPSQDKKEPQRGPSALGGIKEEKLPPSPVMRGEPFSPAMRPESHKHPDSKPTMPGHSQQRADMKPLEMSRPVIRSSEQSGPPPSMQDK"
    "EKFKQEPKTPSAPKKVQDVKFKNMGSWASLAQKSSTTPSSGLKSSSDSFEQFRRAAREKEEREKALKAQVEQAEKDRLRKEQEKLRGRDEEDSIEP"
    "PRRPLEEPRRRQEPQQVQPPPQQHQTQAQAQTLNPAQSPSASQPTQAPPQSPASSQSALDQQREMARRREQERRRREAMAATIDMNFQSDLMAIFE"
    "ENLF"
)

MSG_1 = (
    '{"type": "function", "name": "score_molecules", "parameters": {"smiles": {"type": "array", "valu'
    'e": ["CCOC(=O)c1ccc(cc1)Nc2ncnc3c2ccc(c3)C(=O)NOc2ccc(cc2)C(=O)N"]}, "ttp": {"type": "object", "'
    'value": {"target": {"protein_sequence": {"function_name": "fetch_target_info", "args": ["BRD4"]}'
    ', "structure_path": null, "structure_chain": null, "pdb_id": null, "msa_path": null, "templates"'
    ': null, "protein_pdb_path": null}, "scoring": {"aggregation": "geometric_mean", "objectives": [{'
    '"name": "Boltz affinity", "type": "external", "service": "boltz", "service_params": {"affinity_m'
    'ode": "pred_value"}, "weight": 1.0}]}}}}'
)

MSG_7 = (
    (
        '{"name": "score_molecules", "parameters": {"smiles": {"type": "array", "value": ["CC1=C(SC2=C1C('
        '=N[C@H](C3=NN=C(N32)C)CC(=O)OC(C)(C)C)C4=CC=C(C=C4)Cl)C"]}, "ttp": {"type": "object", "value": {'
        '"target": {"protein_sequence": "'
    )
    + BRD4_DANRE_SEQUENCE
    + (
        '"], "structure_path": null, "structure_chain": null, "pdb_id": null, "msa_path": null, "template'
        's": null, "protein_pdb_path": null}, "scoring": {"aggregation": "geometric_mean", "objectives": '
        '[{"name": "Boltz affinity", "type": "external", "service": "boltz", "service_params": {"affinity'
        '_mode": "pred_value"}, "weight": 1.0}]}}}}'
    )
)

MSG_9 = (
    (
        '{"type": "function", "name": "score_molecules", "parameters": {"smiles": {"type": "array", "valu'
        'e": ["CC1=C(SC2=C1C(=N[C@H](C3=NN=C(N32)C)CC(=O)OC(C)(C)C)C4=CC=C(C=C4)Cl)C"]}, "ttp": {"type": '
        '"object", "value": {"target": {"protein_sequence": "'
    )
    + BRD4_DANRE_SEQUENCE
    + (
        '"]}, "structure_path": null, "structure_chain": null, "pdb_id": null, "msa_path": null, "templat'
        'es": null, "protein_pdb_path": null}, "scoring": {"aggregation": "geometric_mean", "objectives":'
        ' [{"name": "Boltz affinity", "type": "external", "service": "boltz", "service_params": {"affinit'
        'y_mode": "pred_value"}, "weight": 1.0}]}}}}'
    )
)


class _Message:
    def __init__(self, content: str | None) -> None:
        self.role = "assistant"
        self.content = content
        self.tool_calls = None


class _Choice:
    def __init__(self, message: _Message, finish_reason: str) -> None:
        self.message = message
        self.finish_reason = finish_reason


class _Usage:
    prompt_tokens = 100
    completion_tokens = 20
    completion_tokens_details = None


class _Response:
    def __init__(self, content: str, finish_reason: str = "stop") -> None:
        self.choices = [_Choice(_Message(content), finish_reason)]
        self.usage = _Usage()


class _MCP:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def list_tools(self) -> list[dict[str, Any]]:
        return [{"name": "score_molecules", "description": "", "input_schema": {"type": "object"}}]

    def resolve_tool_name(self, name: str) -> str | None:
        return name

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> str:
        self.calls.append((name, arguments))
        return '{"scores": [0.5]}'


def _backend(replies: list[tuple[str, str]]) -> tuple[OpenAIBackend, list[dict[str, Any]]]:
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
        return _Response(*queue.pop(0))

    backend._request = request  # type: ignore[method-assign]
    return backend, sent


def test_the_staging_texts_are_not_valid_json() -> None:
    assert (len(MSG_1), len(MSG_7), len(MSG_9)) == (616, 1998, 2019)
    for text in (MSG_1, MSG_7, MSG_9):
        try:
            json.loads(text)
        except json.JSONDecodeError:
            continue
        raise AssertionError("expected a JSON error")


def test_a_missing_closing_brace_is_added() -> None:
    """Message 1: ten opening braces and nine closing ones."""
    calls, text = _recover_text_tool_calls(MSG_1)

    assert text is None
    assert [call.name for call in calls] == ["score_molecules"]
    assert calls[0].arguments == json.loads(MSG_1 + "}")["parameters"]


def test_a_stray_bracket_after_the_sequence_is_dropped() -> None:
    """Message 7: ``"]`` after the sequence, and the outer brace missing."""
    calls, _ = _recover_text_tool_calls(MSG_7)

    assert [call.name for call in calls] == ["score_molecules"]
    expected = json.loads(MSG_7.replace(BRD4_DANRE_SEQUENCE + '"]', BRD4_DANRE_SEQUENCE + '"') + "}")
    assert calls[0].arguments == expected["parameters"]
    target = calls[0].arguments["ttp"]["value"]["target"]
    assert target["protein_sequence"] == BRD4_DANRE_SEQUENCE
    assert target["structure_path"] is None


def test_a_slip_that_closes_an_object_early_parses_with_keys_at_the_wrong_level() -> None:
    """
    Message 9: ``"]}`` after the sequence.  The stray ``]`` is dropped, but
    the ``}`` that follows matches and closes ``target`` too early; the
    braces then balance.  A scan of closers cannot see that, so the call
    parses with the target fields one level up and ``scoring`` beside the
    envelope.  The tool still reads the intended TTP: the server merges
    keys beside an envelope ``value`` into it, and the target fields left
    at the top level are all null, so they are dropped.
    """
    calls, _ = _recover_text_tool_calls(MSG_9)

    assert [call.name for call in calls] == ["score_molecules"]
    ttp = calls[0].arguments["ttp"]
    assert set(ttp) == {"type", "value", "scoring"}
    assert ttp["value"]["target"] == {"protein_sequence": BRD4_DANRE_SEQUENCE}
    assert "structure_path" in ttp["value"]


def test_the_repair_is_logged(caplog) -> None:
    with caplog.at_level(logging.WARNING, logger="reinvent4_agent.backends.openai_backend"):
        _recover_text_tool_calls(MSG_7)

    assert any(
        "Repaired the brackets" in r.getMessage() and "score_molecules" in r.getMessage() for r in caplog.records
    )


def test_only_closers_are_repaired() -> None:
    assert _repair_brackets('{"name": "a", "parameters": {"x": "]}"}}') is None
    assert _repair_brackets('{"name": "a", "parameters": {"x": 1}') == '{"name": "a", "parameters": {"x": 1}}'
    assert _repair_brackets('{"name": "a", "parameters": {"x": [1}}') == '{"name": "a", "parameters": {"x": [1]}}'
    # An unclosed string, a missing comma or text after the call stay refused.
    assert _repair_brackets('{"name": "a", "parameters": {"x": "abc}') is None
    assert _recover_text_tool_calls('{"name": "a" "parameters": {"x": 1}')[0] == []
    assert _repair_brackets('{"name": "a", "parameters": {}}} and more') is None


def test_a_hermes_block_with_a_missing_brace_is_read() -> None:
    content = '<tool_call>\n{"name": "list_ttps", "arguments": {"limit": 2}\n</tool_call>'

    calls, _ = _recover_text_tool_calls(content)

    assert [(call.name, call.arguments) for call in calls] == [("list_ttps", {"limit": 2})]


def test_a_reply_cut_at_the_token_cap_is_not_repaired() -> None:
    backend, _ = _backend([(MSG_7, "length")])

    result = backend.complete([], 4096)

    assert result.tool_calls == []
    assert result.malformed_tool_call


def test_the_agent_runs_the_repaired_call_without_asking_again() -> None:
    backend, sent = _backend([(MSG_7, "stop"), ("Scored.", "stop")])
    mcp = _MCP()

    answer = asyncio.run(Agent(mcp, backend).chat("Cofold JQ1 with BRD4 bromodomain 1 using Boltz-2."))

    assert answer == "Scored."
    assert len(sent) == 2
    assert [name for name, _ in mcp.calls] == ["score_molecules"]
    assert mcp.calls[0][1]["ttp"]["value"]["target"]["protein_sequence"] == BRD4_DANRE_SEQUENCE
    assert [m["role"] for m in sent[1]["messages"]] == ["system", "user", "assistant", "tool"]


#: A run_optimization call with an inline TTP, as a model writes it as text.
RUN_OPTIMIZATION_CALL = (
    '{"name":"run_optimization","arguments":{"ttp":{"id":"t","name":"t","target":{"structure_path":"/x.pdb"},'
    '"scoring":{"objectives":[{"name":"QED","type":"native","component":"QED",'
    '"transform":{"type":"sigmoid","low":0.2,"high":0.9,"k":0.5},"weight":3.0}]}}}}'
)

#: The same call without the ``}`` that closes ``transform``.  The repair
#: closes it at the end of the objective, so ``weight`` lands in ``transform``.
RUN_OPTIMIZATION_SLIP = RUN_OPTIMIZATION_CALL.replace("0.5},", "0.5,")


class _Events:
    def __init__(self) -> None:
        self.seen: list[tuple[str, Any]] = []

    def on_thinking(self, text: str) -> None:
        self.seen.append(("thinking", text))

    def on_tool_call(self, name: str, arguments: dict[str, Any]) -> None:
        self.seen.append(("tool_call", (name, arguments)))

    def on_tool_result(self, name: str, result: str, is_error: bool) -> None:
        self.seen.append(("tool_result", (name, result)))

    def on_error(self, message: str) -> None:
        self.seen.append(("error", message))

    def on_notice(self, message: str) -> None:
        self.seen.append(("notice", message))

    def on_monitor_alert(self, alert: dict[str, Any]) -> None:
        self.seen.append(("monitor_alert", alert))

    def on_monitor_response(self, text: str) -> None:
        self.seen.append(("monitor_response", text))


def test_a_repair_would_move_a_key_into_the_wrong_object() -> None:
    assert _repair_brackets(RUN_OPTIMIZATION_SLIP) is not None
    objective = json.loads(_repair_brackets(RUN_OPTIMIZATION_SLIP) or "")["arguments"]["ttp"]["scoring"]["objectives"][
        0
    ]
    assert "weight" not in objective
    assert objective["transform"]["weight"] == 3.0


def test_a_repaired_call_to_a_tool_that_changes_something_is_not_read() -> None:
    assert _recover_text_tool_calls(RUN_OPTIMIZATION_CALL)[0][0].name == "run_optimization"

    calls, text = _recover_text_tool_calls(RUN_OPTIMIZATION_SLIP)

    assert calls == []
    assert text == RUN_OPTIMIZATION_SLIP


def test_a_repaired_call_to_an_unknown_tool_is_not_read() -> None:
    assert _recover_text_tool_calls('{"name": "new_tool", "arguments": {"x": 1}')[0] == []


def test_a_repaired_hermes_call_to_a_tool_that_changes_something_is_not_read() -> None:
    content = (
        '<tool_call>\n{"name": "list_ttps", "arguments": {}}\n</tool_call>\n'
        '<tool_call>\n{"name": "delete_ttp", "arguments": {"ttp_id": "a"}\n</tool_call>'
    )

    assert _recover_text_tool_calls(content) == ([], content)


def test_a_repaired_score_molecules_call_with_the_same_slip_is_read() -> None:
    slip = RUN_OPTIMIZATION_SLIP.replace("run_optimization", "score_molecules")

    calls, _ = _recover_text_tool_calls(slip)

    assert [call.name for call in calls] == ["score_molecules"]


def test_the_agent_asks_again_for_a_repaired_run_optimization_call() -> None:
    backend, sent = _backend([(RUN_OPTIMIZATION_SLIP, "stop"), ("Sent again.", "stop")])
    mcp = _MCP()
    events = _Events()

    answer = asyncio.run(Agent(mcp, backend, event_handler=events).chat("Optimise for QED."))

    assert answer == "Sent again."
    assert mcp.calls == []
    assert len(sent) == 2
    retry = sent[1]["messages"][-1]
    assert retry["role"] == "user"
    assert retry["content"].startswith(MALFORMED_TOOL_CALL_PROMPT.partition("{error}")[0])
    assert not any(
        RUN_OPTIMIZATION_SLIP in str(payload) or "run_optimization" in str(payload) for _, payload in events.seen
    )


def test_a_repair_that_closes_the_outermost_bracket_early_is_refused() -> None:
    content = '{"name": "list_ttps", "arguments": {"a": 1}]}}, "b": 2}'

    assert _repair_brackets(content) is None
    assert _recover_text_tool_calls(content) == ([], content)


def test_a_hermes_block_cut_at_the_token_cap_is_not_repaired() -> None:
    content = '<tool_call>\n{"name": "list_ttps", "arguments": {"limit": 2}\n</tool_call>'

    assert _recover_text_tool_calls(content, truncated=True) == ([], content)
