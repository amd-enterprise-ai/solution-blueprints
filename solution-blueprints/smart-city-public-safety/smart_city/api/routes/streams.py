# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Stream status routes."""

from typing import List

from fastapi import APIRouter, HTTPException, Request
from smart_city.api.liveness import last_updated, stream_status
from smart_city.api.models import StreamResponse

router = APIRouter(tags=["streams"])


def _cache_to_response(sid: int, data: dict) -> StreamResponse:
    # The city is reported exactly as streams_metadata.yaml spells it, because that is
    # the only spelling the city filters on /alerts, /dashboard and /analytics match.
    city: str = data.get("city", "") or ""
    return StreamResponse(
        id=sid,
        location_name=data.get("location_name", ""),
        city=city or None,
        lat=data.get("lat", 0.0),
        lon=data.get("lon", 0.0),
        status=stream_status(data),
        gpu_id=int(data.get("gpu_id", 0) or 0),
        current_severity=data.get("severity", "SAFE"),
        person_count=data.get("person_count", 0),
        fps=data.get("fps", 0.0),
        latency_ms=data.get("latency_ms", 0.0),
        last_updated=last_updated(data),
    )


@router.get("/streams", response_model=List[StreamResponse])
async def list_streams(request: Request) -> List[StreamResponse]:
    """Return current status of all registered streams."""
    cache: dict = getattr(request.app.state, "density_cache", {})
    return [_cache_to_response(sid, data) for sid, data in sorted(cache.items())]


@router.get("/streams/{stream_id}", response_model=StreamResponse)
async def get_stream(stream_id: int, request: Request) -> StreamResponse:
    """Return current status of a single stream by ID."""
    cache: dict = getattr(request.app.state, "density_cache", {})
    data = cache.get(stream_id)
    if data is None:
        raise HTTPException(status_code=404, detail="Stream not found.")
    return _cache_to_response(stream_id, data)
