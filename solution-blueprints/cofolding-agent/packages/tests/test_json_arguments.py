# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Tests for accepting a JSON-encoded string where a list or object is wanted.

Models encode a structured argument twice often enough to be worth absorbing.
Llama 3.3 sent both arguments of ``score_molecules`` as strings::

    {"smiles": "[\\"CCO\\"]", "components": "[{\\"type\\": \\"Boltz\\"}]"}

Each test validates the arguments the way a tool call does: FastMCP first
decodes the arguments it can read as JSON, then validates them against the
tool's argument model.

Run from ``packages/``::

    python -m pytest tests/test_json_arguments.py
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from pydantic import ValidationError
from reinvent4_mcp import server


def _validate(tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Return the arguments as the tool function receives them."""
    meta = server.mcp._tool_manager.get_tool(tool).fn_metadata
    return meta.arg_model.model_validate(meta.pre_parse_json(arguments)).model_dump_one_level()


#: Every list- or object-typed tool argument, with a value of that type.
STRUCTURED_ARGUMENTS = [
    ("predict_admet", "smiles", ["CCO"], {}),
    ("predict_admet", "endpoints", ["logp"], {"smiles": ["CCO"]}),
    ("predict_retrodmta", "smiles", ["CCO"], {"target": "FXA"}),
    ("profile_interactions", "smiles", ["CCO"], {}),
    ("profile_interactions", "structure_paths", ["a.cif"], {}),
    ("score_molecules", "smiles", ["CCO"], {}),
    ("score_molecules", "components", [{"type": "Boltz", "weight": 1.0}], {"smiles": ["CCO"]}),
    ("score_molecules", "ttp", {"id": "brd4-lead-opt"}, {"smiles": ["CCO"]}),
    ("create_ttp", "ttp", {"id": "brd4-lead-opt"}, {}),
    ("update_ttp", "updates", {"name": "BRD4"}, {"ttp_id": "brd4-lead-opt"}),
    ("run_optimization", "ttp", {"id": "brd4-lead-opt"}, {}),
    ("run_optimization", "termination", {"patience": 5}, {}),
    ("run_optimization", "seed_smiles", ["CCO", "CCC"], {}),
    ("run_transfer_learning", "smiles", ["CCO"], {}),
    ("run_transfer_learning", "validation_smiles", ["CCO"], {}),
    ("fetch_target_info", "pdb_ids", ["4ZC9"], {"query": "BRD4 human"}),
]


@pytest.mark.parametrize("tool,name,value,other", STRUCTURED_ARGUMENTS)
def test_a_double_encoded_argument_is_accepted(tool, name, value, other):
    assert _validate(tool, {**other, name: json.dumps(value)})[name] == value


@pytest.mark.parametrize("tool,name,value,other", STRUCTURED_ARGUMENTS)
def test_a_real_argument_is_passed_through(tool, name, value, other):
    assert _validate(tool, {**other, name: value})[name] == value


def test_the_double_encoded_score_molecules_call_is_accepted():
    arguments = {
        "smiles": '["CCO"]',
        "components": '[{"type": "Boltz", "weight": 1.0, "service": "boltz"}]',
    }

    parsed = _validate("score_molecules", arguments)

    assert parsed["smiles"] == ["CCO"]
    assert parsed["components"] == [{"type": "Boltz", "weight": 1.0, "service": "boltz"}]


def test_none_is_still_accepted_where_it_is_allowed():
    assert _validate("score_molecules", {"smiles": ["CCO"], "components": None})["components"] is None


@pytest.mark.parametrize("value", ["CCO", "not json", "42"])
def test_a_plain_string_is_not_decoded_and_still_fails(value):
    """A bare string is a real type error and must be reported as one."""
    with pytest.raises(ValidationError):
        _validate("predict_admet", {"smiles": value})


def test_a_malformed_json_string_is_not_repaired():
    """A half-written list must not be repaired into something else."""
    with pytest.raises(ValidationError):
        _validate("predict_admet", {"smiles": '["CCO", "CC'})


def test_a_malformed_json_string_is_told_what_is_wrong_with_it():
    """
    A TTP with one bracket too many. "Input should be a valid dictionary"
    names the type but not the fault, so the model cannot see what to change.
    The reply must name the syntax error and its position.
    """
    bad = '{"target": {"protein_sequence": "MSAESG"], "target_id": "2OSS"}'

    with pytest.raises(ValidationError) as caught:
        _validate("score_molecules", {"smiles": ["CCO"], "ttp": bad})

    message = str(caught.value)
    assert "not valid" in message
    assert "delimiter" in message, "the parser's own reason must reach the caller"
    assert "char 40" in message, "and the position of the stray bracket"


@pytest.mark.parametrize("tool,name,value,other", STRUCTURED_ARGUMENTS)
def test_every_structured_argument_explains_malformed_json(tool, name, value, other):
    with pytest.raises(ValidationError) as caught:
        _validate(tool, {**other, name: json.dumps(value)[:-1]})

    assert "not valid" in str(caught.value)


def test_the_decoder_only_raises_for_a_string_that_meant_to_be_json():
    """
    The decoder runs before validation, so it must not raise for a value that
    was never meant to be JSON. Only a string opening a list or an object is
    judged, because only that string is a broken JSON argument rather than a
    plain type error.
    """
    for value in ("", "CCO", "  CCO ", None, 5):
        assert server._decode_json_argument(value) == value
    assert server._decode_json_argument(["CCO"]) == ["CCO"]


def test_the_decoder_decodes_a_json_string():
    assert server._decode_json_argument('["CCO"]') == ["CCO"]
    assert server._decode_json_argument('  {"a": 1}\n') == {"a": 1}


def test_the_decoder_unwraps_an_envelope_held_in_a_string():
    assert server._decode_json_argument('{"type": "array", "value": ["CCO"]}') == ["CCO"]


def test_the_decoder_explains_padded_malformed_json():
    with pytest.raises(ValueError, match="not valid"):
        server._decode_json_argument('  ["CCO", "CC  ')


# -- an argument described instead of supplied -------------------------------
#
# A model can answer the create_ttp schema by repeating it around the value:
#
#     {"ttp": {"type": "object", "value": {"id": "brd4-opt", ...}}}


def test_a_schema_envelope_is_unwrapped():
    raw = {"type": "object", "value": {"id": "brd4-opt", "name": "BRD4 Lead Optimization"}}

    assert _validate("create_ttp", {"ttp": raw})["ttp"] == {"id": "brd4-opt", "name": "BRD4 Lead Optimization"}


def test_a_schema_envelope_inside_a_json_string_is_unwrapped():
    """Both faults at once: encoded twice and wrapped."""
    raw = '{"type": "object", "value": {"id": "brd4-opt"}}'

    assert _validate("create_ttp", {"ttp": raw})["ttp"] == {"id": "brd4-opt"}


def test_an_array_envelope_is_unwrapped():
    raw = {"type": "array", "value": ["CCO", "CCC"]}

    assert _validate("predict_admet", {"smiles": raw})["smiles"] == ["CCO", "CCC"]


@pytest.mark.parametrize("tool,name,value,other", STRUCTURED_ARGUMENTS)
def test_every_structured_argument_unwraps_an_envelope(tool, name, value, other):
    envelope = {"type": "array" if isinstance(value, list) else "object", "value": value}

    assert _validate(tool, {**other, name: envelope})[name] == value


@pytest.mark.parametrize(
    "value",
    [
        # A real TTP carries its own fields, so it cannot look like an envelope.
        {"id": "brd4", "type": "object", "value": "x"},
        # "type" must name a JSON Schema type.
        {"type": "native", "value": "QED"},
        # Two keys, but not the two that matter.
        {"type": "object", "id": "brd4"},
    ],
)
def test_a_real_object_is_not_mistaken_for_an_envelope(value):
    assert _validate("create_ttp", {"ttp": value})["ttp"] == value


def test_a_scoring_objective_is_left_alone():
    """Objectives carry a "type" field of their own; none may be unwrapped."""
    objective = {"name": "QED Score", "type": "native", "component": "QED", "weight": 1.0}

    assert _validate("update_ttp", {"ttp_id": "x", "updates": objective})["updates"] == objective
