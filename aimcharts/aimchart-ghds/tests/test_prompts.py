# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import hashlib

from ghds import elements, omission

# The measured behaviour of the checks (and the evidence behind them) comes from these exact prompts. Editing
# a prompt changes what the LLM returns. If this test fails: re-run the evaluation with the new prompts, then
# update this fingerprint.
PROMPT_FINGERPRINT = "921556fd298a6a478f71f891b7ed39f9066dae08c551a9026d6fd4cbae40b0af"


def test_prompts_are_unchanged_since_the_checks_were_evaluated():
    text = "\n--\n".join([elements.EXTRACT, elements.PRESENCE, omission.EXTRACT, omission.REVIEW])
    assert hashlib.sha256(text.encode()).hexdigest() == PROMPT_FINGERPRINT
