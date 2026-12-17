# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Tool execution handlers for GAIA-backed multi-agent reporting."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from smart_city.analytics.crowd.pattern_analyzer import HistoricalPatternAnalyzer
from smart_city.simulator.data_gen import LOCAL_TZ_NAME

DEFAULT_LOOKBACK_HOURS = 24
MAX_LOOKBACK_HOURS = 720

# Rows returned for the agent to quote; window totals are aggregated separately.
_ROW_SAMPLE_LIMIT = 50

# Hourly buckets returned for the trend narrative.
_TREND_BUCKET_LIMIT = 240

_PATTERN_ROW_LIMIT = 20
_PATTERN_LOOKBACK_DAYS = 30

_SOP_TOP_K = 5

_NUMBER_RE = re.compile(r"-?\d+(?:\.\d+)?")


def parse_hours(raw: Any, default: int = DEFAULT_LOOKBACK_HOURS) -> int:
    """Read a lookback in hours, clamped to 1-``MAX_LOOKBACK_HOURS``.

    Takes a number, or text that holds one such as ``"24h"``; anything else gives the
    default.
    """
    match = _NUMBER_RE.search(str(raw)) if raw is not None else None
    hours = int(float(match.group())) if match else default
    return max(1, min(hours, MAX_LOOKBACK_HOURS))


def source_label(metadata: Any) -> str:
    """Return the document a chunk came from, without its directory or extension."""
    try:
        source = str(json.loads(str(metadata or "{}")).get("source", ""))
    except (AttributeError, TypeError, ValueError):
        source = ""
    return Path(source).stem or "unknown source"


def _resolve_window(args: dict[str, Any]) -> tuple[datetime, datetime]:
    """Return the (start, end) UTC window for a tool call.

    ``from_ts`` and ``to_ts`` are the report's ISO dates, read as whole UTC days with
    ``to_ts`` inclusive. Without them the window is the last ``hours`` hours.

    Raises:
        ValueError: ``from_ts`` or ``to_ts`` is not an ISO date.
    """
    now = datetime.now(timezone.utc)
    from_raw, to_raw = args.get("from_ts"), args.get("to_ts")
    if from_raw and to_raw:
        start = datetime.combine(date.fromisoformat(str(from_raw)), time.min, tzinfo=timezone.utc)
        end = datetime.combine(date.fromisoformat(str(to_raw)), time.min, tzinfo=timezone.utc) + timedelta(days=1)
        return start, min(end, now)
    return now - timedelta(hours=parse_hours(args.get("hours"))), now


async def execute_tool(
    *,
    tool_name: str,
    args: dict[str, Any],
    db_pool: Optional[Any],
    vector_store: Optional[Any],
    embedder: Optional[Any],
) -> str:
    """Execute one tool call and return its JSON result."""
    if tool_name == "get_zone_alerts":
        return await _get_zone_alerts(db_pool=db_pool, args=args)
    if tool_name == "get_density_trends":
        return await _get_density_trends(db_pool=db_pool, args=args)
    if tool_name == "get_historical_patterns":
        return await _get_historical_patterns(db_pool=db_pool, args=args)
    if tool_name == "search_sop_documents":
        # The embedding request and the Milvus search are blocking calls.
        return await asyncio.to_thread(
            _search_sop_documents,
            vector_store=vector_store,
            embedder=embedder,
            args=args,
        )
    return json.dumps({"error": f"Unknown tool: {tool_name}"})


async def _window_totals(
    *,
    conn: Any,
    table: str,
    zone_id: str,
    start: datetime,
    end: datetime,
) -> dict[str, Any]:
    """Aggregate the whole window, so totals are not limited to the row sample.

    ``crowd_counts`` holds one observation per sample interval, not alerts, so its row
    count is reported as ``total_observations`` and ``total_alerts`` stays zero.
    """
    query = (
        "SELECT COUNT(*) AS total, MIN(person_count) AS min_count, MAX(person_count) AS max_count, "
        "MIN(timestamp) AS first_ts, MAX(timestamp) AS last_ts, "
        "COUNT(*) FILTER (WHERE severity = 'CRITICAL') AS critical_count, "
        "COUNT(*) FILTER (WHERE severity = 'SAFE') AS safe_count "
        f"FROM {table} WHERE zone_id=$1 AND timestamp >= $2 AND timestamp < $3"  # noqa: S608
    )
    row = await conn.fetchrow(query, zone_id, start, end)
    if row is None or not row["total"]:
        return {}

    critical = int(row["critical_count"] or 0)
    is_alerts = table == "crowd_alerts"
    totals = {
        "zone_id": zone_id,
        "total_alerts": int(row["total"]) if is_alerts else 0,
        "min_person_count": int(row["min_count"] or 0),
        "max_person_count": int(row["max_count"] or 0),
        "first_timestamp": str(row["first_ts"]),
        "latest_timestamp": str(row["last_ts"]),
        "severity_observed": "CRITICAL" if critical else "SAFE",
        "severity_counts": {"CRITICAL": critical, "SAFE": int(row["safe_count"] or 0)},
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
    }
    if not is_alerts:
        totals["total_observations"] = int(row["total"])
    return totals


def _no_data_totals(zone_id: str, start: datetime, end: datetime) -> dict[str, Any]:
    """Totals for a window with neither alerts nor observations."""
    return {
        "zone_id": zone_id,
        "total_alerts": 0,
        "total_observations": 0,
        "severity_observed": "NO_DATA",
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
    }


async def _get_zone_alerts(*, db_pool: Optional[Any], args: dict[str, Any]) -> str:
    """Return alert rows and whole-window totals for a zone.

    When the window has no alerts, returns ``crowd_counts`` observations instead, so a
    quiet zone still has data to report.
    """
    if db_pool is None:
        return json.dumps({"rows": [], "note": "db_pool unavailable"})

    zone_id = str(args.get("zone_id", ""))
    start, end = _resolve_window(args)

    alert_query = (
        "SELECT timestamp, zone_name, zone_type, violation_type, "
        "person_count, threshold, severity, description "
        "FROM crowd_alerts "
        "WHERE zone_id=$1 AND timestamp >= $2 AND timestamp < $3 "
        f"ORDER BY timestamp DESC LIMIT {_ROW_SAMPLE_LIMIT}"
    )
    async with db_pool.acquire() as conn:
        rows = await conn.fetch(alert_query, zone_id, start, end)
        totals = await _window_totals(
            conn=conn,
            table="crowd_alerts",
            zone_id=zone_id,
            start=start,
            end=end,
        )

    if rows:
        payload = [
            {
                "timestamp": str(row["timestamp"]),
                "zone_name": row["zone_name"],
                "zone_type": row["zone_type"],
                "violation_type": row["violation_type"],
                "person_count": row["person_count"],
                "threshold": row["threshold"],
                "severity": row["severity"],
                "description": row["description"],
            }
            for row in rows
        ]
        totals["source"] = "crowd_alerts"
        totals["sampled_rows"] = len(payload)
        return json.dumps({"rows": payload, "totals": totals})

    counts_query = (
        "SELECT timestamp, zone_name, person_count, density_score, severity "
        "FROM crowd_counts "
        "WHERE zone_id=$1 AND timestamp >= $2 AND timestamp < $3 "
        f"ORDER BY timestamp DESC LIMIT {_ROW_SAMPLE_LIMIT}"
    )
    async with db_pool.acquire() as conn:
        count_rows = await conn.fetch(counts_query, zone_id, start, end)
        totals = await _window_totals(
            conn=conn,
            table="crowd_counts",
            zone_id=zone_id,
            start=start,
            end=end,
        )

    if not count_rows:
        return json.dumps(
            {
                "rows": [],
                "totals": _no_data_totals(zone_id, start, end),
                "note": (
                    f"No alerts or observations recorded for zone '{zone_id}' "
                    f"between {start.strftime('%Y-%m-%d %H:%M')} UTC and "
                    f"{end.strftime('%Y-%m-%d %H:%M')} UTC."
                ),
            }
        )

    payload = [
        {
            "timestamp": str(row["timestamp"]),
            "zone_name": row["zone_name"],
            "zone_type": None,
            "violation_type": None,
            "person_count": row["person_count"],
            "threshold": None,
            "severity": row["severity"],
            "description": (
                f"Observation: {row['person_count']} persons, "
                f"density {float(row['density_score'] or 0):.2f}, severity {row['severity']}"
            ),
        }
        for row in count_rows
    ]
    totals["source"] = "crowd_counts"
    totals["sampled_rows"] = len(payload)
    return json.dumps(
        {
            "rows": payload,
            "totals": totals,
            "note": "No alerts in the window; showing crowd-count observations.",
        }
    )


async def _get_density_trends(*, db_pool: Optional[Any], args: dict[str, Any]) -> str:
    """Return hourly density aggregates for a zone."""
    if db_pool is None:
        return json.dumps({"rows": [], "note": "db_pool unavailable"})

    zone_id = str(args.get("zone_id", ""))
    start, end = _resolve_window(args)

    query = (
        "SELECT date_trunc('hour', timestamp) AS hour_bucket, "
        "AVG(person_count) AS avg_count, MAX(person_count) AS peak_count, "
        "AVG(density_score) AS avg_density "
        "FROM crowd_counts "
        "WHERE zone_id=$1 AND timestamp >= $2 AND timestamp < $3 "
        "GROUP BY hour_bucket "
        # Most recent buckets: a long window holds far more than the cap. One more than
        # the cap is asked for, to tell a window that was cut from one that just fits.
        "ORDER BY hour_bucket DESC "
        f"LIMIT {_TREND_BUCKET_LIMIT + 1}"
    )
    async with db_pool.acquire() as conn:
        rows = await conn.fetch(query, zone_id, start, end)

    # Queried newest-first for the cap; presented oldest-first for the narrative.
    payload = [
        {
            "hour_bucket": str(row["hour_bucket"]),
            "avg_count": float(row["avg_count"] or 0.0),
            "peak_count": int(row["peak_count"] or 0),
            "avg_density": float(row["avg_density"] or 0.0),
        }
        for row in reversed(rows[:_TREND_BUCKET_LIMIT])
    ]
    truncated = len(rows) > _TREND_BUCKET_LIMIT
    return json.dumps({"zone_id": zone_id, "rows": payload, "truncated_to_recent_hours": truncated})


async def _get_historical_patterns(*, db_pool: Optional[Any], args: dict[str, Any]) -> str:
    """Return recurring weekly crowd patterns for a zone, on the zone's local clock.

    Reads ``recurring_patterns``, which the API refreshes every six hours; when it has no
    rows for the zone, analyses the zone's last ``_PATTERN_LOOKBACK_DAYS`` days directly. The
    database session runs in ``LOCAL_TZ_NAME``, so days and hours are local time, and every
    row names that time zone.
    """
    if db_pool is None:
        return json.dumps({"rows": [], "note": "db_pool unavailable"})

    zone_id = str(args.get("zone_id", ""))
    async with db_pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT zone_name, pattern_description, frequency, peak_day, "
            "peak_hour_start, peak_hour_end, avg_count, occurrences, last_updated "
            "FROM recurring_patterns "
            "WHERE zone_id=$1 "
            "ORDER BY occurrences DESC, last_updated DESC "
            f"LIMIT {_PATTERN_ROW_LIMIT}",
            zone_id,
        )

    if not rows:
        patterns = await HistoricalPatternAnalyzer(db_pool).analyze_weekly_patterns(
            lookback_days=_PATTERN_LOOKBACK_DAYS,
            zone_id=zone_id,
        )
        payload = [
            {
                "zone_name": pattern.zone_name,
                "pattern_description": pattern.pattern_description,
                "frequency": pattern.frequency,
                "peak_day": pattern.peak_day,
                "peak_hour_start": pattern.peak_hour_start,
                "peak_hour_end": pattern.peak_hour_end,
                "timezone": LOCAL_TZ_NAME,
                "avg_count": pattern.avg_count,
                "occurrences": pattern.occurrences,
                "last_updated": None,
            }
            for pattern in patterns[:_PATTERN_ROW_LIMIT]
        ]
        return json.dumps(
            {
                "zone_id": zone_id,
                "rows": payload,
                "note": f"No stored patterns for this zone; computed from the last {_PATTERN_LOOKBACK_DAYS} days.",
            }
        )

    payload = [
        {
            "zone_name": row["zone_name"],
            "pattern_description": row["pattern_description"],
            "frequency": row["frequency"],
            "peak_day": row["peak_day"],
            "peak_hour_start": row["peak_hour_start"],
            "peak_hour_end": row["peak_hour_end"],
            "timezone": LOCAL_TZ_NAME,
            "avg_count": float(row["avg_count"] or 0.0),
            "occurrences": int(row["occurrences"] or 0),
            "last_updated": str(row["last_updated"]),
        }
        for row in rows
    ]
    return json.dumps({"zone_id": zone_id, "rows": payload})


def _search_sop_documents(
    *,
    vector_store: Optional[Any],
    embedder: Optional[Any],
    args: dict[str, Any],
) -> str:
    """Return the policy chunks most similar to the query, each labelled with its source document."""
    if vector_store is None or embedder is None:
        return json.dumps({"rows": [], "note": "vector tools unavailable"})

    query = str(args.get("query", "")).strip()
    if not query:
        return json.dumps({"rows": []})

    hits = vector_store.search(embedder.embed_one(query), top_k=_SOP_TOP_K)
    payload = [
        {
            "source": source_label(hit.get("metadata")),
            "text": hit.get("text", ""),
            "score": float(hit.get("score", 0.0)),
        }
        for hit in hits
    ]
    return json.dumps({"rows": payload})
