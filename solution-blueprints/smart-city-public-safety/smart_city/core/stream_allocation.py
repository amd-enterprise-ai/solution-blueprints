# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Stream-to-city allocation and the shared streams_metadata.yaml loader.

With ``N`` active streams, entries are drawn from each city's own pool in
streams_metadata.yaml, so every active stream keeps its own coordinates and location
name.

Allocation formula (``K`` = number of unique cities):

    base = N // K
    per_city = [base, base, ..., base]
    per_city[0] += N - K * base    # remainder to the first city

A city whose pool is smaller than its share supplies what it has, and cities with
spare entries take up the shortfall. With the shipped metadata (Austin 20, Dallas 15,
Houston 15):

    N=0   -> every entry
    N=1   -> Austin 1,  Dallas 0,  Houston 0
    N=3   -> Austin 1,  Dallas 1,  Houston 1
    N=20  -> Austin 8,  Dallas 6,  Houston 6
    N=25  -> Austin 9,  Dallas 8,  Houston 8
    N=50  -> Austin 20, Dallas 15, Houston 15

Selected entries are renumbered 1..N in pipeline order (cam1..camN). Each keeps a
zone_id bound to its metadata entry, so a place has the same zone_id at every stream
count and the history stored under it stays with that place.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Iterable, Optional

import yaml

STREAMS_METADATA_ENV = "STREAMS_METADATA_FILE"
DEFAULT_STREAMS_METADATA = Path(__file__).resolve().parents[1] / "config" / "streams_metadata.yaml"


def configured_stream_count() -> int:
    """Active stream count from NUM_STREAMS, else STREAM_COUNT; 0 when unset or invalid.

    The API and simulator containers are given NUM_STREAMS; STREAM_COUNT is the
    pipeline's name for the same number.
    """
    raw = os.environ.get("NUM_STREAMS") or os.environ.get("STREAM_COUNT")
    if not raw:
        return 0
    try:
        return int(raw)
    except ValueError:
        return 0


def discover_cities_in_order(streams: Iterable[dict]) -> list[str]:
    """Return unique, non-empty city labels in order of first appearance."""
    seen: list[str] = []
    for s in streams:
        city = str(s.get("city") or "").strip()
        if city and city not in seen:
            seen.append(city)
    return seen


def compute_city_counts(stream_count: int, num_cities: int) -> list[int]:
    """Return per-city stream counts; the first city absorbs the remainder.

    Args:
        stream_count: Total number of active streams (non-negative).
        num_cities: Number of unique cities to allocate across.

    Returns:
        List of length ``num_cities`` whose entries sum to ``stream_count``
        (or to 0 when ``stream_count`` is 0 / negative).  When
        ``num_cities`` is 0 an empty list is returned.
    """
    if num_cities <= 0:
        return []
    if stream_count <= 0:
        return [0] * num_cities
    base = stream_count // num_cities
    counts = [base] * num_cities
    counts[0] += stream_count - base * num_cities
    return counts


def _with_zone_id(stream: dict) -> dict:
    """Copy a metadata entry, binding a zone_id to it when the YAML gives none."""
    entry = dict(stream)
    if not entry.get("zone_id") and entry.get("id") is not None:
        entry["zone_id"] = f"cam{entry['id']}_main"
    return entry


def apply_city_allocation(
    streams: list[dict],
    stream_count: Optional[int] = None,
) -> list[dict]:
    """Return the active entries, drawn from each city's own pool.

    Each city contributes its share of entries from its own pool, so every returned
    entry keeps its lat, lon, location_name and city. When ``stream_count`` is
    omitted it is read from the environment (see ``configured_stream_count``).

    Args:
        streams: Stream metadata dicts loaded from streams_metadata.yaml.
        stream_count: Active stream count; defaults to the environment.

    Returns:
        Shallow-copied dicts, each with a ``zone_id``. When ``stream_count`` is 0 or
        unset every entry is returned with its YAML id; otherwise
        ``min(stream_count, entries with a city)`` entries renumbered 1..N.
    """
    if not streams:
        return []
    entries = [_with_zone_id(s) for s in streams]
    sc = int(stream_count) if stream_count is not None else configured_stream_count()
    if sc <= 0:
        return entries

    cities = discover_cities_in_order(entries)
    if not cities:
        return entries

    # Per-city pools keep YAML order within each city.
    city_pools: dict[str, list[dict]] = {c: [] for c in cities}
    for s in entries:
        city = str(s.get("city") or "").strip()
        if city in city_pools:
            city_pools[city].append(s)

    counts = [min(n, len(city_pools[c])) for c, n in zip(cities, compute_city_counts(sc, len(cities)))]
    shortfall = min(sc, sum(len(pool) for pool in city_pools.values())) - sum(counts)
    while shortfall > 0:
        for i, city in enumerate(cities):
            if shortfall > 0 and counts[i] < len(city_pools[city]):
                counts[i] += 1
                shortfall -= 1

    # Renumber to 1..N so the pipeline's sequential stream ids (cam1..camN) find
    # their metadata.
    selected = [s for city, n in zip(cities, counts) for s in city_pools[city][:n]]
    for new_id, entry in enumerate(selected, start=1):
        entry["id"] = new_id
    return selected


@lru_cache(maxsize=1)
def _active_streams() -> tuple[dict, ...]:
    path = Path(os.environ.get(STREAMS_METADATA_ENV) or DEFAULT_STREAMS_METADATA)
    with path.open(encoding="utf-8") as fh:
        loaded = yaml.safe_load(fh) or {}
    if isinstance(loaded, dict):
        loaded = loaded.get("streams", [])
    return tuple(apply_city_allocation(list(loaded))) if isinstance(loaded, list) else ()


def load_active_streams() -> list[dict]:
    """Return the active streams_metadata.yaml entries, allocated as described above.

    The file is ``STREAMS_METADATA_FILE`` when set, else the copy under
    smart_city/config. It is read once per process; callers get their own copies.

    Raises:
        OSError: If the file cannot be read.
        yaml.YAMLError: If it is not valid YAML.
    """
    return [dict(s) for s in _active_streams()]


def stream_entry(sid: int, entries: dict[int, dict]) -> dict:
    """Return the entry of stream ``sid``, generating one for a stream beyond the metadata.

    A stream count above the number of entries in streams_metadata.yaml leaves streams
    without an entry. Each of those takes the city, threshold and zone type of a
    metadata entry, chosen by cycling through them, and gets a location name, zone id
    and position of its own so that map markers and reports stay distinct.

    Args:
        sid: 1-based stream id.
        entries: The metadata entries keyed by stream id.
    """
    if sid in entries:
        return entries[sid]
    if not entries:
        return {}
    template_id = ((sid - 1) % len(entries)) + 1
    entry = dict(entries[template_id])
    offset = (sid - template_id) * 0.002
    entry["id"] = sid
    entry["location_name"] = f"Camera {sid}, {entry.get('city', 'Unknown')}"
    entry["zone_id"] = f"cam{sid}_main"
    entry["lat"] = float(entry.get("lat", 0.0)) + offset
    entry["lon"] = float(entry.get("lon", 0.0)) + offset
    return entry


def load_configured_streams() -> dict[int, dict]:
    """Return an entry for every configured stream, keyed by its 1-based id: the active
    metadata entries, and a generated one for each stream the configured count adds."""
    active = {int(s["id"]): s for s in load_active_streams()}
    count = max(configured_stream_count(), len(active))
    return {sid: stream_entry(sid, active) for sid in sorted(set(active) | set(range(1, count + 1)))}
