# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import json
import re

import pytest
from ghds.elements import check_elements

SOURCE_ELEMENTS = {
    "population": "120 adults with asthma",
    "intervention": "drug X",
    "comparator": "placebo",
    "outcome": "relapse rate",
    "finding": "30% fewer relapses",
}


def fake_chat(extract=None, replies=None):
    """Answers the extraction prompt with `extract` and each element prompt with replies[name] (default: present)."""
    replies = replies or {}

    def chat(prompt, max_tokens=500):
        match = re.search(r"ELEMENT \((\w+)\)", prompt)
        if not match:
            return (
                extract if isinstance(extract, str) else json.dumps(extract if extract is not None else SOURCE_ELEMENTS)
            )
        reply = replies.get(match.group(1), {"present": True})
        return reply if isinstance(reply, str) else json.dumps(reply)

    return chat


def run(**kwargs):
    return check_elements("source text", "summary text", fake_chat(**kwargs))


def test_a_summary_that_mentions_every_element_has_no_omissions():
    assert run() == []


def test_an_element_missing_from_the_summary_is_an_omission_that_names_it():
    assert run(replies={"comparator": {"present": False}}) == [
        {"text": "placebo", "reason": "The comparator is not mentioned in the summary."}
    ]


def test_every_missing_element_is_reported():
    errors = run(replies={"comparator": {"present": False}, "outcome": {"present": False}})
    assert [e["text"] for e in errors] == ["placebo", "relapse rate"]


def test_an_unusable_presence_reply_fails_the_check_like_every_other_unparsable_reply():
    with pytest.raises(ValueError):
        run(replies={"comparator": "I cannot answer that", "outcome": {"present": False}})


def test_elements_the_source_does_not_have_are_not_checked():
    only_two = {"population": "adults", "intervention": None, "comparator": "  ", "outcome": None, "finding": "fewer"}
    seen = []
    chat = fake_chat(extract=only_two)

    def recording(prompt, max_tokens=500):
        seen.append(prompt)
        return chat(prompt, max_tokens)

    check_elements("source text", "summary text", recording)
    assert sum("ELEMENT (" in p for p in seen) == 2


def test_no_elements_extracted_means_no_omissions():
    assert run(extract={name: None for name in SOURCE_ELEMENTS}) == []


def test_unparsable_extraction_raises_value_error():
    with pytest.raises(ValueError):
        run(extract="no json here")


@pytest.mark.parametrize(
    "placeholder", ["null", "None", "N/A", "n/a", "not applicable", "Not reported", "unknown", " null "]
)
def test_a_placeholder_word_for_an_element_the_source_lacks_is_not_an_omission(placeholder):
    asked = []
    base = fake_chat(extract={**SOURCE_ELEMENTS, "comparator": placeholder}, replies={"comparator": {"present": False}})

    def chat(prompt, max_tokens=500):
        asked.append(prompt)
        return base(prompt, max_tokens)

    assert check_elements("source text", "summary text", chat) == []
    assert not any("ELEMENT (comparator)" in prompt for prompt in asked)


def test_a_real_comparator_that_merely_contains_a_placeholder_word_is_still_checked():
    errors = run(extract={**SOURCE_ELEMENTS, "comparator": "no treatment"}, replies={"comparator": {"present": False}})
    assert [e["text"] for e in errors] == ["no treatment"]
