# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT
#
# Checks that every summary sentence is backed by the source. For each summary sentence a cheap
# lexical retriever picks the few source sentences that share the most rare words with it, and the
# NLI model scores whether that short premise entails the sentence. Scoring a short retrieved
# premise instead of every (source sentence, summary sentence) pair is both faster and more accurate.

import math
from typing import Callable, Dict, List

from ghds.textsplit import split_sents

TOP_K = 2
# Entailment below this marks a summary sentence as unsupported. Fitted on a labelled development set for the
# default NLI model (NLI_MODEL); refit it if you change the model.
DEFAULT_THRESHOLD = 0.00118


def _words(text: str) -> List[str]:
    spaced = "".join(c.lower() if c.isalnum() else " " for c in text)
    return [w for w in spaced.split() if len(w) > 2 or w.isdigit()]


def top_sentences(sentences: List[str], hypothesis: str, k: int = TOP_K) -> str:
    """The k source sentences sharing the most idf-weighted words with `hypothesis`, in source order."""
    word_sets = [set(_words(s)) for s in sentences]
    doc_freq: Dict[str, int] = {}
    for words in word_sets:
        for w in words:
            doc_freq[w] = doc_freq.get(w, 0) + 1
    idf = {w: math.log(1 + len(sentences) / (1 + n)) for w, n in doc_freq.items()}
    wanted = set(_words(hypothesis))
    scores = [sum(idf[w] for w in wanted & words) for words in word_sets]
    best = sorted(sorted(range(len(sentences)), key=lambda i: -scores[i])[:k])
    return " ".join(sentences[i] for i in best)


def check_support(
    source: str,
    summary: str,
    predict: Callable[[str, str], Dict[str, float]],
    threshold: float,
    k: int = TOP_K,
) -> Dict:
    """Score each summary sentence against its retrieved premise; `predict` is the NLI callable.

    Returns {"sentences": [{"text", "support", "premise"}], "min_support", "unsupported"}, where
    unsupported are the sentences whose entailment is below `threshold`.
    """
    source_sentences = split_sents(source)
    rows = []
    for sentence in split_sents(summary):
        premise = top_sentences(source_sentences, sentence, k)
        rows.append({"text": sentence, "support": predict(premise, sentence)["entailment"], "premise": premise})
    return {
        "sentences": rows,
        "min_support": min((r["support"] for r in rows), default=None),
        "unsupported": [r for r in rows if r["support"] < threshold],
    }
