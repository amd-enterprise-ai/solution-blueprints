# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT
#
# Checks that the summary mentions each key element of the source: the LLM extracts the elements
# (population, intervention, comparator, outcome, finding), then answers for each whether the
# summary mentions it. An element the summary leaves out is an omission. Uses only chat().

from typing import Callable, Dict, List

from ghds.llmjson import extract_json
from ghds.parallel import parallel_map

ELEMENTS = ("population", "intervention", "comparator", "outcome", "finding")

EXTRACT = """Read the SOURCE, a medical text. Extract its key elements as short, self-contained statements copied or condensed from the source.
- population: who or what was studied
- intervention: what was given or done
- comparator: what it was compared against (null if the source has no comparison)
- outcome: the main thing that was measured
- finding: the main result, including its direction, size where given, and level of certainty
Use null for any element the source does not contain. Do not invent details.
Answer only with a JSON object with exactly these keys.

SOURCE:
{source}"""

PRESENCE = """You are checking one element of a medical text against a plain language SUMMARY of it.
ELEMENT ({name}), as stated in the source: {statement}

SUMMARY:
{summary}

Decide whether the summary mentions this element at all. A paraphrase or simpler wording counts as mentioned.
Answer only with JSON: {{"present": true or false}}"""


# Words the LLM writes when the source has no such element, instead of a JSON null.
PLACEHOLDERS = {"null", "none", "n/a", "na", "not applicable", "not reported", "not mentioned", "unknown", "-"}


def _statement(value):
    if isinstance(value, str) and value.strip() and value.strip().lower() not in PLACEHOLDERS:
        return value.strip()
    return None


def _is_present(name: str, statement: str, summary: str, chat: Callable[..., str]) -> bool:
    reply = extract_json(
        chat(PRESENCE.format(name=name, statement=statement, summary=summary), max_tokens=30), "{", "}"
    )
    return reply.get("present") is True or (
        isinstance(reply.get("present"), str) and reply["present"].strip().lower() == "true"
    )


def check_elements(source: str, summary: str, chat: Callable[..., str]) -> List[Dict]:
    """Return an omission {"text", "reason"} for each key element of the source the summary does not mention.

    chat(prompt, max_tokens=...) -> str (raw LLM completion text). Raises ValueError when any reply
    holds no parsable JSON, so the request fails instead of returning a partial result.
    """
    extracted = extract_json(chat(EXTRACT.format(source=source), max_tokens=700), "{", "}")
    pending = [(name, _statement(extracted.get(name))) for name in ELEMENTS]
    pending = [(name, statement) for name, statement in pending if statement is not None]
    present = parallel_map(lambda item: _is_present(item[0], item[1], summary, chat), pending)
    return [
        {"text": statement, "reason": f"The {name} is not mentioned in the summary."}
        for (name, statement), is_present in zip(pending, present)
        if not is_present
    ]
