# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""The stats file the orchestrator writes for the API and the health probe.

It holds one entry per stream, keyed by the stream's 0-based index. A stream worker's
entry carries its counts, frame rate and status, stamped each time it publishes. A
stream whose worker has published nothing yet gets a placeholder from the orchestrator,
so the file names every stream from the moment the pipeline starts.
"""

from __future__ import annotations

import json
import os
from typing import Mapping

STATUS_STARTING = "STARTING"
STATUS_OFFLINE = "OFFLINE"

# A worker normally publishes within seconds of starting. One that has published nothing
# after this long has no input or cannot publish, and its stream is reported OFFLINE.
FIRST_FRAME_TIMEOUT_S = 90.0


def stats_file() -> str:
    """Path of the stats file: PIPELINE_STATS_FILE, else the path the API defaults to as well."""
    return os.environ.get("PIPELINE_STATS_FILE", "/pipeline_stats/pipeline_stats.json")


def write_json_file(path: str, snapshot: dict) -> None:
    """Replace a JSON file in one step, so a reader never sees a partial file."""
    tmp_path = path + ".tmp"
    with open(tmp_path, "w") as f:
        json.dump(snapshot, f)
    os.replace(tmp_path, path)


def stream_snapshot(
    worker_stats: Mapping[int, dict],
    stream_count: int,
    worker_started_at: Mapping[int, float],
    now: float,
    stopping: bool = False,
) -> dict[int, dict]:
    """Return the entry of every stream: its worker's latest stats, or a placeholder.

    The placeholder is STARTING while the models compile and for FIRST_FRAME_TIMEOUT_S
    after the stream's worker starts, and OFFLINE after that or once the pipeline is
    stopping. It is stamped with now, so the API can tell a pipeline that is still
    starting from one that stopped while it was.
    """
    snapshot: dict[int, dict] = {}
    for stream_id in range(stream_count):
        entry = worker_stats.get(stream_id)
        if entry is None:
            started_at = worker_started_at.get(stream_id)
            waiting = not stopping and (started_at is None or now - started_at < FIRST_FRAME_TIMEOUT_S)
            entry = {"status": STATUS_STARTING if waiting else STATUS_OFFLINE, "updated_at": now}
        snapshot[stream_id] = entry
    return snapshot
