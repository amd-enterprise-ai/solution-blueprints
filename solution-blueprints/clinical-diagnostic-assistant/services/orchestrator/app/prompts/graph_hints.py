# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Shared bullet-line rendering for GraphHint lists, used by both candidates.py and
reasoning.py -- the two prompts wrap this in different framing prose (candidate
generation vs. reasoning), but the actual hint line format must stay identical
between them, or the two LLM calls would silently drift out of sync.
"""

from __future__ import annotations


def format_graph_hint_lines(graph_hints) -> str:
    """Renders graph hints as SNOMED relationship bullet lines, or "" if none."""
    if not graph_hints:
        return ""
    return "\n".join(f"- {h.source_name} —[{h.relationship_type}]→ {h.related_name}" for h in graph_hints)
