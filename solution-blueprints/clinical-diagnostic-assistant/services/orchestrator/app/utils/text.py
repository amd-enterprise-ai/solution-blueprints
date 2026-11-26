# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Shared text-comparison helpers.
"""

from __future__ import annotations

import re


def normalize_for_comparison(text: str) -> str:
    """Lowercase + strip punctuation. For comparison only, never shown to users."""
    text = text.lower()
    text = re.sub(r"[^\w\s]", "", text)
    return text.strip()
