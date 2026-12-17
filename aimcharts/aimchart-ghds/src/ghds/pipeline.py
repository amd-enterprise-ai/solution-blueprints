# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT
#
# The check itself. Two kinds of error are looked for and returned as one object:
#   omission     from the element check (elements.py) and the omission check (omission.py),
#                with restated gaps merged (dedupe.py)
#   fabrication  from the retrieval NLI support check (support.py)

from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Dict, List

from ghds.dedupe import merge_duplicates
from ghds.elements import check_elements
from ghds.omission import check_omission
from ghds.parallel import DEFAULT_CONCURRENCY, limit_calls, one_at_a_time
from ghds.support import DEFAULT_THRESHOLD, check_support


def check_summary(
    source: str,
    summary: str,
    predict: Callable[[str, str], Dict[str, float]],
    chat: Callable[..., str],
    support_threshold: float = DEFAULT_THRESHOLD,
    max_concurrency: int = DEFAULT_CONCURRENCY,
) -> Dict[str, List[Dict]]:
    """Return {"omission", "fabrication"}, each a list of {"text", "reason"}.

    predict(premise, hypothesis) -> {"entailment": float, ...}; chat(prompt, max_tokens=...) -> str.
    The three checks and their independent LLM calls run at the same time, with at most `max_concurrency`
    LLM calls in flight; the result is the same as running them one after another.
    """
    chat = limit_calls(chat, max_concurrency)
    predict = one_at_a_time(predict)
    with ThreadPoolExecutor(max_workers=3) as pool:
        elements = pool.submit(check_elements, source, summary, chat)
        omission = pool.submit(check_omission, source, summary, predict, chat)
        support = pool.submit(check_support, source, summary, predict, support_threshold)
        omissions = elements.result()
        for fact in omission.result()["facts"]:
            if fact["confirmed"]:
                omissions.append(
                    {"text": fact["fact"], "reason": "An essential fact from the source is missing from the summary."}
                )
        unsupported = support.result()["unsupported"]
    return {
        "omission": merge_duplicates(omissions),
        "fabrication": [
            {"text": s["text"], "reason": "The source does not support this sentence."} for s in unsupported
        ],
    }
