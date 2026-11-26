# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Shared closed-vocabulary attribute-family mapping (color today).

Both product-search's catalog ingest (ingest.py -- writes a searchable
`color_family` into every product's attributes, so it's filterable as
`attr_color_family` in Chroma / `attributes->>'color_family'` in Postgres)
and the bundle solver's in-memory enrichment (ps_bundle_data.py) need the
EXACT SAME color -> family mapping. This module defines it once, loaded
from bundle_rules.md's '## Color families' section -- the single source of
truth a merchandiser edits -- so the two never drift onto separate tables.
"""

from typing import Optional

from ps_bundle_rules import parse_rules_md


def load_color_families(rules_path: str) -> dict[str, list[str]]:
    """{family: [color, ...]} parsed from bundle_rules.md. Raises
    RulesParseError (via parse_rules_md) if the file is missing or
    malformed -- callers that must not fail startup over this (ingest.py)
    catch that themselves."""
    return parse_rules_md(rules_path)["enrich"]["color_families"]


def color_family_of(color: Optional[str], color_families: dict[str, list[str]]) -> Optional[str]:
    """None when `color` itself is absent -- nothing to classify, and the
    caller should omit the attribute entirely rather than write a
    placeholder. "neutral" (not None) when `color` is present but isn't
    listed under any family, matching bundle_rules.md's documented
    default."""
    if not color:
        return None
    for family, colors in color_families.items():
        if color in colors:
            return family
    return "neutral"


def known_color_families(color_families: dict[str, list[str]]) -> list[str]:
    return sorted(color_families.keys())
