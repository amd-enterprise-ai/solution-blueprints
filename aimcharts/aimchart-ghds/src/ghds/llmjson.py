# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT
#
# Pulls the JSON value out of a raw LLM reply. Replies may carry prose, a code fence, or a
# reasoning block (<think>...</think>) that can itself contain braces; none of that may leak in.

import json
from typing import Any


def _drop_reasoning(text: str) -> str:
    while True:
        start = text.find("<think>")
        if start < 0:
            return text
        end = text.find("</think>", start)
        text = text[:start] if end < 0 else text[:start] + text[end + len("</think>") :]


def extract_json(text: str, opener: str, closer: str) -> Any:
    """Parse the span from the first `opener` to the last `closer`. Raises ValueError if there is none."""
    text = _drop_reasoning(text)
    start, end = text.find(opener), text.rfind(closer)
    if start < 0 or end < start:
        raise ValueError("no JSON found: " + text[:200])
    return json.loads(text[start : end + 1])
