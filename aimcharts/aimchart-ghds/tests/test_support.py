# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from ghds.support import check_support, top_sentences
from ghds.textsplit import split_sents

SOURCE = (
    "The trial was done in Texas. Patients received drug X daily. "
    "The trial was done in adults. Mortality fell by 30% with drug X."
)


def recording_predict(entailment=0.9):
    calls = []

    def predict(premise, hypothesis):
        calls.append((premise, hypothesis))
        value = entailment(hypothesis) if callable(entailment) else entailment
        return {"entailment": value}

    predict.calls = calls
    return predict


def test_top_sentences_prefers_sentences_sharing_rare_words_and_keeps_source_order():
    premise = top_sentences(split_sents(SOURCE), "Drug X cut mortality by 30%.", k=2)
    assert premise == "Patients received drug X daily. Mortality fell by 30% with drug X."


def test_numbers_count_as_matching_words():
    assert (
        top_sentences(["Unrelated words here.", "Mortality fell by 30%."], "It was 30 percent.", k=1)
        == "Mortality fell by 30%."
    )


def test_fewer_sentences_than_k_returns_all_of_them():
    assert top_sentences(["Only one."], "anything", k=3) == "Only one."


def test_one_nli_call_per_summary_sentence_with_a_retrieved_premise():
    predict = recording_predict()
    check_support(SOURCE, "Drug X cut mortality by 30%. It was done in Texas.", predict, threshold=0.5)
    assert [hypothesis for _, hypothesis in predict.calls] == ["Drug X cut mortality by 30%.", "It was done in Texas."]
    assert "Mortality fell by 30% with drug X." in predict.calls[0][0]
    assert len(predict.calls[0][0]) < len(SOURCE)


def test_sentences_below_the_threshold_are_unsupported_and_the_minimum_is_reported():
    predict = recording_predict(lambda hypothesis: 0.1 if "Mars" in hypothesis else 0.9)
    result = check_support(SOURCE, "Drug X cut mortality by 30%. Patients lived on Mars.", predict, threshold=0.5)
    assert [s["text"] for s in result["unsupported"]] == ["Patients lived on Mars."]
    assert result["min_support"] == 0.1
    assert [s["support"] for s in result["sentences"]] == [0.9, 0.1]


def test_support_exactly_at_the_threshold_is_not_flagged():
    result = check_support(SOURCE, "Drug X cut mortality by 30%.", recording_predict(0.5), threshold=0.5)
    assert result["unsupported"] == []


def test_a_summary_with_no_sentences_has_no_support_to_report():
    result = check_support(SOURCE, "   ", recording_predict(), threshold=0.5)
    assert result["min_support"] is None
    assert result["sentences"] == [] and result["unsupported"] == []
