# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Historical pattern analyser: detects recurring crowd density patterns."""

from dataclasses import dataclass
from datetime import timedelta
from typing import List, Optional

# Each run refreshes last_updated on the patterns it still detects, so a row older than
# this describes a slot that stopped recurring.
PATTERN_MAX_AGE = timedelta(days=7)


@dataclass
class RecurringPattern:
    """A detected recurring crowd pattern.

    Attributes:
        zone_id: Zone identifier.
        zone_name: Human-readable zone name.
        pattern_description: Human-readable pattern description.
        frequency: e.g. "Weekly on Monday 08:00".
        peak_day: Day of week string (e.g. "Monday").
        peak_hour_start: Starting hour (0 to 23).
        peak_hour_end: Ending hour (0 to 23).
        avg_count: Average count during peak.
        occurrences: Number of days in the lookback on which the slot was busy.
    """

    zone_id: str
    zone_name: str
    pattern_description: str
    frequency: str
    peak_day: str
    peak_hour_start: int
    peak_hour_end: int
    avg_count: float
    occurrences: int


_DAYS = [
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
]


class HistoricalPatternAnalyzer:
    """Queries TimescaleDB to detect recurring crowd patterns.

    Args:
        db_pool: asyncpg connection pool.
    """

    def __init__(self, db_pool) -> None:
        self._pool = db_pool

    async def analyze_weekly_patterns(
        self,
        lookback_days: int = 30,
        zone_id: Optional[str] = None,
    ) -> List[RecurringPattern]:
        """Detect recurring patterns from alerts and crowd_counts.

        A zone/weekday/hour slot recurs when it is busy on at least 3 different days.
        Counting days rather than rows keeps live samples, written seconds apart, from
        outweighing hourly seeded history.

        Primary source: CRITICAL alerts. Secondary source: the crowd_counts time series,
        for slots the alerts do not cover, so recurring_patterns has entries before any
        alert history exists.

        Args:
            lookback_days: How many days to look back.
            zone_id: Analyse only this zone; None analyses every zone.

        Returns:
            Merged list of RecurringPattern instances, alert-derived entries first.

        Raises:
            asyncpg.PostgresError: A query failed.
        """
        alert_query = """
            SELECT
                zone_id,
                zone_name,
                EXTRACT(DOW FROM timestamp) AS dow,
                EXTRACT(HOUR FROM timestamp) AS hour,
                COUNT(DISTINCT date_trunc('day', timestamp)) AS occurrences,
                AVG(person_count) AS avg_count
            FROM crowd_alerts
            WHERE
                severity = 'CRITICAL'
                AND timestamp >= NOW() - ($1 * INTERVAL '1 day')
                AND ($2::text IS NULL OR zone_id = $2)
            GROUP BY zone_id, zone_name, dow, hour
            HAVING COUNT(DISTINCT date_trunc('day', timestamp)) >= 3
            ORDER BY occurrences DESC
        """
        counts_query = """
            SELECT
                zone_id,
                zone_name,
                EXTRACT(DOW FROM timestamp)::int  AS dow,
                EXTRACT(HOUR FROM timestamp)::int AS hour,
                COUNT(DISTINCT date_trunc('day', timestamp)) AS occurrences,
                AVG(person_count)                 AS avg_count
            FROM crowd_counts
            WHERE
                timestamp >= NOW() - ($1 * INTERVAL '1 day')
                AND ($2::text IS NULL OR zone_id = $2)
                AND person_count > 5
            GROUP BY zone_id, zone_name, dow, hour
            HAVING COUNT(DISTINCT date_trunc('day', timestamp)) >= 3 AND AVG(person_count) > 10
            ORDER BY avg_count DESC
            LIMIT 100
        """

        patterns: List[RecurringPattern] = []
        seen: set = set()

        def _build(row, description: str, frequency: str) -> RecurringPattern:
            dow = int(row["dow"])
            hour = int(row["hour"])
            day_name = _DAYS[(dow + 6) % 7]
            return RecurringPattern(
                zone_id=row["zone_id"],
                zone_name=row["zone_name"] or row["zone_id"],
                pattern_description=description.format(day=day_name, hour=hour, avg=float(row["avg_count"] or 0)),
                frequency=frequency.format(day=day_name, hour=hour),
                peak_day=day_name,
                peak_hour_start=hour,
                peak_hour_end=(hour + 1) % 24,
                avg_count=float(row["avg_count"] or 0),
                occurrences=int(row["occurrences"]),
            )

        async with self._pool.acquire() as conn:
            alert_rows = await conn.fetch(alert_query, lookback_days, zone_id)
            counts_rows = await conn.fetch(counts_query, lookback_days, zone_id)

        for row in alert_rows:
            p = _build(
                row,
                "Recurring CRITICAL alert on {day} around {hour:02d}:00",
                "Weekly on {day} {hour:02d}:00",
            )
            key = (p.zone_id, p.peak_day, p.peak_hour_start)
            seen.add(key)
            patterns.append(p)

        for row in counts_rows:
            dow = int(row["dow"])
            hour = int(row["hour"])
            day_name = _DAYS[(dow + 6) % 7]
            key = (row["zone_id"], day_name, hour)
            if key in seen:
                continue
            seen.add(key)
            p = _build(
                row,
                "Peak crowd activity on {day} around {hour:02d}:00 (avg {avg:.0f} persons)",
                "Weekly on {day} {hour:02d}:00",
            )
            patterns.append(p)

        return patterns

    async def upsert_patterns(self, patterns: List[RecurringPattern]) -> None:
        """Upsert detected patterns, then delete patterns older than PATTERN_MAX_AGE.

        Raises:
            asyncpg.PostgresError, OSError: If the database refuses the write.
        """
        query = """
            INSERT INTO recurring_patterns
                (zone_id, zone_name, pattern_description, frequency,
                 peak_day, peak_hour_start, peak_hour_end,
                 avg_count, occurrences, last_updated)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, NOW())
            ON CONFLICT (zone_id, peak_day, peak_hour_start) DO UPDATE SET
                pattern_description = EXCLUDED.pattern_description,
                frequency           = EXCLUDED.frequency,
                occurrences         = EXCLUDED.occurrences,
                avg_count           = EXCLUDED.avg_count,
                last_updated        = NOW()
        """
        async with self._pool.acquire() as conn:
            if patterns:
                await conn.executemany(
                    query,
                    [
                        (
                            p.zone_id,
                            p.zone_name,
                            p.pattern_description,
                            p.frequency,
                            p.peak_day,
                            p.peak_hour_start,
                            p.peak_hour_end,
                            p.avg_count,
                            p.occurrences,
                        )
                        for p in patterns
                    ],
                )
            await conn.execute(
                "DELETE FROM recurring_patterns WHERE last_updated < NOW() - $1::interval",
                PATTERN_MAX_AGE,
            )
