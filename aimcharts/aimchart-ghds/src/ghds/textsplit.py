# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT
#
# Splits text into sentences: after . ! or ? followed by whitespace and then a capital letter, digit,
# quote or opening bracket. A single left-to-right scan, so run time is linear in the text length.


def _is_split_char(ch: str) -> bool:
    return ("A" <= ch <= "Z") or ("0" <= ch <= "9") or ch == '"' or ch == "("


def split_sents(t: str) -> list:
    n = len(t)
    parts = []
    start = 0
    i = 0
    while i < n:
        if t[i].isspace() and i > 0 and t[i - 1] in ".!?":
            j = i
            while j < n and t[j].isspace():
                j += 1
            if j < n and _is_split_char(t[j]):
                parts.append(t[start:i])
                start = j
                i = j
                continue
        i += 1
    parts.append(t[start:])
    return [s.strip() for s in parts if s.strip()]
