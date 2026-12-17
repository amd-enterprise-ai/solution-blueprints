# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Threshold alert engine: converts analytics results into CrowdAlert events."""

import asyncio
import inspect
import logging
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional, Set

from smart_city.analytics.crowd.density_analyzer import CrowdDensityResult

logger = logging.getLogger(__name__)


@dataclass
class CrowdAlert:
    """A fired crowd density alert.

    Attributes:
        alert_id: UUID string uniquely identifying this alert.
        timestamp: UTC datetime when the alert was generated.
        stream_id: Source stream identifier.
        zone_id: Zone identifier string.
        zone_name: Human-readable zone name.
        zone_type: The zone type from streams_metadata.yaml, "crowd_density" by default.
        location_name: Human-readable location label.
        lat: Latitude for map rendering.
        lon: Longitude for map rendering.
        person_count: Person count at alert time.
        threshold: Configured threshold_critical for the zone.
        severity: Always "CRITICAL".
        violation_type: Always "crowd_density".
        description: Human-readable summary.
        is_auto_popup: Always True.
        status: "active"; an operator's acknowledgement is recorded on the stored row.
    """

    alert_id: str
    timestamp: datetime
    stream_id: int
    zone_id: str
    zone_name: str
    zone_type: str
    location_name: str
    lat: float
    lon: float
    person_count: int
    threshold: int
    severity: str
    violation_type: str
    description: str
    is_auto_popup: bool
    status: str = "active"


class ThresholdAlertEngine:
    """Converts analytics results into CrowdAlert events with cooldown.

    Args:
        cooldown_seconds: Minimum seconds between alerts for the same zone.
    """

    def __init__(self, cooldown_seconds: float = 60.0) -> None:
        self._cooldown_seconds = cooldown_seconds
        self._last_alert_time: Dict[str, float] = {}
        self._callbacks: List[Callable] = []
        self._pending_callbacks: Set[asyncio.Future] = set()

    def register_callback(self, callback: Callable) -> None:
        """Register a callback to be called with each new CrowdAlert.

        Args:
            callback: Function or coroutine function with signature callback(alert: CrowdAlert).
                Coroutines are scheduled on the running loop.
        """
        self._callbacks.append(callback)

    def evaluate(
        self,
        result: CrowdDensityResult,
        stream_config: Dict,
    ) -> Optional[CrowdAlert]:
        """Evaluate a result and fire an alert if criteria are met.

        Args:
            result: CrowdDensityResult to evaluate.
            stream_config: Dict with location_name, lat, lon, threshold.

        Returns:
            CrowdAlert if fired; None if SAFE or within cooldown.
        """
        if result.severity != "CRITICAL":
            return None

        now = time.time()
        zone_key = result.zone_id
        if now - self._last_alert_time.get(zone_key, 0) < self._cooldown_seconds:
            return None

        self._last_alert_time[zone_key] = now

        alert = CrowdAlert(
            alert_id=str(uuid.uuid4()),
            timestamp=datetime.now(tz=timezone.utc),
            stream_id=result.stream_id,
            zone_id=result.zone_id,
            zone_name=result.zone_name,
            zone_type=result.zone_type,
            location_name=stream_config["location_name"],
            lat=float(stream_config["lat"]),
            lon=float(stream_config["lon"]),
            person_count=result.person_count,
            threshold=stream_config["threshold"],
            severity="CRITICAL",
            violation_type=result.violation_type,
            description=f"CRITICAL alert in zone '{result.zone_name}'.",
            is_auto_popup=True,
        )

        for cb in self._callbacks:
            try:
                cb_ret = cb(alert)
                if inspect.isawaitable(cb_ret):
                    # The loop holds only a weak reference to a task, so keep one here
                    # until it finishes.
                    task = asyncio.ensure_future(cb_ret)
                    self._pending_callbacks.add(task)
                    task.add_done_callback(self._callback_done)
            except (RuntimeError, ValueError, TypeError, OSError) as exc:
                logger.error("Alert callback error: %s", exc, exc_info=True)

        return alert

    def _callback_done(self, task: asyncio.Future) -> None:
        self._pending_callbacks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            logger.error("Alert callback failed", exc_info=task.exception())
