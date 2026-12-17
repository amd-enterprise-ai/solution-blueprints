# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Crowd analytics sub-package."""
from smart_city.analytics.crowd.density_analyzer import (
    CrowdDensityResult,
    SeverityHysteresis,
)

__all__ = ["CrowdDensityResult", "SeverityHysteresis"]
