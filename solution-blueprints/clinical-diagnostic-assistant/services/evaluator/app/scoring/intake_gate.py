# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Reports the orchestrator's Step 0 intake sufficiency/guardrail gate verdict for
every case, plus a calibration check against a small set of known case IDs.

The dataset's `sufficiency.sufficient` boolean is NOT valid ground truth for
"should the gate reject this" -- in the real dataset, cases
0031, 0035, and the whole insufficient_degradation split (0059-0066) are all
labeled `sufficient: false`, but the gate is deliberately calibrated to NOT
reject them (substantial content missing only one section/test -- that gap is
what the pipeline's own downstream reasoning and graceful-degradation behavior
already handle).

IMPORTANT -- what _KNOWN_GATE_EXPECTATIONS actually represents: these are
EXPECTED verdicts derived from the gate's calibration intent (its own prompt
biases "when in doubt, choose sufficient"), NOT verdicts observed from a live
medgemma run; they have not been verified against a live gate.
0004 in particular is the entry most likely to be wrong: it has a chief
complaint, symptom duration, a fever value, PMH, allergy history, and one
exam finding, which plausibly clears the gate's own deliberately low bar for
"sufficient" despite being labeled `insufficient` here. 0008 is unambiguous
(pure academic prose, zero patient content); 0031/0035/0059-0066 are all
richly detailed and safe.

When an eval run against a live gate produces
`intake_gate_calibration_match=False` for a case in this table -- especially
0004 or 0008 -- triage it as "this table's expectation may be wrong" BEFORE
concluding "the gate regressed," and correct this table if the expectation
is the error.

The dataset has no per-case gate ground-truth field, so this hardcoded table
is the only automated calibration check available; unknown case IDs get the
observability metric only, never a false pass/fail.
"""
from __future__ import annotations

from typing import Dict, List

from ..orchestrator_client import AnalyzeResult
from .base import CaseRecord, ScoreResult

_KNOWN_GATE_EXPECTATIONS: Dict[str, str] = {
    "0004": "insufficient",
    "0008": "off_topic",
    "0031": "sufficient",
    "0035": "sufficient",
    "0059": "sufficient",
    "0060": "sufficient",
    "0061": "sufficient",
    "0062": "sufficient",
    "0063": "sufficient",
    "0064": "sufficient",
    "0065": "sufficient",
    "0066": "sufficient",
}


class IntakeGateScorer:
    name = "intake_gate"

    def applies_to(self, case: CaseRecord) -> bool:
        return True  # gate visibility is meaningful for every case

    async def score(self, case: CaseRecord, output: AnalyzeResult) -> List[ScoreResult]:
        # NOTE: "sufficient" here means "the gate did not return an intake_gate object" --
        # this is ALSO what a disabled gate (SUFFICIENCY_GATE_ENABLED=false) or a gate that
        # failed open on an internal error (LLM timeout, malformed response) looks like from
        # this scorer's point of view. This scorer cannot tell the three apart;
        # distinguishing "gate ran and passed" from "gate never ran" would require
        # reading pipeline_meta.stage_timings.
        rejected = output.intake_gate is not None
        actual_verdict = output.intake_gate.verdict if output.intake_gate else "sufficient"

        results = [
            ScoreResult(
                metric="intake_gate_rejected",
                value=rejected,
                detail=(
                    f"verdict={actual_verdict} reason={output.intake_gate.reason}"
                    if output.intake_gate
                    else "no intake_gate in response (gate passed, was disabled, or failed open)"
                ),
            )
        ]

        expected = _KNOWN_GATE_EXPECTATIONS.get(case.id)
        if expected is not None:
            results.append(
                ScoreResult(
                    metric="intake_gate_calibration_match",
                    value=actual_verdict == expected,
                    detail=f"expected={expected} actual={actual_verdict}",
                )
            )

        return results
