# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Synthetic crowd counts for the simulator seed, and the density score the seed and the
API share.
"""

import math
import os
import random
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

# Peak occupancy sits just above the CRITICAL threshold, so generated counts cross it at
# busy hours and stay under it otherwise.
PEAK_CAPACITY_HEADROOM = 1.2

# Timestamps are stored in UTC, but "morning rush" and "day of week" only mean anything on
# the clock the zone is on. The hour-of-day model here and the recurring-pattern queries
# both read that clock, so a peak reported at 18:00 is 18:00 where the camera is.
LOCAL_TZ_NAME = os.environ.get("LOCAL_TIMEZONE", "America/Chicago")
LOCAL_TZ = ZoneInfo(LOCAL_TZ_NAME)


def peak_capacity_for(threshold_critical: int) -> int:
    """Return the density-scoring capacity implied by a zone's CRITICAL threshold."""
    return max(1, round(threshold_critical * PEAK_CAPACITY_HEADROOM))


@dataclass
class ZoneSpec:
    """Specification for a single surveillance zone used by the simulator.

    Attributes:
        stream_id: Numeric ID of the parent camera stream.
        zone_id: Unique string identifier for the zone.
        zone_name: Human-readable zone name.
        zone_type: Always "crowd_density".
        threshold_critical: Headcount that triggers a CRITICAL alert.
        location_name: Human-readable location label.
        lat: WGS-84 latitude.
        lon: WGS-84 longitude.
        peak_capacity: Maximum expected occupancy (for density scoring).
        city: City label, e.g. "Austin Downtown, TX".
    """

    stream_id: int
    zone_id: str
    zone_name: str
    zone_type: str
    threshold_critical: int
    location_name: str
    lat: float
    lon: float
    peak_capacity: int = 0  # 0 means derive from threshold_critical
    city: str = ""

    def __post_init__(self) -> None:
        """Derive the density-scoring capacity when it was not supplied."""
        if self.peak_capacity <= 0:
            self.peak_capacity = peak_capacity_for(self.threshold_critical)


def zones_from_streams(streams: list[dict]) -> list[ZoneSpec]:
    """Return one ZoneSpec per entry from ``core.stream_allocation.load_active_streams``."""
    zones = []
    for s in streams:
        name = s.get("location_name") or f"Camera {s['id']}"
        zones.append(
            ZoneSpec(
                stream_id=int(s["id"]),
                zone_id=str(s["zone_id"]),
                zone_name=name,
                zone_type=s.get("zone_type", "crowd_density"),
                threshold_critical=int(s.get("threshold_critical", 15)),
                location_name=name,
                lat=float(s.get("lat", 0.0)),
                lon=float(s.get("lon", 0.0)),
                city=str(s.get("city", "")),
            )
        )
    return zones


def _crowd_count(now: datetime, zone: ZoneSpec, rng: random.Random) -> int:
    """Generate a synthetic crowd count for a zone at a given time.

    Models diurnal and weekly patterns with Gaussian noise.

    Args:
        now: Timezone-aware time to generate the count for.
        zone: Zone whose peak_capacity scales the count.
        rng: Random source; seed it for reproducible output.

    Returns:
        Non-negative integer crowd count.
    """
    # crowd_density: diurnal pattern, on the zone's local clock
    local = now.astimezone(LOCAL_TZ)
    hour = local.hour + local.minute / 60.0
    weekday = local.weekday()  # 0=Monday, 6=Sunday

    # Peak hours: 8-10 am, 12-2 pm, 5-7 pm; weekend slightly shifted
    if weekday >= 5:
        base_peak = zone.peak_capacity * 0.85
        morning_peak = 0.5 * math.exp(-0.5 * ((hour - 11) / 2) ** 2)
        evening_peak = 0.8 * math.exp(-0.5 * ((hour - 15) / 2.5) ** 2)
    else:
        base_peak = zone.peak_capacity
        morning_peak = 0.7 * math.exp(-0.5 * ((hour - 9) / 1.5) ** 2)
        midday_peak = 0.5 * math.exp(-0.5 * ((hour - 13) / 1.5) ** 2)
        evening_peak = 0.9 * math.exp(-0.5 * ((hour - 18) / 2) ** 2)
        morning_peak = max(morning_peak, midday_peak)

    diurnal = max(morning_peak, evening_peak)
    mean_count = base_peak * diurnal
    noise = rng.gauss(0, max(5, mean_count * 0.15))
    count = int(max(0, mean_count + noise))
    return count


def _density_score(count: int, peak_capacity: int) -> float:
    """Calculate a 0 to 1 density score.

    Args:
        count: Observed crowd count.
        peak_capacity: Maximum expected occupancy for the zone.

    Returns:
        Float in [0.0, 1.0], clamped to that range.
    """
    if peak_capacity <= 0:
        return 0.0
    return round(min(1.0, count / peak_capacity), 4)
