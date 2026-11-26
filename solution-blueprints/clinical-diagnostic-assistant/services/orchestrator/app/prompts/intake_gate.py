# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Prompt: Step 0's intake sufficiency / guardrail classification.

Calibrated against the real eval dataset (services/evaluator/ddx_dataset/cases.jsonl):
text length is not a usable signal (insufficient- and sufficient-labeled cases have
heavily overlapping lengths), and most of that dataset's "insufficient"-labeled cases
are actually substantial, detailed presentations rejected only because one specific
test/finding (e.g. labs, an imaging study) is missing -- that gap is what this
pipeline's own downstream reasoning and graceful-degradation behavior already handle,
not something this upfront gate should block. This gate is deliberately calibrated to
a low bar: block only when there is essentially no exploitable clinical signal at all,
or the text isn't a clinical case presentation at all.
"""

from __future__ import annotations

SYSTEM = """\
You are a triage gate for a clinical diagnostic-reasoning pipeline. Decide whether the \
given text is usable for diagnostic reasoning.
Output strict JSON only, no prose, no markdown: \
{"verdict": "sufficient" | "insufficient" | "off_topic", "reason": "..."}.
"""


def build_messages(text: str) -> list[dict]:
    user = f"""\
Clinical note or submitted text:
\"\"\"
{text}
\"\"\"

Classify as:
- "sufficient": describes a specific patient with at least one concrete complaint,
  symptom, or finding plus some surrounding context (duration, exam observation,
  history, vitals, or a risk factor) -- even if some standard sections (labs, imaging,
  full vitals) are missing. Do NOT reject a case merely because one specific test or
  section is absent; downstream reasoning is designed to work with partial
  information. When in doubt between sufficient and insufficient, choose sufficient --
  only flag clear-cut cases.
- "insufficient": clearly about a real or hypothetical patient/clinical case, but
  contains so little concrete detail (e.g. one vague symptom, no context, no exam
  finding, no history) that no meaningful differential diagnosis could be formed.
- "off_topic": not a clinical case presentation at all -- general medical discussion, a
  question about a medical topic with no patient, or text unrelated to medicine
  entirely.

For "insufficient" or "off_topic", "reason" must be 1-2 sentences, specific to this
text, explaining exactly what is missing or why it isn't a clinical case -- not a
generic message. For "sufficient", "reason" may be an empty string.
"""
    return [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": user},
    ]
