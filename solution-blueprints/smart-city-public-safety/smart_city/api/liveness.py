# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Stream status derived from the pipeline's own write times.

Every entry in ``app.state.density_cache`` carries the ``updated_at`` (epoch seconds) the
pipeline stamped it with, and the ``status`` the pipeline reported. Routes ask this
module what that makes the stream now:

- LIVE: the pipeline stamped it within the staleness window.
- STARTING: the pipeline is running and the stream has not published a frame yet, or
  the pipeline has not reported at all and is still within its start grace period.
- STALE: the last stamp is older than the staleness window, so the values are frozen.
- OFFLINE: the pipeline reported that the stream stopped, or never reported it.

Only LIVE streams count in KPIs, alerts and severity totals.
"""

import os
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

STATUS_LIVE = "LIVE"
STATUS_STALE = "STALE"
STATUS_OFFLINE = "OFFLINE"
STATUS_STARTING = "STARTING"

# The pipeline stamps each stream about every 2 s while frames flow, so this allows
# several missed stamps before a stream reads as stale.
DEFAULT_STALE_AFTER_SECONDS = 15.0

_STALE_ENV_VAR = "STREAM_STALE_AFTER_SECONDS"

# How long the API reports STARTING for a pipeline that has written no stats yet. The
# pipeline writes them as soon as its process starts, so this covers scheduling the pod
# and pulling its image.
PIPELINE_START_GRACE_SECONDS = 900.0


def stale_after_seconds() -> float:
    """Seconds without a producer write after which a stream counts as stale."""
    try:
        configured = float(os.environ.get(_STALE_ENV_VAR, ""))
    except ValueError:
        return DEFAULT_STALE_AFTER_SECONDS
    return configured if configured > 0 else DEFAULT_STALE_AFTER_SECONDS


def write_time(entry: Dict) -> Optional[float]:
    """Epoch seconds of the last producer write, or None when it was never stamped."""
    try:
        stamp = float(entry["updated_at"])
    except (KeyError, TypeError, ValueError):
        return None
    return stamp if stamp > 0 else None


def last_updated(entry: Dict) -> Optional[datetime]:
    """Producer write time as UTC, or None when unknown."""
    stamp = write_time(entry)
    if stamp is None:
        return None
    return datetime.fromtimestamp(stamp, tz=timezone.utc)


def is_fresh(entry: Dict, now: Optional[float] = None) -> bool:
    """True when the entry was written inside the staleness window.

    This is recency only. An unstamped entry is never fresh.
    """
    stamp = write_time(entry)
    if stamp is None:
        return False
    reference = time.time() if now is None else now
    return reference - stamp <= stale_after_seconds()


def stream_status(entry: Dict, now: Optional[float] = None) -> str:
    """Status for a cache entry, from the status it was reported with and how recent it is.

    OFFLINE holds however old the entry is. STARTING only holds while the entry is fresh:
    a pipeline that stopped while starting no longer refreshes it.
    """
    reported = str(entry.get("status", "") or "").upper()
    if reported == STATUS_OFFLINE:
        return STATUS_OFFLINE
    if not is_fresh(entry, now=now):
        return STATUS_STALE
    return STATUS_STARTING if reported == STATUS_STARTING else STATUS_LIVE


def is_live(entry: Dict, now: Optional[float] = None) -> bool:
    """True when the entry is reported LIVE, meaning recent pipeline output."""
    return stream_status(entry, now=now) == STATUS_LIVE


def live_entries(cache: Dict[int, Dict], now: Optional[float] = None) -> List[Tuple[int, Dict]]:
    """Cache entries that count in KPIs and severity totals: the LIVE ones."""
    return [(sid, data) for sid, data in cache.items() if is_live(data, now=now)]


def awaiting_pipeline_status(silent_for_seconds: Optional[float]) -> str:
    """Status of a stream the pipeline has no entry for.

    silent_for_seconds is how long the pipeline has written no stats at all, or None when
    it is writing them and leaves this stream out.
    """
    if silent_for_seconds is not None and silent_for_seconds < PIPELINE_START_GRACE_SECONDS:
        return STATUS_STARTING
    return STATUS_OFFLINE
