# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import pytest
from ghds.llmjson import extract_json


def test_plain_object_and_array():
    assert extract_json('{"a": 1}', "{", "}") == {"a": 1}
    assert extract_json('["x", "y"]', "[", "]") == ["x", "y"]


def test_ignores_prose_and_code_fences_around_the_json():
    reply = 'Sure! Here it is:\n```json\n{"present": true}\n```\nHope that helps.'
    assert extract_json(reply, "{", "}") == {"present": True}


def test_ignores_a_reasoning_block_even_if_it_contains_braces():
    reply = '<think>maybe {"present": false} or not</think>{"present": true}'
    assert extract_json(reply, "{", "}") == {"present": True}


def test_unclosed_reasoning_block_leaves_nothing_to_parse():
    with pytest.raises(ValueError):
        extract_json('<think>still thinking {"present": true}', "{", "}")


@pytest.mark.parametrize("reply", ["no json here", "", "} backwards {", '{"cut off": '])
def test_unparsable_replies_raise_value_error(reply):
    with pytest.raises(ValueError):
        extract_json(reply, "{", "}")
