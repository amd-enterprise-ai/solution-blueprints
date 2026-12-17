# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Analytics endpoints: KPIs, weekly density heatmap and crowd trends.

Hour and day buckets are in the deployment's local time zone, the same clock the
database session uses for EXTRACT and DATE_TRUNC.
"""
import logging
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import List, Literal, Optional, Set

import asyncpg
from fastapi import APIRouter, Query, Request
from smart_city.api.cities import stream_matches_city, zone_ids_for_city
from smart_city.api.liveness import live_entries
from smart_city.api.models import (
    KPIResponse,
    TrendResponse,
    TrendZone,
    WeeklyHeatmapResponse,
)
from smart_city.simulator.data_gen import LOCAL_TZ

logger = logging.getLogger(__name__)
router = APIRouter(tags=["analytics"])

RangeKey = Literal["day", "week", "month", "quarter"]

_RANGE_DAYS: dict[str, int] = {"day": 1, "week": 7, "month": 30, "quarter": 90}


async def _peak_for_range(
    *,
    pool: asyncpg.Pool,
    range_key: RangeKey,
    allowed_zone_ids: Optional[Set[str]],
) -> Optional[tuple[int, str]]:
    """Return the highest recorded crowd count and its zone over the range.

    Returns None when the query fails, so the caller can tell a failure from an
    empty range.
    """
    days = _RANGE_DAYS[range_key]
    since = datetime.now(tz=timezone.utc) - timedelta(days=days)

    # Many rows can tie at the peak; ordering by timestamp, then zone_id, keeps the
    # named zone stable between refreshes.
    query = (
        "SELECT zone_name, person_count FROM crowd_counts "
        "WHERE timestamp >= $1 "
        "ORDER BY person_count DESC, timestamp DESC, zone_id ASC LIMIT 1"
    )
    params: list = [since]
    if allowed_zone_ids is not None:
        query = (
            "SELECT zone_name, person_count FROM crowd_counts "
            "WHERE timestamp >= $1 AND zone_id = ANY($2::text[]) "
            "ORDER BY person_count DESC, timestamp DESC, zone_id ASC LIMIT 1"
        )
        params.append(sorted(allowed_zone_ids))

    try:
        async with pool.acquire() as conn:
            row = await conn.fetchrow(query, *params)
    except (asyncpg.PostgresError, OSError):
        logger.exception("KPI peak query failed for range %s days", days)
        return None

    if row is None or not row["person_count"]:
        return 0, ""
    return int(row["person_count"]), str(row["zone_name"] or "")


@router.get("/analytics/kpis", response_model=KPIResponse)
async def get_kpis(
    request: Request,
    range_key: RangeKey = Query("month", alias="range", description="day | week | month | quarter"),
    city: Optional[str] = Query(
        default=None,
        description="City label, e.g. Dallas Downtown, TX",
    ),
) -> KPIResponse:
    """Return dashboard KPI values.

    Stream counts, critical zones and latency describe the pipeline right now, so they
    ignore ``range``. The crowd peak is the highest count recorded over the range; the
    highest live stream stands in when no count above zero is recorded, and a failed
    query reports 0.
    """
    cache: dict = getattr(request.app.state, "density_cache", {})
    allowed_zone_ids = zone_ids_for_city(city)
    configured = dict(cache)
    if city:
        configured = {sid: d for sid, d in configured.items() if stream_matches_city(d, city)}

    live_values = [data for _sid, data in live_entries(configured)]

    active_critical = sum(1 for d in live_values if d.get("severity") == "CRITICAL")

    latencies = sorted(
        d["latency_ms"] for d in live_values if isinstance(d.get("latency_ms"), (int, float)) and d["latency_ms"] > 0
    )
    if latencies:
        # Nearest-rank percentile: index ceil(0.95 * n) - 1, in integer arithmetic.
        idx = (len(latencies) * 95 + 99) // 100 - 1
        p95_latency = round(latencies[idx], 1)
    else:
        p95_latency = 0.0

    peak = await _peak_for_range(
        pool=request.app.state.db_pool,
        range_key=range_key,
        allowed_zone_ids=allowed_zone_ids,
    )
    peak_count, peak_location = peak if peak is not None else (0, "")
    if peak is not None and peak_count == 0:
        # No history yet, so fall back to the highest live stream.
        for data in live_values:
            if data.get("person_count", 0) > peak_count:
                peak_count = data["person_count"]
                peak_location = data.get("location_name", "")

    return KPIResponse(
        active_critical_zones=active_critical,
        peak_crowd_count=peak_count,
        peak_crowd_location=peak_location,
        streams_live=len(live_values),
        streams_total=len(configured),
        detection_latency_p95=p95_latency,
        timestamp=datetime.now(tz=timezone.utc),
    )


@router.get("/analytics/heatmap-weekly", response_model=WeeklyHeatmapResponse)
async def get_weekly_heatmap(
    request: Request,
    city: Optional[str] = Query(
        default=None,
        description="City label, e.g. Dallas Downtown, TX",
    ),
) -> WeeklyHeatmapResponse:
    """Return a 7x24 grid of average density (0-100) over the last 30 days.

    Rows are Monday-first weekdays and columns are hours, both in the deployment's
    local time zone. A cell with no rows in that time is 0, and the current cell holds
    the average of the streams that are live now.
    """
    pool = request.app.state.db_pool
    cache: dict = getattr(request.app.state, "density_cache", {})
    allowed_zone_ids = zone_ids_for_city(city)
    now = datetime.now(tz=timezone.utc)
    local_now = now.astimezone(LOCAL_TZ)
    grid: List[List[float]] = [[0.0] * 24 for _ in range(7)]
    if allowed_zone_ids == set():
        # An unknown city, or one with no active streams, has no zones to average.
        return WeeklyHeatmapResponse(grid=grid, generated_at=now)

    cutoff = now - timedelta(days=30)
    if allowed_zone_ids is not None:
        rows = await pool.fetch(
            """
            SELECT
                ((EXTRACT(DOW FROM timestamp)::int + 6) % 7) AS mon_dow,
                EXTRACT(HOUR FROM timestamp)::int AS hour,
                AVG(density_score * 100) AS avg_density
            FROM crowd_counts
            WHERE density_score IS NOT NULL
              AND timestamp >= $1
              AND zone_id = ANY($2)
            GROUP BY mon_dow, hour
            """,
            cutoff,
            list(allowed_zone_ids),
        )
    else:
        rows = await pool.fetch(
            """
            SELECT
                ((EXTRACT(DOW FROM timestamp)::int + 6) % 7) AS mon_dow,
                EXTRACT(HOUR FROM timestamp)::int AS hour,
                AVG(density_score * 100) AS avg_density
            FROM crowd_counts
            WHERE density_score IS NOT NULL
              AND timestamp >= $1
            GROUP BY mon_dow, hour
            """,
            cutoff,
        )
    for r in rows:
        grid[int(r["mon_dow"])][int(r["hour"])] = round(float(r["avg_density"] or 0.0), 1)

    live_scores = [
        float(data["density_score"]) * 100.0
        for _sid, data in live_entries(cache)
        if not city or stream_matches_city(data, city)
    ]
    if live_scores:
        live_avg = round(sum(live_scores) / len(live_scores), 1)
        if live_avg > 0:
            grid[local_now.weekday()][local_now.hour] = live_avg

    return WeeklyHeatmapResponse(grid=grid, generated_at=now)


@router.get("/analytics/trends", response_model=TrendResponse)
async def get_trends(
    request: Request,
    range_key: RangeKey = Query("month", alias="range", description="day | week | month | quarter"),
    city: Optional[str] = Query(
        default=None,
        description="City label, e.g. Dallas Downtown, TX",
    ),
) -> TrendResponse:
    """Return the peak crowd count per zone for each hour (range=day) or each day
    (week, month, quarter). A zone with no count above zero in the range is left out.
    """
    pool = request.app.state.db_pool
    now_utc = datetime.now(tz=timezone.utc)
    local_now = now_utc.astimezone(LOCAL_TZ)
    allowed_zone_ids = zone_ids_for_city(city)

    if range_key == "day":
        # Hours start where they do on the local clock, as DATE_TRUNC cuts them, which is
        # not on the UTC hour in a zone with a half-hour offset.
        current_hour = local_now.replace(minute=0, second=0, microsecond=0).astimezone(timezone.utc)
        hour_range = [current_hour - timedelta(hours=23 - i) for i in range(24)]
        labels = [h.astimezone(LOCAL_TZ).strftime("%H:%M") for h in hour_range]

        cutoff = now_utc - timedelta(hours=24)
        if allowed_zone_ids is not None:
            rows = await pool.fetch(
                """
                SELECT
                    zone_id,
                    MAX(zone_name) AS zone_name,
                    DATE_TRUNC('hour', timestamp) AS hr,
                    MAX(person_count) AS person_count
                FROM crowd_counts
                WHERE timestamp >= $1
                  AND person_count IS NOT NULL
                  AND zone_id = ANY($2)
                GROUP BY zone_id, DATE_TRUNC('hour', timestamp)
                ORDER BY zone_id, hr ASC
                """,
                cutoff,
                list(allowed_zone_ids),
            )
        else:
            rows = await pool.fetch(
                """
                SELECT
                    zone_id,
                    MAX(zone_name) AS zone_name,
                    DATE_TRUNC('hour', timestamp) AS hr,
                    MAX(person_count) AS person_count
                FROM crowd_counts
                WHERE timestamp >= $1
                  AND person_count IS NOT NULL
                GROUP BY zone_id, DATE_TRUNC('hour', timestamp)
                ORDER BY zone_id, hr ASC
                """,
                cutoff,
            )

        zone_hours: dict = defaultdict(dict)
        zone_names: dict = {}
        for r in rows:
            zid = r["zone_id"]
            zone_hours[zid][r["hr"]] = int(r["person_count"] or 0)
            zone_names[zid] = r["zone_name"] or zid

        zones = []
        for zid, name in sorted(zone_names.items()):
            data_pts = [zone_hours[zid].get(h, 0) for h in hour_range]
            if any(v > 0 for v in data_pts):
                zones.append(
                    TrendZone(
                        zone_id=zid,
                        zone_name=name,
                        location_name=name,
                        data=data_pts,
                    )
                )

        return TrendResponse(
            zones=zones,
            labels=labels,
            range=range_key,
            generated_at=now_utc,
        )

    days = _RANGE_DAYS[range_key]
    today = local_now.date()
    date_range = [today - timedelta(days=days - 1 - i) for i in range(days)]
    labels = [d.strftime("%a %d" if range_key == "week" else "%b %d") for d in date_range]

    cutoff = now_utc - timedelta(days=days)
    if allowed_zone_ids is not None:
        rows = await pool.fetch(
            """
            SELECT
                zone_id,
                MAX(zone_name) AS zone_name,
                DATE_TRUNC('day', timestamp)::date AS day,
                MAX(person_count) AS person_count
            FROM crowd_counts
            WHERE timestamp >= $1
              AND person_count IS NOT NULL
              AND zone_id = ANY($2)
            GROUP BY zone_id, DATE_TRUNC('day', timestamp)::date
            ORDER BY zone_id, day ASC
            """,
            cutoff,
            list(allowed_zone_ids),
        )
    else:
        rows = await pool.fetch(
            """
            SELECT
                zone_id,
                MAX(zone_name) AS zone_name,
                DATE_TRUNC('day', timestamp)::date AS day,
                MAX(person_count) AS person_count
            FROM crowd_counts
            WHERE timestamp >= $1
              AND person_count IS NOT NULL
            GROUP BY zone_id, DATE_TRUNC('day', timestamp)::date
            ORDER BY zone_id, day ASC
            """,
            cutoff,
        )

    zone_days: dict = defaultdict(dict)
    zone_names = {}
    for r in rows:
        zid = r["zone_id"]
        zone_days[zid][r["day"]] = int(r["person_count"] or 0)
        zone_names[zid] = r["zone_name"] or zid

    zones = []
    for zid, name in sorted(zone_names.items()):
        data_pts = [zone_days[zid].get(d, 0) for d in date_range]
        if any(v > 0 for v in data_pts):
            zones.append(
                TrendZone(
                    zone_id=zid,
                    zone_name=name,
                    location_name=name,
                    data=data_pts,
                )
            )

    return TrendResponse(
        zones=zones,
        labels=labels,
        range=range_key,
        generated_at=now_utc,
    )
