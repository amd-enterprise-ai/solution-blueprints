# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT
#
# The element check and the omission check can report the same gap in different words.
# Items whose key words mostly coincide with an earlier item are dropped. No LLM call is made.

import re
from typing import Dict, List, Set

THRESHOLD = 0.6  # share of the shorter item's key words that also appear in an earlier item
_STOPWORDS = set(
    "the a an of in to and or with for on by is are was were that this these those as at from be it its their than not".split()
)


def _key_words(text: str) -> Set[str]:
    """Lower-cased words without stopwords, cut to 5 letters so that "patients" and "patient" match."""
    return {w[:5] for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in _STOPWORDS}


def merge_duplicates(items: List[Dict], threshold: float = THRESHOLD) -> List[Dict]:
    """Return the items without those that restate an earlier item; the earlier item is kept."""
    kept: List[Dict] = []
    kept_words: List[Set[str]] = []
    for item in items:
        words = _key_words(item["text"])
        if words and any(
            other and len(words & other) / min(len(words), len(other)) >= threshold for other in kept_words
        ):
            continue
        kept.append(item)
        kept_words.append(words)
    return kept
