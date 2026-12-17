# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from ghds.dedupe import merge_duplicates


def item(text):
    return {"text": text, "reason": "r"}


def test_a_paraphrase_of_an_earlier_item_is_dropped():
    items = [
        item("Ten patients in the age group of 20-50 years showing bilateral gingival recessions"),
        item("The study population consisted of ten patients aged 20-50 years with bilateral gingival recessions."),
    ]
    assert merge_duplicates(items) == items[:1]


def test_the_earlier_item_is_the_one_kept():
    first, second = item("control group who did not exercise"), item(
        "The comparator was a control group that did not exercise."
    )
    assert merge_duplicates([first, second]) == [first]
    assert merge_duplicates([second, first]) == [second]


def test_different_facts_are_both_kept():
    items = [item("Blood pressure fell by 10 mmHg"), item("Participants were adults with diabetes")]
    assert merge_duplicates(items) == items


def test_an_empty_list_and_a_single_item_are_unchanged():
    assert merge_duplicates([]) == []
    assert merge_duplicates([item("one")]) == [item("one")]


def test_an_item_without_words_is_kept():
    items = [item("..."), item("...")]
    assert merge_duplicates(items) == items


def test_merging_does_not_modify_the_input():
    items = [item("a b c d"), item("a b c d")]
    merge_duplicates(items)
    assert len(items) == 2
