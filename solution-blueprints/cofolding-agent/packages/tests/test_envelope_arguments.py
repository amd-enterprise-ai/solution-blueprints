# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Schema envelopes on tool arguments of every type.

Llama 3.3 sent tool arguments wrapped in the schema it was given, as
``{"type": "string", "value": "brd4-bd1-lead-opt"}`` for a plain string.
Every tool argument now accepts such an envelope.  The calls below are the
arguments of a staging session exactly as the model sent them, run through
FastMCP's own call path.  Where the model closed an object ``value`` too
early, the keys beside it are merged into it.

Run from ``packages/``::

    python -m pytest tests/test_envelope_arguments.py
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from mcp.server.fastmcp.exceptions import ToolError
from reinvent4_mcp import server
from reinvent4_mcp.tools import ttp as ttp_tools
from reinvent4_mcp.ttp.schema import TTP
from reinvent4_mcp.ttp.store import TTPStore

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

ARGS_11 = (
    (
        '{"smiles": ["CC1=C(SC2=C1C(=N[C@H](C3=NN=C(N32)C)CC(=O)OC(C)(C)C)C4=CC=C(C=C4)Cl)C", "CC1=C(SC2='
        'C1C(=NC(C3=NN=C(N32)C)CC(=O)OC(C)(C)C)C4=CC=C(C=C4)Cl)C", "CC1=C(SC2=C1C(=NC(C3=NN=C(N32)C)CC(=O'
        ')NCC)C4=CC=C(C=C4)Cl)C"], "ttp": {"type": "object", "value": {"target": {"protein_sequence": "'
    )
    + BRD4_DANRE_SEQUENCE
    + (
        '"}, "structure_path": null, "structure_chain": null, "pdb_id": null, "msa_path": null, "template'
        's": null, "protein_pdb_path": null}, "scoring": {"aggregation": "geometric_mean", "objectives": '
        '[{"name": "Boltz affinity", "type": "external", "service": "boltz", "service_params": {"affinity'
        '_mode": "pred_value"}, "weight": 1.0}]}}}'
    )
)

ARGS_13 = (
    (
        '{"ttp": {"type": "object", "value": {"id": "brd4-bd1-lead-opt", "name": "BRD4 BD1 lead optimizat'
        'ion", "target": {"protein_sequence": "'
    )
    + BRD4_DANRE_SEQUENCE
    + (
        '"}, "structure_path": null, "structure_chain": null, "pdb_id": null, "msa_path": null, "template'
        's": null, "protein_pdb_path": null}, "scoring": {"aggregation": "geometric_mean", "objectives": '
        '[{"name": "Boltz affinity", "type": "external", "service": "boltz", "service_params": {"affinity'
        '_mode": "pred_value"}, "weight": 1.0}]}}}'
    )
)

#: Message 9: the same call written as text, with one ``]`` too many.
CONTENT_9 = (
    (
        '{"type": "function", "name": "score_molecules", "parameters": {"smiles": {"type": "array", "value": ["'
        'CC1=C(SC2=C1C(=N[C@H](C3=NN=C(N32)C)CC(=O)OC(C)(C)C)C4=CC=C(C=C4)Cl)C"]}, "ttp": {"type": "object", '
        '"value": {"target": {"protein_sequence": "'
    )
    + BRD4_DANRE_SEQUENCE
    + (
        '"]}, "structure_path": null, "structure_chain": null, "pdb_id": null, "msa_path": null, "templates"'
        ': null, "protein_pdb_path": null}, "scoring": {"aggregation": "geometric_mean", "objectives": [{"nam'
        'e": "Boltz affinity", "type": "external", "service": "boltz", "service_params": {"affinity_mode": "p'
        'red_value"}, "weight": 1.0}]}}}}'
    )
)

ARGS_15 = (
    '{"smiles": {"type": "array", "value": ["CC1=C(SC2=C1C(=N[C@H](C3=NN=C(N32)C)CC(=O)OC(C)(C)C)C4=C'
    'C=C(C=C4)Cl)C", "CC1=C(SC2=C1C(=NC(C3=NN=C(N32)C)CC(=O)OC(C)(C)C)C4=CC=C(C=C4)Cl)C", "CC1=C(SC2='
    'C1C(=NC(C3=NN=C(N32)C)CC(=O)NCC)C4=CC=C(C=C4)Cl)C"]}, "ttp_id": {"type": "string", "value": "brd'
    '4-bd1-lead-opt"}}'
)


def _validate(tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Return the arguments as the tool function receives them."""
    meta = server.mcp._tool_manager.get_tool(tool).fn_metadata
    return meta.arg_model.model_validate(meta.pre_parse_json(arguments)).model_dump_one_level()


@pytest.fixture
def received(monkeypatch) -> list[tuple[str, tuple[Any, ...], dict[str, Any]]]:
    """Replaces the implementations of the TTP and scoring tools with recorders."""
    from reinvent4_mcp.tools import scoring, ttp

    calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    def recorder(name: str):
        def record(*args: Any, **kwargs: Any) -> dict[str, Any]:
            calls.append((name, args, kwargs))
            return {"ok": True}

        return record

    monkeypatch.setattr(scoring, "score_molecules", recorder("score_molecules"))
    monkeypatch.setattr(ttp, "create_ttp", recorder("create_ttp"))
    monkeypatch.setattr(ttp, "update_ttp", recorder("update_ttp"))
    return calls


@pytest.fixture
def store(monkeypatch, tmp_path) -> TTPStore:
    """An empty TTP store in a temporary directory."""
    store = TTPStore(tmp_path / "ttps")
    monkeypatch.setattr(ttp_tools, "_get_store", lambda: store)
    return store


def _call(tool: str, arguments: dict[str, Any]) -> Any:
    return asyncio.run(server.mcp.call_tool(tool, arguments))


def test_a_wrapped_ttp_id_reaches_the_tool(received) -> None:
    """Message 15: ``ttp_id`` and ``smiles`` both wrapped."""
    _call("score_molecules", json.loads(ARGS_15))

    [(name, args, kwargs)] = received
    assert name == "score_molecules"
    assert kwargs["ttp_id"] == "brd4-bd1-lead-opt"
    assert len(args[0]) == 3 and all(isinstance(s, str) for s in args[0])


def _assert_brd4_ttp(ttp_data: dict[str, Any]) -> TTP:
    """Validate a TTP the way the tools do, and check where its parts are."""
    resolved = ttp_tools.resolve_ttp(ttp_data=ttp_data)
    assert isinstance(resolved, TTP), resolved
    assert resolved.target is not None
    assert resolved.target.protein_sequence == BRD4_DANRE_SEQUENCE
    [objective] = resolved.scoring.objectives
    assert (objective.service, objective.service_params) == ("boltz", {"affinity_mode": "pred_value"})
    return resolved


def test_an_inline_ttp_closed_early_reaches_score_molecules(received) -> None:
    """
    Message 11: the model closed ``value`` early, so ``scoring`` is beside
    it, and closed ``target`` early, so the null target fields are beside
    ``target``.  ``scoring`` is merged into the TTP and the null fields are
    removed.
    """
    _call("score_molecules", json.loads(ARGS_11))

    [(name, args, kwargs)] = received
    assert name == "score_molecules"
    assert len(args[0]) == 3
    assert sorted(kwargs["ttp"]) == [
        "msa_path",
        "pdb_id",
        "protein_pdb_path",
        "scoring",
        "structure_chain",
        "structure_path",
        "target",
        "templates",
    ]
    _assert_brd4_ttp(kwargs["ttp"])


def test_a_ttp_closed_early_is_created(store) -> None:
    """Message 13: the same TTP, with ``id`` and ``name``, given to create_ttp."""
    result = json.loads(_call("create_ttp", json.loads(ARGS_13))[0][0].text)

    assert result["status"] == "created", result
    stored = store.get("brd4-bd1-lead-opt")
    assert stored.name == "BRD4 BD1 lead optimization"
    assert stored.target.protein_sequence == BRD4_DANRE_SEQUENCE
    assert stored.scoring.objectives[0].service == "boltz"


def test_a_ttp_closed_early_in_a_text_tool_call_reaches_score_molecules(received) -> None:
    """Message 9: the call as text; the agent repairs its brackets first."""
    from reinvent4_agent.backends.openai_backend import _recover_text_tool_calls

    [call], _ = _recover_text_tool_calls(CONTENT_9)
    _call(call.name, call.arguments)

    [(name, args, kwargs)] = received
    assert name == "score_molecules"
    assert len(args[0]) == 1
    _assert_brd4_ttp(kwargs["ttp"])


def test_a_key_beside_value_that_differs_from_the_key_in_it_is_explained(received) -> None:
    ttp = {"type": "object", "value": {"id": "brd4", "name": "BRD4"}, "name": "BRD4 BD1"}

    with pytest.raises(ToolError) as caught:
        _call("create_ttp", {"ttp": ttp})

    message = str(caught.value)
    assert "['name'] are beside" in message
    assert "Extra inputs are not permitted" not in message
    assert received == []


def test_a_key_beside_value_that_equals_the_key_in_it_is_merged(received) -> None:
    ttp = {"type": "object", "value": {"id": "brd4", "name": "BRD4"}, "name": "BRD4", "scoring": {}}

    _call("create_ttp", {"ttp": ttp})

    [(_, args, _)] = received
    assert args[0] == {"id": "brd4", "name": "BRD4", "scoring": {}}


def test_a_list_with_keys_beside_value_is_explained(received) -> None:
    smiles = {"type": "array", "value": ["CCO"], "ttp_id": "brd4"}

    with pytest.raises(ToolError) as caught:
        _call("score_molecules", {"smiles": smiles})

    assert "['ttp_id'] are beside" in str(caught.value)
    assert received == []


@pytest.mark.parametrize("value", ["brd4", 3, None])
def test_a_value_that_is_not_an_object_is_not_merged(value) -> None:
    ttp = {"type": "object", "value": value, "scoring": {}}

    assert _validate("create_ttp", {"ttp": ttp})["ttp"] == ttp


def test_the_same_ttp_in_an_exact_envelope_reaches_the_tool(received) -> None:
    ttp = json.loads(ARGS_13)["ttp"]
    value = {**ttp["value"], "scoring": ttp["scoring"]}

    _call("create_ttp", {"ttp": {"type": "object", "value": value}})

    [(name, args, _)] = received
    assert name == "create_ttp"
    assert args[0] == value


def test_a_target_field_with_a_value_beside_target_is_explained() -> None:
    ttp = {**json.loads(ARGS_13)["ttp"]["value"], "scoring": {"objectives": []}, "pdb_id": "1XYZ"}

    result = ttp_tools.resolve_ttp(ttp_data=ttp)

    assert "['pdb_id'] are fields of the target" in result["error"]
    assert 'inside "target"' in result["error"]


def test_a_null_key_that_is_not_a_target_field_is_refused() -> None:
    ttp = {**json.loads(ARGS_13)["ttp"]["value"], "scoring": {"objectives": []}, "colour": None}

    result = ttp_tools.resolve_ttp(ttp_data=ttp)

    assert "colour" in result["error"]
    assert "Extra inputs are not permitted" in result["error"]


def test_wrapped_updates_and_ttp_id_reach_update_ttp(received) -> None:
    _call(
        "update_ttp",
        {
            "ttp_id": {"type": "string", "value": "brd4-bd1-lead-opt"},
            "updates": '{"type": "object", "value": {"name": "BRD4 BD1"}}',
        },
    )

    [(name, args, _)] = received
    assert (name, args) == ("update_ttp", ("brd4-bd1-lead-opt", {"name": "BRD4 BD1"}))


#: Plain arguments of each JSON type, with a value of that type.
PLAIN_ARGUMENTS = [
    ("fetch_target_info", "query", "string", "BRD4 human", {}),
    ("get_ttp", "ttp_id", "string", "brd4-bd1-lead-opt", {}),
    ("get_ttp", "version", "integer", 2, {"ttp_id": "brd4"}),
    ("run_optimization", "max_steps", "integer", 50, {}),
    ("run_optimization", "learning_rate", "number", 0.0001, {}),
    ("run_transfer_learning", "standardize_smiles", "boolean", False, {"smiles": ["CCO"]}),
]


@pytest.mark.parametrize("tool,name,kind,value,other", PLAIN_ARGUMENTS)
def test_a_plain_argument_is_unwrapped(tool, name, kind, value, other) -> None:
    assert _validate(tool, {**other, name: {"type": kind, "value": value}})[name] == value


@pytest.mark.parametrize("tool,name,kind,value,other", PLAIN_ARGUMENTS)
def test_a_plain_argument_is_unwrapped_from_a_json_string(tool, name, kind, value, other) -> None:
    wrapped = json.dumps({"type": kind, "value": value})

    assert _validate(tool, {**other, name: wrapped})[name] == value


@pytest.mark.parametrize("text", ['{"type": "native", "value": "x"}', '{"a": 1}', "{not json", "[NH4+]"])
def test_a_string_that_is_not_an_envelope_is_kept(text) -> None:
    assert _validate("fetch_target_info", {"query": text})["query"] == text


def test_every_argument_of_every_tool_takes_an_envelope() -> None:
    for tool in server.mcp._tool_manager.list_tools():
        for name, field in tool.fn_metadata.arg_model.model_fields.items():
            assert server.EnvelopeArgument in field.metadata, f"{tool.name}.{name}"
