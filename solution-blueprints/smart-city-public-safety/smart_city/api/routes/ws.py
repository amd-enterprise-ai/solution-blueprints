# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""WebSocket connection endpoints."""
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

logger = logging.getLogger(__name__)
router = APIRouter(tags=["websocket"])

_VALID_CHANNELS = {"alerts", "counts"}


def _safe_log(value: str) -> str:
    """Strip CR/LF so a path-supplied value cannot forge or inject log entries."""
    return value.replace("\r", "").replace("\n", "")


@router.websocket("/ws/{channel}")
async def ws_channel(websocket: WebSocket, channel: str) -> None:
    """Accept WebSocket connections for alerts or counts channels.

    Args:
        websocket: The incoming WebSocket connection.
        channel: Named channel: 'alerts' | 'counts'.
    """
    if channel not in _VALID_CHANNELS:
        await websocket.close(code=4004, reason="Unknown channel.")
        return

    hub = getattr(websocket.app.state, "ws_hub", None)
    if hub is None:
        await websocket.close(code=1011, reason="Hub unavailable.")
        return

    await websocket.accept()
    await hub.subscribe(websocket, channel)
    logger.debug("WS client connected: channel=%s", _safe_log(channel))
    try:
        while True:
            # Nothing is expected from the client; this waits for it to disconnect.
            await websocket.receive_text()
    except (WebSocketDisconnect, RuntimeError):
        # RuntimeError: the hub closed this connection after a failed send.
        pass
    finally:
        await hub.unsubscribe(websocket, channel)
        logger.debug("WS client disconnected: channel=%s", _safe_log(channel))
