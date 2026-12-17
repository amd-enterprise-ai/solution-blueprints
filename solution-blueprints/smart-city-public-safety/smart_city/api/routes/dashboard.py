# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Dashboard map data routes."""
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

import yaml
from fastapi import APIRouter, Request
from smart_city.api.cities import stream_matches_city
from smart_city.api.liveness import STATUS_LIVE, live_entries, stream_status
from smart_city.api.models import (
    CameraMarker,
    HotspotConfigResponse,
    HotspotMainLocation,
    HotspotMapCity,
    HotspotSeverityStyle,
    HotspotTooltipConfig,
    MapDataResponse,
)
from smart_city.core.stream_allocation import load_active_streams

router = APIRouter(tags=["dashboard"])

# The path the frontend gateway proxies to MediaMTX's WHEP endpoint.
_WEBRTC_BASE_URL = "/webrtc"


@lru_cache(maxsize=1)
def _load_hotspot_config() -> dict[str, Any]:
    """Load map, hotspot style and tooltip config from config/hotspots.yaml."""
    cfg_path = Path(__file__).resolve().parents[2] / "config" / "hotspots.yaml"
    if not cfg_path.exists():
        return {}
    with cfg_path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def _webrtc_whep_url(stream_id: int, suffix: str) -> str:
    """Build WHEP URL for the currently available MediaMTX stream path."""
    return f"{_WEBRTC_BASE_URL}/cam{stream_id}{suffix}/whep"


def _preferred_stream_suffix(data: dict[str, Any]) -> str:
    """Return the WHEP path suffix: the paired output (detections and density side by
    side) when the pipeline publishes one, so each camera needs one WebRTC connection,
    else the detection output.
    """
    if data.get("paired_published", False):
        return "_paired"
    return "_detection"


def _style_for(severity: str) -> dict[str, Any]:
    """Return marker display style for SAFE/CRITICAL."""
    cfg = _load_hotspot_config()
    styles = cfg.get("hotspot_style", {})
    key = "critical" if severity == "CRITICAL" else "safe"
    return styles.get(key, {"color": "#22C55E", "radius": 6, "pulse": False})


def _tooltip_cfg() -> dict[str, Any]:
    cfg = _load_hotspot_config()
    return cfg.get("tooltip", {"width": 220, "aspect_ratio": "16/9"})


@router.get("/dashboard/map", response_model=MapDataResponse)
async def get_map_data(
    request: Request,
    city: Optional[str] = None,
) -> MapDataResponse:
    """Return all camera markers with live severity for the city map."""
    cache = getattr(request.app.state, "density_cache", {})
    markers = []
    cache_items = list(cache.items())
    if city:
        cache_items = [(stream_id, data) for stream_id, data in cache_items if stream_matches_city(data, city)]
    for stream_id, data in cache_items:
        style = _style_for(data.get("severity", "SAFE"))
        tooltip = _tooltip_cfg()
        marker_status = stream_status(data)
        markers.append(
            CameraMarker(
                stream_id=stream_id,
                location_name=data.get("location_name", ""),
                lat=data.get("lat", 0.0),
                lon=data.get("lon", 0.0),
                severity=data.get("severity", "SAFE"),
                zone_type=data.get("zone_type", "crowd_density"),
                violation_type=data.get("violation_type"),
                person_count=data.get("person_count", 0),
                threshold=data.get("threshold", 200),
                # A camera only auto-popups on a severity backed by current data.
                is_auto_popup=data.get("severity") == "CRITICAL" and marker_status == STATUS_LIVE,
                stream_status=marker_status,
                webrtc_whep_url=_webrtc_whep_url(
                    stream_id,
                    _preferred_stream_suffix(data),
                ),
                marker_color=style.get("color"),
                marker_radius=int(style.get("radius", 6)),
                marker_pulse=bool(style.get("pulse", False)),
                tooltip_width=int(tooltip.get("width", 220)),
                tooltip_aspect_ratio=str(tooltip.get("aspect_ratio", "16/9")),
            )
        )
    # Every configured camera stays on the map so the operator still sees its
    # position and real status, but only cameras with current data count as active
    # criticals.
    critical = [m for m in markers if m.severity == "CRITICAL" and m.stream_status == STATUS_LIVE]
    return MapDataResponse(
        cameras=markers,
        timestamp=datetime.now(tz=timezone.utc),
        active_critical_count=len(critical),
    )


@router.get("/dashboard/auto-popup")
async def get_auto_popup(
    request: Request,
    city: Optional[str] = None,
):
    """Return only streams currently triggering auto-popup.

    Restricted to streams with current data.
    """
    cache = getattr(request.app.state, "density_cache", {})
    cache_items = live_entries(cache)
    if city:
        cache_items = [(sid, d) for sid, d in cache_items if stream_matches_city(d, city)]
    return [
        CameraMarker(
            stream_id=sid,
            location_name=d.get("location_name", ""),
            lat=d.get("lat", 0.0),
            lon=d.get("lon", 0.0),
            severity="CRITICAL",
            zone_type=d.get("zone_type", "crowd_density"),
            violation_type=d.get("violation_type"),
            person_count=d.get("person_count", 0),
            threshold=d.get("threshold", 200),
            is_auto_popup=True,
            stream_status=stream_status(d),
            webrtc_whep_url=_webrtc_whep_url(
                sid,
                _preferred_stream_suffix(d),
            ),
            marker_color=_style_for("CRITICAL").get("color"),
            marker_radius=int(_style_for("CRITICAL").get("radius", 10)),
            marker_pulse=bool(_style_for("CRITICAL").get("pulse", True)),
            tooltip_width=int(_tooltip_cfg().get("width", 220)),
            tooltip_aspect_ratio=str(_tooltip_cfg().get("aspect_ratio", "16/9")),
        )
        for sid, d in cache_items
        if d.get("severity") == "CRITICAL"
    ]


@router.get("/dashboard/hotspot-config", response_model=HotspotConfigResponse)
async def get_hotspot_config() -> HotspotConfigResponse:
    """Return configured map coordinates and hotspot display options."""
    cfg = _load_hotspot_config()
    cities = [
        HotspotMapCity(
            label=str(item.get("label", "Austin Downtown, TX")),
            center=list(item.get("center", [30.2672, -97.7431])),
            zoom=int(item.get("zoom", 13)),
        )
        for item in cfg.get("cities", [])
    ]
    if not cities:
        cities = [
            HotspotMapCity(
                label="Austin Downtown, TX",
                center=[30.2672, -97.7431],
                zoom=13,
            )
        ]
    main_locations = [
        HotspotMainLocation(
            id=str(item.get("id", "austin_downtown")),
            label=str(item.get("label", "Austin Downtown, TX")),
            center=list(item.get("center", [30.2672, -97.7431])),
            zoom=int(item.get("zoom", 13)),
        )
        for item in cfg.get("main_locations", [])
    ]
    if not main_locations:
        main_locations = [
            HotspotMainLocation(
                id="austin_downtown",
                label="Austin Downtown, TX",
                center=[30.2672, -97.7431],
                zoom=13,
            )
        ]
    styles = {
        key: HotspotSeverityStyle(
            color=str(val.get("color", "#22C55E")),
            radius=int(val.get("radius", 6)),
            pulse=bool(val.get("pulse", False)),
        )
        for key, val in cfg.get("hotspot_style", {}).items()
    }
    if "critical" not in styles:
        styles["critical"] = HotspotSeverityStyle(color="#ED1C24", radius=10, pulse=True)
    if "safe" not in styles:
        styles["safe"] = HotspotSeverityStyle(color="#22C55E", radius=6, pulse=False)
    tooltip_raw = cfg.get("tooltip", {})
    tooltip = HotspotTooltipConfig(
        width=int(tooltip_raw.get("width", 220)),
        aspect_ratio=str(tooltip_raw.get("aspect_ratio", "16/9")),
    )
    return HotspotConfigResponse(
        cities=cities,
        main_locations=main_locations,
        styles=styles,
        tooltip=tooltip,
    )


def _city_ids_by_label() -> dict[str, str]:
    """Map each hotspots.yaml main location label to its id (e.g. austin_downtown)."""
    return {
        str(loc.get("label", "")): str(loc["id"])
        for loc in _load_hotspot_config().get("main_locations", [])
        if loc.get("id")
    }


@lru_cache(maxsize=1)
def _locations_by_city() -> dict[str, list[dict]]:
    """Return the active zones grouped by city id as ordered ``{zone_id, label}`` lists."""
    city_ids = _city_ids_by_label()
    grouped: dict[str, list[dict]] = {}
    seen: set[str] = set()
    for s in load_active_streams():
        city_id = city_ids.get(str(s.get("city", "")), "")
        zone_id = s.get("zone_id")
        if not city_id or not zone_id or zone_id in seen:
            continue
        seen.add(zone_id)
        grouped.setdefault(city_id, []).append({"zone_id": zone_id, "label": s.get("location_name", zone_id)})
    return grouped


@router.get("/dashboard/locations")
async def get_locations_by_city(
    request: Request,
    city_id: Optional[str] = None,
) -> dict:
    """Return stream locations grouped by city_id from streams_metadata.yaml.

    Also includes synthesised streams (beyond the YAML pool size) from the
    live density_cache so the location dropdown stays complete when
    STREAM_COUNT exceeds the number of YAML entries.

    Args:
        city_id: Optional filter, e.g. ``austin_downtown``.  Returns all
            cities when omitted.

    Returns:
        Dict mapping city_id to list of ``{zone_id, label}`` objects.
    """
    # Copy the lists so appending does not change the cached result.
    data: dict[str, list[dict]] = {k: list(v) for k, v in _locations_by_city().items()}
    city_ids = _city_ids_by_label()

    cache: dict = getattr(request.app.state, "density_cache", {})
    for sid, stream_data in sorted(cache.items()):
        cid = city_ids.get(str(stream_data.get("city", "")).strip(), "")
        if not cid:
            continue
        zone_id = str(stream_data.get("zone_id", "")).strip() or f"cam{sid}_main"
        if any(e["zone_id"] == zone_id for e in data.get(cid, [])):
            continue
        data.setdefault(cid, []).append(
            {
                "zone_id": zone_id,
                "label": str(stream_data.get("location_name", zone_id)).strip(),
            }
        )

    if city_id:
        return {city_id: data.get(city_id, [])}
    return data
