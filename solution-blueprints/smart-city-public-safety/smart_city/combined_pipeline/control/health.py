# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Liveness check based on frame output rather than process existence.

The orchestrator process stays alive when its stream workers stall, so a probe
that only checks the process cannot tell a working pipeline from a stuck one.
This reads the stats file, in which every stream that publishes frames is stamped about
every 2 s, and fails when no stream has been stamped recently, which is what lets Kubernetes
recycle a pod whose pipeline has stopped making progress.

Exits 0 when at least one stream is producing, 1 otherwise.

    python -m combined_pipeline.control.health
"""

import json
import os
import sys
import time

from combined_pipeline.control.stats import STATUS_OFFLINE, STATUS_STARTING, stats_file

DEFAULT_STALE_AFTER_SECONDS = 60.0


def _threshold() -> float:
    try:
        configured = float(os.environ.get("PIPELINE_HEALTH_STALE_AFTER_SECONDS", ""))
    except ValueError:
        return DEFAULT_STALE_AFTER_SECONDS
    return configured if configured > 0 else DEFAULT_STALE_AFTER_SECONDS


def producing_streams(stats: dict, now: float, threshold: float) -> int:
    """Number of streams whose last stamped frame is inside the threshold.

    The orchestrator's own STARTING and OFFLINE entries are stamped too, but stand for
    streams that have published nothing.
    """
    count = 0
    for entry in stats.values():
        if not isinstance(entry, dict):
            continue
        if str(entry.get("status", "")).upper() in (STATUS_OFFLINE, STATUS_STARTING):
            continue
        try:
            stamped_at = float(entry["updated_at"])
        except (KeyError, TypeError, ValueError):
            continue
        if stamped_at > 0 and now - stamped_at <= threshold:
            count += 1
    return count


def main() -> int:
    path = stats_file()
    threshold = _threshold()
    try:
        with open(path) as handle:
            stats = json.load(handle)
    except FileNotFoundError:
        print(f"unhealthy: {path} does not exist yet")
        return 1
    except (OSError, json.JSONDecodeError) as exc:
        print(f"unhealthy: cannot read {path}: {exc}")
        return 1

    if not isinstance(stats, dict):
        print(f"unhealthy: {path} is not an object")
        return 1

    live = producing_streams(stats, time.time(), threshold)
    if live > 0:
        print(f"healthy: {live} of {len(stats)} stream(s) produced a frame within {threshold:.0f}s")
        return 0
    print(f"unhealthy: no stream produced a frame within {threshold:.0f}s ({len(stats)} tracked)")
    return 1


if __name__ == "__main__":
    sys.exit(main())
