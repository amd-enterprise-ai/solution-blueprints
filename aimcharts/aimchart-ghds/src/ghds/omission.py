# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT
#
# The omission check: the LLM lists the essential facts of the source, an NLI model flags the facts the
# summary does not entail (entailment below 0.6), and the LLM confirms which flagged facts are missing
# and important.


import re

from ghds.llmjson import extract_json
from ghds.parallel import parallel_map

EXTRACT = """You are checking a summary of a medical study.
Read the SOURCE and list only the essential facts that any faithful summary must keep, one per element where the source has it: the population studied, the intervention, the comparator, the main outcome measured, and the main result including its direction.
Do not list methods details such as study design, randomisation, blinding, sample size, doses, durations, or p-values, unless that detail is itself the main result.
Write each fact as one short, self-contained sentence. List at most 5 facts.
Answer only with a JSON array of strings.

SOURCE:
{source}"""

REVIEW = """You are checking whether a summary of a medical study leaves out an essential fact.
FACT (an essential fact from the source): {fact}

SUMMARY:
{summary}

The summary may be written for a non-expert reader. It is allowed to simplify, paraphrase, and leave out technical detail.
Question 1: Is the FACT missing from the SUMMARY? It counts as present if the summary conveys it in other words, in simpler language, or with less detail.
Question 2: If it is missing, does leaving it out change what a reader understands about who was studied, what was given, what it was compared with, what was measured, or what the main result was?
Answer only with JSON: {{"missing": true or false, "important": true or false}}"""


# "There was no comparator group mentioned." and similar: the LLM sometimes lists the absence of an element
# as an essential fact. The source cannot be missing something it never had, so these are not facts.
_ABSENCE_CLAIM = re.compile(
    r"^\W*(there\s+(is|was|were)\s+)?no\s+(\w+\s+){0,2}(comparator|comparison|control)\b"
    r"|\b(is|was|were|are)\s+not\s+(mentioned|reported|stated|specified|described)\b",
    re.IGNORECASE,
)


def _yes(value):
    """True for a JSON true or the text "true"; the text "false" is not a yes."""
    return value is True or (isinstance(value, str) and value.strip().lower() == "true")


def check_omission(source, summary, predict, chat, threshold=0.6):
    """Run the omission check for one (source, summary) pair.

    predict(premise, hypothesis) -> {"entailment": float, "neutral": float, "contradiction": float}
    chat(prompt, max_tokens=500) -> str (raw LLM completion text)
    Returns {"facts": [...], "n_facts", "n_flagged", "n_confirmed",
             "has_omission_nli", "has_omission_agentic", "calls"}.
    """
    facts = extract_json(chat(EXTRACT.format(source=source)), "[", "]")
    facts = [f for f in facts if isinstance(f, str) and f.strip() and not _ABSENCE_CLAIM.search(f)][:5]
    checked = []
    for fact in facts:
        ent = predict(summary, fact)["entailment"]
        checked.append(
            {"fact": fact, "entailment": round(ent, 4), "flagged": ent < threshold, "review": None, "confirmed": False}
        )
    flagged = [item for item in checked if item["flagged"]]
    reviews = parallel_map(
        lambda item: extract_json(chat(REVIEW.format(fact=item["fact"], summary=summary), max_tokens=60), "{", "}"),
        flagged,
    )
    for item, review in zip(flagged, reviews):
        item["review"] = review
        item["confirmed"] = _yes(review.get("missing")) and _yes(review.get("important"))
    calls = 1 + len(flagged)
    return {
        "facts": checked,
        "n_facts": len(checked),
        "n_flagged": sum(c["flagged"] for c in checked),
        "n_confirmed": sum(c["confirmed"] for c in checked),
        "has_omission_nli": any(c["flagged"] for c in checked),
        "has_omission_agentic": any(c["confirmed"] for c in checked),
        "calls": calls,
    }
