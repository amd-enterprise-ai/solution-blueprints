# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import time

from ghds.textsplit import split_sents


def test_splits_after_sentence_punctuation_before_a_capital_or_digit():
    assert split_sents("First one. Second one! Third? 4 patients were seen.") == [
        "First one.",
        "Second one!",
        "Third?",
        "4 patients were seen.",
    ]


def test_keeps_decimals_and_lowercase_continuations_together():
    assert split_sents("Mean age was 54.2 years, i.e. about 54. Done.") == [
        "Mean age was 54.2 years, i.e. about 54.",
        "Done.",
    ]


def test_blank_input_gives_no_sentences():
    assert split_sents("") == []
    assert split_sents("  \n ") == []


def test_text_without_final_punctuation_is_one_sentence():
    assert split_sents("no punctuation at all") == ["no punctuation at all"]


def test_long_whitespace_runs_stay_fast():
    started = time.time()
    split_sents("A." + " " * 200_000 + "b" * 1000)
    assert time.time() - started < 1.0
