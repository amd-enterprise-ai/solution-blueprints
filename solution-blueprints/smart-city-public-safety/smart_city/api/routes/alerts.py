# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Alert query and acknowledgment routes."""

import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException, Query, Request
from smart_city.api.cities import zone_ids_for_city
from smart_city.api.models import (
    AlertAcknowledgeRequest,
    AlertResponse,
    PaginatedResponse,
)
from smart_city.observability.metrics import ALERTS_ACKNOWLEDGED

router = APIRouter(tags=["alerts"])

_SELECT_COLUMNS: tuple[str, ...] = (
    "alert_id::text",
    "timestamp",
    "stream_id",
    "zone_id",
    "zone_name",
    "zone_type",
    "violation_type",
    "location_name",
    "lat",
    "lon",
    "person_count",
    "threshold",
    "severity",
    "description",
    "is_auto_popup",
    "status",
    "acknowledged_by",
    "acknowledged_at",
    "is_simulated",
)

_SELECT_BY_ID = " ".join(
    (
        "SELECT",
        ", ".join(_SELECT_COLUMNS),
        "FROM crowd_alerts WHERE alert_id=$1::uuid ORDER BY timestamp DESC LIMIT 1",
    )
)

# The largest value of a PostgreSQL INTEGER, which is what stream_id is stored as.
_INT4_MAX = 2_147_483_647


def _text_filter(**kwargs):
    """An optional text query parameter. PostgreSQL text cannot hold a NUL character, so a
    value with one is refused here with a 422."""
    return Query(None, max_length=200, pattern=r"^[^\x00]*$", **kwargs)


def _alert_response(row) -> AlertResponse:
    """Build the API model from a crowd_alerts row selected with _SELECT_COLUMNS."""
    return AlertResponse(
        alert_id=str(row["alert_id"]),
        timestamp=row["timestamp"],
        stream_id=row["stream_id"],
        zone_id=row["zone_id"],
        zone_name=row["zone_name"] or "",
        zone_type=row["zone_type"] or "",
        location_name=row["location_name"] or "",
        lat=row["lat"] or 0.0,
        lon=row["lon"] or 0.0,
        person_count=row["person_count"] or 0,
        threshold=row["threshold"] or 0,
        severity=row["severity"] or "SAFE",
        violation_type=row["violation_type"],
        description=row["description"] or "",
        is_auto_popup=row["is_auto_popup"] or False,
        status=row["status"] or "active",
        acknowledged_by=row["acknowledged_by"],
        acknowledged_at=row["acknowledged_at"],
        is_simulated=row["is_simulated"] or False,
    )


def _build_alerts_where(
    *,
    severity: Optional[str],
    zone_id: Optional[str],
    zone_type: Optional[str],
    violation_type: Optional[str],
    alert_status: Optional[str],
    stream_id: Optional[int],
    from_ts: Optional[datetime],
    to_ts: Optional[datetime],
    city: Optional[str] = None,
    simulated: Optional[bool] = None,
) -> tuple[str, list]:
    """Build a WHERE clause and its parameter list for ``crowd_alerts``.

    The clause is assembled from a closed allow-list of column names; every
    value is appended to ``params`` and referenced via a positional ``$N``
    placeholder.  Returns ``("TRUE", [])`` when no filters are supplied so
    callers can always concatenate ``"WHERE " + where_sql`` safely.

    Returns:
        Tuple of ``(where_sql, params)``.
    """
    clauses: list[str] = []
    params: list = []

    # Column names come only from this tuple; request values are always bound as $N parameters.
    eq_filters = (
        ("severity", severity),
        ("zone_id", zone_id),
        ("zone_type", zone_type),
        ("violation_type", violation_type),
        ("status", alert_status),
    )
    for column, value in eq_filters:
        if value is None or value == "":
            continue
        params.append(value)
        clauses.append(column + " = $" + str(len(params)))

    if stream_id is not None:
        params.append(stream_id)
        clauses.append("stream_id = $" + str(len(params)))
    if simulated is not None:
        params.append(simulated)
        clauses.append("is_simulated = $" + str(len(params)))
    if from_ts:
        params.append(from_ts)
        clauses.append("timestamp >= $" + str(len(params)) + "::timestamptz")
    if to_ts:
        params.append(to_ts)
        clauses.append("timestamp <= $" + str(len(params)) + "::timestamptz")

    # crowd_alerts has no city column, so a city resolves to the zone IDs under it.
    if city:
        allowed_zone_ids = zone_ids_for_city(city)
        # An unknown city binds an empty list, which matches no alerts.
        params.append(sorted(allowed_zone_ids) if allowed_zone_ids else [])
        clauses.append("zone_id = ANY($" + str(len(params)) + "::text[])")

    where_sql = " AND ".join(clauses) if clauses else "TRUE"
    return where_sql, params


def _build_alerts_queries(where_sql: str, n_filter_params: int) -> tuple[str, str]:
    """Compose the count and page queries for crowd_alerts from an allow-listed WHERE clause.

    Args:
        where_sql: The WHERE expression returned by :func:`_build_alerts_where`.
        n_filter_params: Number of positional parameters already consumed by
            the WHERE clause; the LIMIT / OFFSET placeholders follow it.

    Returns:
        Tuple of ``(count_query, data_query)``.
    """
    select_cols = ", ".join(_SELECT_COLUMNS)
    limit_idx = n_filter_params + 1
    offset_idx = n_filter_params + 2

    count_query = " ".join(("SELECT COUNT(*) FROM crowd_alerts WHERE", where_sql))
    data_query = " ".join(
        (
            "SELECT",
            select_cols,
            "FROM crowd_alerts WHERE",
            where_sql,
            # Seeded alerts of different zones share a timestamp, so the id settles the order
            # and pages neither repeat nor skip a row.
            "ORDER BY timestamp DESC, alert_id DESC",
            f"LIMIT ${limit_idx}",
            f"OFFSET ${offset_idx}",
        )
    )
    return count_query, data_query


@router.get(
    "/alerts",
    response_model=PaginatedResponse[AlertResponse],
)
async def list_alerts(
    request: Request,
    severity: Optional[str] = _text_filter(),
    zone_id: Optional[str] = _text_filter(),
    zone_type: Optional[str] = _text_filter(),
    violation_type: Optional[str] = _text_filter(),
    stream_id: Optional[int] = Query(None, ge=0, le=_INT4_MAX),
    city: Optional[str] = _text_filter(description="City label to filter alerts"),
    alert_status: Optional[str] = _text_filter(alias="status"),
    simulated: Optional[bool] = Query(
        None,
        description="false for alerts raised from live streams only, true for seeded history only",
    ),
    from_ts: Optional[datetime] = Query(None, description="ISO datetime lower bound"),
    to_ts: Optional[datetime] = Query(None, description="ISO datetime upper bound"),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0, le=_INT4_MAX),
) -> PaginatedResponse[AlertResponse]:
    """Return paginated stored alerts, newest first, with optional filters.

    The store holds the alerts raised from live streams and the simulated history the
    seed wrote; ``is_simulated`` on each item tells them apart.
    """
    pool = request.app.state.db_pool
    where_sql, params = _build_alerts_where(
        severity=severity,
        zone_id=zone_id,
        zone_type=zone_type,
        violation_type=violation_type,
        alert_status=alert_status,
        stream_id=stream_id,
        from_ts=from_ts,
        to_ts=to_ts,
        city=city,
        simulated=simulated,
    )
    count_q, data_q = _build_alerts_queries(where_sql, len(params))
    params_data = params + [limit, offset]

    async with pool.acquire() as conn:
        total = await conn.fetchval(count_q, *params)
        rows = await conn.fetch(data_q, *params_data)

    return PaginatedResponse(
        items=[_alert_response(row) for row in rows],
        total=total or 0,
        limit=limit,
        offset=offset,
    )


@router.patch("/alerts/{alert_id}/acknowledge", response_model=AlertResponse)
async def acknowledge_alert(
    alert_id: uuid.UUID,
    body: AlertAcknowledgeRequest,
    request: Request,
) -> AlertResponse:
    """Mark an alert acknowledged and record who did it and why.

    An alert that is already acknowledged is returned as it is: the first
    acknowledgement stands.
    """
    pool = request.app.state.db_pool
    operator = body.operator_id or "operator"
    now = datetime.now(tz=timezone.utc)
    async with pool.acquire() as conn:
        updated = await conn.execute(
            "UPDATE crowd_alerts SET status='acknowledged', "
            "acknowledged_by=$1, acknowledged_at=$2, acknowledge_reason=$3 "
            "WHERE alert_id=$4::uuid AND status IS DISTINCT FROM 'acknowledged'",
            operator,
            now,
            body.reason,
            alert_id,
        )
        row = await conn.fetchrow(_SELECT_BY_ID, alert_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Alert not found.")
    # The command tag is "UPDATE <rows>".
    if not updated.endswith(" 0"):
        ALERTS_ACKNOWLEDGED.labels(stream_id=str(row["stream_id"]), zone_id=row["zone_id"]).inc()
    return _alert_response(row)
