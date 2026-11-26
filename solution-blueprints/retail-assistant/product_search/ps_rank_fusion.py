# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from collections import defaultdict


def reciprocal_rank_fusion(rankings, k=60):
    """
    rankings: list of ranked id-lists (best match first), one per retrieval
    source (e.g. e5 text search, CLIP text-to-image search, CLIP
    image-to-image search).

    Returns {id: fused_score}, higher is better. Standard RRF: score =
    sum(1 / (k + rank)) across all sources the id appears in.
    """
    scores = defaultdict(float)
    for ranking in rankings:
        for rank, doc_id in enumerate(ranking):
            scores[doc_id] += 1.0 / (k + rank + 1)
    return scores
