# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import json
import threading
import time
from typing import Dict

import pytest
from fakes import ELEMENTS, FACTS, make_chat, make_predict
from ghds.pipeline import check_summary

NO_ERRORS: Dict[str, list] = {"omission": [], "fabrication": []}


def run(chat, predict=None):
    return check_summary("source", "summary", predict or make_predict(), chat)


def test_a_faithful_summary_has_no_errors():
    assert run(make_chat()) == NO_ERRORS


def test_the_result_always_has_both_error_types():
    assert set(run(make_chat())) == set(NO_ERRORS)


def test_a_confirmed_omission_is_reported_with_the_missing_fact():
    result = run(make_chat(missing_facts={FACTS[1]}), make_predict(unentailed={FACTS[1]}))
    assert [e["text"] for e in result["omission"]] == [FACTS[1]]


def test_an_nli_flag_without_llm_confirmation_is_not_an_error():
    assert run(make_chat(), make_predict(unentailed={FACTS[0]})) == NO_ERRORS


def test_omissions_from_both_checks_are_listed_together():
    result = run(
        make_chat(absent={"comparator"}, missing_facts={FACTS[1]}),
        make_predict(unentailed={FACTS[1]}),
    )
    assert sorted(e["text"] for e in result["omission"]) == sorted(["placebo", FACTS[1]])


def test_a_summary_sentence_the_source_does_not_support_is_a_fabrication():
    result = run(make_chat(), make_predict(unentailed={"summary"}))
    assert result["fabrication"] == [{"text": "summary", "reason": "The source does not support this sentence."}]


def test_supported_sentences_are_not_fabrications():
    assert run(make_chat(), make_predict())["fabrication"] == []


def test_a_support_threshold_can_be_given():
    weak = lambda premise, hypothesis: {"entailment": 0.3}  # noqa: E731
    assert check_summary("source", "summary", weak, make_chat(), support_threshold=0.5)["fabrication"] != []
    assert check_summary("source", "summary", weak, make_chat(), support_threshold=0.1)["fabrication"] == []


def test_an_unparsable_omission_review_fails_the_check_instead_of_returning_a_partial_result():
    chat = make_chat(missing_facts={FACTS[1]})

    def broken(prompt, max_tokens=500):
        return "unsure" if "FACT (an essential fact" in prompt else chat(prompt, max_tokens)

    with pytest.raises(ValueError):
        run(broken, make_predict(unentailed={FACTS[1]}))


def test_every_extracted_element_is_checked_even_when_none_is_omitted():
    seen = []
    chat = make_chat()

    def recording(prompt, max_tokens=500):
        seen.append(prompt)
        return chat(prompt, max_tokens)

    run(recording)
    assert sum("ELEMENT (" in p for p in seen) == len(ELEMENTS)


def test_the_same_gap_found_by_both_omission_checks_is_reported_once():
    paraphrase = "A control group was not given drug X."
    base = make_chat(
        absent={"comparator"},
        missing_facts={paraphrase},
        elements={**ELEMENTS, "comparator": "control group not given drug X"},
    )

    def chat(prompt, max_tokens=500):
        if "list only the essential facts" in prompt:
            return json.dumps([paraphrase])
        return base(prompt, max_tokens)

    result = run(chat, make_predict(unentailed={paraphrase}))
    assert [e["text"] for e in result["omission"]] == ["control group not given drug X"]


def _slow_recording_chat(delay=0.05):
    """A fake LLM that takes a moment per call and records how many calls were running at once."""
    inner = make_chat(absent={"comparator", "outcome"}, missing_facts={FACTS[0], FACTS[1]})
    state = {"active": 0, "peak": 0}
    lock = threading.Lock()

    def chat(prompt, max_tokens=500):
        with lock:
            state["active"] += 1
            state["peak"] = max(state["peak"], state["active"])
        try:
            time.sleep(delay)
            return inner(prompt, max_tokens)
        finally:
            with lock:
                state["active"] -= 1

    chat.state = state
    return chat


def _run_with(concurrency):
    chat = _slow_recording_chat()
    predict = make_predict(unentailed={FACTS[0], FACTS[1], "summary"})
    started = time.monotonic()
    result = check_summary("source", "summary", predict, chat, max_concurrency=concurrency)
    return result, chat.state["peak"], time.monotonic() - started


def test_independent_llm_calls_run_at_the_same_time():
    _, peak, _ = _run_with(6)
    assert peak > 1


def test_no_more_llm_calls_run_at_once_than_the_limit_allows():
    for limit in (1, 2, 3):
        _, peak, _ = _run_with(limit)
        assert peak <= limit


def test_the_result_does_not_depend_on_the_concurrency():
    sequential, _, _ = _run_with(1)
    parallel, _, _ = _run_with(6)
    assert parallel == sequential
    assert [e["text"] for e in parallel["omission"]][:2] == ["placebo", "relapse"]


def test_running_concurrently_is_faster_than_one_call_at_a_time():
    _, _, one_at_a_time = _run_with(1)
    _, _, together = _run_with(6)
    assert together < one_at_a_time / 2
