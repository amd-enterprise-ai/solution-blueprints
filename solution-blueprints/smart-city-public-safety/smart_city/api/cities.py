# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Map zones and density-cache entries to the city labels in streams_metadata.yaml."""

from functools import lru_cache
from typing import Optional

from smart_city.core.stream_allocation import load_configured_streams


@lru_cache(maxsize=1)
def _zone_cities() -> dict[str, str]:
    """Return zone_id -> city for every configured stream, generated ones included."""
    zone_to_city: dict[str, str] = {}
    for stream in load_configured_streams().values():
        city = str(stream.get("city", "")).strip()
        zone_id = str(stream.get("zone_id") or "").strip()
        if city and zone_id:
            zone_to_city[zone_id] = city
    return zone_to_city


def zone_ids_for_city(city: Optional[str]) -> Optional[set[str]]:
    """Return the zone ids under a city label, or None when no city is given.

    An unknown label, or a city with no streams, yields an empty set, which callers
    treat as "match nothing".
    """
    if not city:
        return None
    return {zone_id for zone_id, city_name in _zone_cities().items() if city_name == city}


def stream_matches_city(stream_data: dict, city: str) -> bool:
    """Return True when a density-cache entry belongs to the city label."""
    return str(stream_data.get("city", "")).strip() == city
