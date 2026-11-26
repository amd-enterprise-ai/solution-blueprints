# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Small helpers shared by main.py's /chat endpoint and chat/sse.py's
/chat/stream generator: request validation and best-effort conversational-
state load/save (a failure to load/save conversational state shouldn't kill
the turn -- it only costs cross-turn references like "the first one").
"""

import logging

import as_session_client as session_client
from as_schemas import ChatRequest
from fastapi import HTTPException

log = logging.getLogger("assistant-server")

# Stored in place of an empty user turn on an image-only request, so the
# session-store transcript isn't blank for that turn.
IMAGE_TURN_PLACEHOLDER = "[image search]"

# Stored in place of the raw user message on a safety-input-blocked turn.
# The transcript is replayed back into later LLM prompts as `history`
# (classify_route, parse_bundle_intent, the responder, ...), so persisting
# the actual blocked text would keep feeding injection/abuse attempts back
# into the model on every subsequent turn instead of neutralizing them.
BLOCKED_TURN_PLACEHOLDER = "[message removed by safety filter]"


def sanitize_for_log(value: str) -> str:
    # session_id comes from the request body (user-controlled); strip CR/LF
    # before logging it so a crafted value can't inject newlines and forge
    # extra log lines.
    return value.replace("\r", "").replace("\n", "")


def validate_chat_request(req: ChatRequest) -> None:
    if not req.message and not req.image:
        raise HTTPException(status_code=400, detail="Provide 'message' and/or 'image'")
    if req.image and not req.image.startswith("data:image/"):
        raise HTTPException(
            status_code=400,
            detail="'image' must be a base64 data URI, e.g. data:image/png;base64,...",
        )


async def load_convo(session_id: str) -> dict:
    """Best-effort load of conversational state. A failure here shouldn't kill
    the turn -- degrade to an empty state (the turn just loses cross-turn
    references like 'the first one')."""
    try:
        return await session_client.get_convo(session_id)
    except Exception as exc:  # noqa: BLE001 - conversational state is non-critical
        log.warning("failed to load conversational state (%s); starting empty", exc)
        return {}


async def save_convo(session_id: str, convo: dict) -> None:
    try:
        await session_client.set_convo(session_id, convo)
    except Exception:
        log.exception("failed to persist conversational state")
