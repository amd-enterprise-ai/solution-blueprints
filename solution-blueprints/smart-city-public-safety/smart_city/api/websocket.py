# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""WebSocket hub: manages all real-time channel subscriptions."""

import asyncio
import json
import logging
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, Set

from fastapi import WebSocket, WebSocketDisconnect
from smart_city.observability.metrics import WEBSOCKET_CONNECTIONS

logger = logging.getLogger(__name__)

# Seconds a subscriber gets to take one message. A send only waits when the client has
# stopped reading and its buffer is full.
_SEND_TIMEOUT_S = 2.0


class WebSocketHub:
    """Manages WebSocket subscriptions across multiple named channels."""

    def __init__(self) -> None:
        self._channels: Dict[str, Set[WebSocket]] = defaultdict(set)

    async def subscribe(self, ws: WebSocket, channel: str) -> None:
        """Register a WebSocket to a named channel.

        Args:
            ws: The WebSocket connection.
            channel: Channel name (e.g. "alerts", "counts").
        """
        self._channels[channel].add(ws)
        WEBSOCKET_CONNECTIONS.labels(channel=channel).set(len(self._channels[channel]))
        logger.debug("WS subscribed to '%s'. Total: %d", channel, len(self._channels[channel]))

    async def unsubscribe(self, ws: WebSocket, channel: str) -> None:
        """Remove a WebSocket from a channel.

        Args:
            ws: The WebSocket to remove.
            channel: Channel name.
        """
        self._channels[channel].discard(ws)
        remaining = len(self._channels.get(channel, set()))
        WEBSOCKET_CONNECTIONS.labels(channel=channel).set(remaining)
        if not self._channels[channel]:
            del self._channels[channel]

    async def broadcast(self, channel: str, message: Dict[str, Any]) -> None:
        """Send a message, as JSON, to every subscriber of a channel.

        A subscriber that does not take the message within _SEND_TIMEOUT_S, or whose
        connection has failed, is closed and removed, so that one stalled client cannot
        hold up the caller.
        """
        subscribers = self._channels.get(channel)
        if not subscribers:
            return
        payload = json.dumps(message, default=str)
        dead: Set[WebSocket] = set()
        for ws in list(subscribers):
            try:
                await asyncio.wait_for(ws.send_text(payload), timeout=_SEND_TIMEOUT_S)
            except (WebSocketDisconnect, asyncio.TimeoutError, RuntimeError, OSError) as exc:
                logger.debug("WS send failed on channel '%s': %r", channel, exc)
                dead.add(ws)
        for ws in dead:
            await self.unsubscribe(ws, channel)
            try:
                # The dashboard reconnects when its socket closes.
                await asyncio.wait_for(ws.close(), timeout=_SEND_TIMEOUT_S)
            except (asyncio.TimeoutError, RuntimeError, OSError):
                # Already closed, or it does not answer. The subscriber is gone either way.
                pass

    async def broadcast_alert(self, alert) -> None:
        """Broadcast a CrowdAlert to the 'alerts' channel.

        Args:
            alert: CrowdAlert dataclass instance.
        """
        await self.broadcast(
            "alerts",
            {
                "type": "alert",
                "data": {
                    "alert_id": alert.alert_id,
                    "timestamp": alert.timestamp.isoformat(),
                    "stream_id": alert.stream_id,
                    "zone_id": alert.zone_id,
                    "zone_name": alert.zone_name,
                    "zone_type": alert.zone_type,
                    "location_name": alert.location_name,
                    "lat": alert.lat,
                    "lon": alert.lon,
                    "person_count": alert.person_count,
                    "threshold": alert.threshold,
                    "severity": alert.severity,
                    "violation_type": alert.violation_type,
                    "description": alert.description,
                    "is_auto_popup": alert.is_auto_popup,
                    "status": alert.status,
                },
            },
        )

    async def broadcast_count_update(
        self,
        stream_id: int,
        zone_id: str,
        zone_name: str,
        location_name: str,
        lat: float,
        lon: float,
        count: int,
        severity: str,
    ) -> None:
        """Broadcast a crowd count update to the 'counts' channel.

        Args:
            stream_id: Source stream identifier.
            zone_id: Zone identifier.
            zone_name: Zone display name.
            location_name: Location display name.
            lat: Latitude.
            lon: Longitude.
            count: Current person count.
            severity: Current severity string.
        """
        await self.broadcast(
            "counts",
            {
                "type": "count_update",
                "data": {
                    "stream_id": stream_id,
                    "zone_id": zone_id,
                    "zone_name": zone_name,
                    "location_name": location_name,
                    "lat": lat,
                    "lon": lon,
                    "person_count": count,
                    "severity": severity,
                    "timestamp": datetime.now(tz=timezone.utc).isoformat(),
                },
            },
        )

    async def ping_all(self) -> None:
        """Send a ping to all active WebSocket connections."""
        for channel in list(self._channels.keys()):
            await self.broadcast(channel, {"type": "ping"})
