# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Step 0 – Intake Sufficiency / Guardrail Gate

Runs before Step 1. A single LLM call classifies the raw submitted text as
"sufficient" (proceed with the full 14-step pipeline), "insufficient" (a
clinical case, but too sparse to reason over), or "off_topic" (not a clinical
case at all -- the basic guardrail).

Fails open: any internal error (LLM unreachable, malformed/unparseable
response, an unexpected verdict string, or the gate disabled via config) is
treated identically to "sufficient" -- this check must never be the reason a
real user's request is blocked. Mirrors the fallback philosophy already used
by step6_graph_context.py (Neo4j failure -> empty hints, pipeline proceeds)
and step7_candidates.py (LLM parse failure -> fallback candidates, pipeline
proceeds). Deliberately departs from step5/step7's own habit of only
catching ValueError -- this gate catches ANY exception from its own LLM call
(not just LLMError/ValueError), since real httpx transport failures (e.g.
RemoteProtocolError on a mid-response disconnect, which a real medgemma/vLLM
backend produces under load) are not subclasses of either and must fail open
too, not surface as a 500 to the user.
"""

from __future__ import annotations

import logging
from typing import Optional

from app.clients.llm_client import LLMClient
from app.config import settings
from app.prompts import intake_gate as gate_prompt
from app.schemas import IntakeGateResult, IntakeGateVerdict

logger = logging.getLogger(__name__)

_REJECTION_VERDICTS = {"insufficient", "off_topic"}
_DEFAULT_REASON = "The submitted text could not be analyzed."


async def check_intake_sufficiency(text: str, client: LLMClient) -> Optional[IntakeGateResult]:
    """
    Returns None when the pipeline should proceed normally (sufficient, gate
    disabled, or the gate itself failed). Returns an IntakeGateResult only
    for an actual "insufficient"/"off_topic" rejection.
    """
    if not settings.sufficiency_gate_enabled:
        return None

    messages = gate_prompt.build_messages(text)

    try:
        raw = await client.chat_json(
            messages,
            temperature=0.0,
            max_tokens=256,
            timeout=settings.sufficiency_gate_timeout,
            # No retries: the gate fails open, so a retry would only add latency. This
            # keeps sufficiency_gate_timeout (~15s) a hard bound on the gate.
            max_retries=0,
            trace_name="step0_intake_gate",
        )
    except Exception as exc:
        # Fail open on ANY gate-internal failure: an internal error in this safety check must
        # never be the reason a real request is blocked. `except (LLMError, ValueError)` alone
        # would miss httpx transport failures (e.g. RemoteProtocolError on a mid-response
        # disconnect) that a real medgemma backend produces under load, and those would surface
        # as a 500.
        logger.warning("[IntakeGate] Gate check failed, failing open: %s", exc)
        return None

    verdict = raw.get("verdict") if isinstance(raw, dict) else None
    if not isinstance(verdict, str) or verdict not in _REJECTION_VERDICTS:
        # Covers "sufficient", missing, and any malformed/unhashable/unexpected value -- fail open either way.
        return None

    reason = str(raw.get("reason", "")).strip() or _DEFAULT_REASON
    logger.info("[IntakeGate] Rejected input: verdict=%s", verdict)
    logger.debug("[IntakeGate] Rejection reason: %s", reason)
    return IntakeGateResult(verdict=IntakeGateVerdict(verdict), reason=reason)
