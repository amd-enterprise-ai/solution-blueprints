# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Tests for reading text sent where a number, boolean or absent value is wanted.

Run from ``packages/``::

    python -m pytest tests/test_scalar_arguments.py
"""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError
from reinvent4_mcp import server


def _validate(tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Return the arguments as the tool function receives them."""
    meta = server.mcp._tool_manager.get_tool(tool).fn_metadata
    return meta.arg_model.model_validate(meta.pre_parse_json(arguments)).model_dump_one_level()


@pytest.mark.parametrize("text,expected", [("300", 300), (" 300 ", 300), ("300.0", 300), ("-5", -5)])
def test_text_is_read_as_an_integer(text, expected):
    parsed = _validate("run_optimization", {"max_steps": text})["max_steps"]

    assert parsed == expected
    assert isinstance(parsed, int)


def test_text_is_read_as_an_optional_integer():
    assert _validate("run_optimization", {"batch_size": "64"})["batch_size"] == 64


@pytest.mark.parametrize("text,expected", [("0.5", 0.5), ("1e-3", 0.001), (" 2 ", 2.0)])
def test_text_is_read_as_a_float(text, expected):
    assert _validate("get_top_candidates", {"min_score": text})["min_score"] == expected


@pytest.mark.parametrize("text", ["null", "None", "none", "NULL", "", "  "])
def test_absent_words_are_read_as_none_for_an_optional_number(text):
    parsed = _validate("run_optimization", {"batch_size": text, "learning_rate": text, "sigma": text})

    assert parsed["batch_size"] is None
    assert parsed["learning_rate"] is None
    assert parsed["sigma"] is None


def test_absent_words_are_read_as_none_for_an_optional_string():
    parsed = _validate("run_optimization", {"ttp_id": "None", "resume_from": "null"})

    assert parsed["ttp_id"] is None
    assert parsed["resume_from"] is None


def test_absent_words_are_read_as_none_for_an_optional_object():
    assert _validate("run_optimization", {"termination": "None"})["termination"] is None


@pytest.mark.parametrize("text,expected", [("true", True), ("True", True), ("false", False), (" FALSE ", False)])
def test_text_is_read_as_a_boolean(text, expected):
    assert _validate("stop_optimization", {"job_id": "x", "force": text})["force"] is expected


def test_a_real_number_and_a_real_none_pass_through():
    parsed = _validate("run_optimization", {"max_steps": 12, "batch_size": None, "learning_rate": 0.25})

    assert (parsed["max_steps"], parsed["batch_size"], parsed["learning_rate"]) == (12, None, 0.25)


def test_a_string_parameter_keeps_its_text():
    assert _validate("run_optimization", {"model": "none"})["model"] == "none"


@pytest.mark.parametrize("text", ["abc", "3.5", "1e999", "nan", ""])
def test_text_that_is_not_a_whole_number_is_rejected_for_an_integer(text):
    with pytest.raises(ValidationError, match="Expected a whole number"):
        _validate("run_optimization", {"max_steps": text})


def test_text_that_is_not_a_number_is_rejected_for_a_float():
    with pytest.raises(ValidationError, match="Expected a number, got the text 'high'"):
        _validate("get_top_candidates", {"min_score": "high"})


def test_absent_is_not_accepted_for_a_required_number():
    with pytest.raises(ValidationError, match="valid integer"):
        _validate("run_optimization", {"max_steps": "null"})


def test_a_boolean_word_that_is_not_one_is_still_rejected():
    with pytest.raises(ValidationError):
        _validate("stop_optimization", {"job_id": "x", "force": "maybe"})
