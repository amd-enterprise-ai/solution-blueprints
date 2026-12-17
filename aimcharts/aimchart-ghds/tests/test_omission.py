# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import json

import pytest
from ghds.omission import check_omission


def chat_for(facts, review=None):
    """Fact-extraction prompt gets `facts`; review prompts get `review` (a dict or a raw string)."""

    def chat(prompt, max_tokens=500):
        if "list only the essential facts" in prompt:
            return json.dumps(facts)
        return review if isinstance(review, str) else json.dumps(review or {"missing": True, "important": True})

    return chat


def predict_with(entailment):
    return lambda premise, hypothesis: {"entailment": entailment}


def test_entailment_exactly_at_the_threshold_is_not_flagged():
    result = check_omission("src", "sum", predict_with(0.6), chat_for(["A fact."]))
    assert result["n_flagged"] == 0
    assert result["calls"] == 1


def test_only_the_first_five_facts_are_checked():
    result = check_omission("src", "sum", predict_with(0.9), chat_for([f"Fact {i}." for i in range(8)]))
    assert result["n_facts"] == 5


def test_blank_and_non_string_facts_are_dropped():
    result = check_omission("src", "sum", predict_with(0.9), chat_for(["Real fact.", "  ", 3, None]))
    assert [f["fact"] for f in result["facts"]] == ["Real fact."]


def test_fact_is_confirmed_only_when_missing_and_important():
    for review, confirmed in [
        ({"missing": True, "important": True}, 1),
        ({"missing": True, "important": False}, 0),
        ({"missing": False, "important": True}, 0),
    ]:
        result = check_omission("src", "sum", predict_with(0.1), chat_for(["A fact."], review))
        assert result["n_confirmed"] == confirmed


def test_unparsable_review_reply_raises_so_the_request_fails_loudly():
    with pytest.raises(ValueError):
        check_omission("src", "sum", predict_with(0.1), chat_for(["A fact."], "I think it is missing"))


def test_the_string_false_is_not_a_yes():
    result = check_omission(
        "src", "sum", predict_with(0.1), chat_for(["A fact."], {"missing": "false", "important": "false"})
    )
    assert result["n_confirmed"] == 0
    result = check_omission(
        "src", "sum", predict_with(0.1), chat_for(["A fact."], {"missing": "true", "important": "true"})
    )
    assert result["n_confirmed"] == 1


@pytest.mark.parametrize(
    "claim",
    [
        "There was no comparator group mentioned.",
        "There was no comparator mentioned in the source.",
        "No control group was used.",
        "The comparator was not specified.",
        "There is no comparison group.",
    ],
)
def test_a_fact_that_only_says_the_source_lacks_something_is_not_an_essential_fact(claim):
    result = check_omission("src", "sum", predict_with(0.1), chat_for([claim]))
    assert result["facts"] == []
    assert result["n_confirmed"] == 0


@pytest.mark.parametrize(
    "fact",
    [
        "The control group received no treatment.",
        "Placebo was given nightly for 24 weeks.",
        "No adverse events occurred.",
        "The comparator was no treatment.",
    ],
)
def test_real_facts_that_contain_the_word_no_are_kept(fact):
    result = check_omission("src", "sum", predict_with(0.1), chat_for([fact]))
    assert [f["fact"] for f in result["facts"]] == [fact]
