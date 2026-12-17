# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Crowd density result type and SAFE/CRITICAL grading with hysteresis."""

import math
from dataclasses import dataclass
from typing import Dict

# A zone enters CRITICAL at threshold_critical and returns to SAFE only below the release
# ratio, and either change must hold this long. Seconds, not frames, so the grade behaves
# the same at any frame rate.
SEVERITY_SWITCH_SECONDS = 3.0
SAFE_RELEASE_RATIO = 0.8


@dataclass
class CrowdDensityResult:
    """Result of crowd density analysis for a single zone.

    Attributes:
        stream_id: Source stream identifier.
        zone_id: Zone identifier string.
        zone_name: Human-readable zone name.
        zone_type: Always "crowd_density".
        person_count: Number of persons detected in the zone.
        density_score: Density from 0 to 1, person_count over the zone's peak capacity
            (see simulator.data_gen.peak_capacity_for).
        severity: "SAFE" or "CRITICAL".
        timestamp: Unix epoch at analysis time.
        violation_type: Always "crowd_density".
    """

    stream_id: int
    zone_id: str
    zone_name: str
    zone_type: str
    person_count: int
    density_score: float
    severity: str
    timestamp: float
    violation_type: str = "crowd_density"


class SeverityHysteresis:
    """Grades a zone SAFE or CRITICAL, holding the grade until a change is sustained."""

    def __init__(self) -> None:
        """Start with every zone SAFE and nothing pending."""
        self._severity: Dict[tuple, str] = {}
        # Per zone, the time since which its count has asked for the other grade.
        self._pending: Dict[tuple, float] = {}

    def grade(self, key: tuple, count: int, threshold: int, now_s: float) -> str:
        """Return the zone's severity for this sample."""
        current = self._severity.get(key, "SAFE")
        # The smallest count that keeps a CRITICAL zone CRITICAL: the release ratio of the
        # threshold, rounded up, so a count releases only when it is below that ratio.
        hold = max(1, math.ceil(threshold * SAFE_RELEASE_RATIO - 1e-9))

        if current == "CRITICAL":
            candidate = "SAFE" if count < hold else "CRITICAL"
        else:
            candidate = "CRITICAL" if count >= threshold else "SAFE"

        if candidate == current:
            self._pending.pop(key, None)
        else:
            # With two grades, a pending change is always the change to the other grade.
            since_s = self._pending.setdefault(key, now_s)
            if now_s - since_s >= SEVERITY_SWITCH_SECONDS:
                current = candidate
                del self._pending[key]

        self._severity[key] = current
        return current
