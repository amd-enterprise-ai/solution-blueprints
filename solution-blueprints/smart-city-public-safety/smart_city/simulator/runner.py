# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Seed TimescaleDB with simulated crowd history.

Usage (via docker compose):
    docker compose --profile seed run --rm simulator

Usage (local):
    DATABASE_URL=postgresql://... python -m smart_city.simulator.runner

The seed:
- Writes hourly counts for the previous month and the current month up to today, and
  for today only the hours that have no real pipeline data.
- Writes a CRITICAL alert row for every hour in which a zone's count reaches its threshold.
- Replaces the simulated rows an earlier seed wrote in the same period, so a re-run
  does not duplicate them.
- Records the run in the simulator_state row.

The API seeds on startup and the chart also runs this module as a post-install Job. A
Postgres advisory lock serialises them, and a run is skipped when simulator_state
already records a seed; pass --force to seed again.
"""

import argparse
import asyncio
import logging
import os
import random
from datetime import datetime, timedelta, timezone

import asyncpg
from smart_city.core.stream_allocation import load_active_streams
from smart_city.simulator.data_gen import (
    LOCAL_TZ_NAME,
    ZoneSpec,
    _crowd_count,
    _density_score,
    zones_from_streams,
)
from smart_city.storage.schemas import apply_schema

logger = logging.getLogger(__name__)

# Session-level advisory lock key shared by every seeder (the API and the Job).
SEED_LOCK_KEY = 5_802_002

BATCH_SIZE = 1_000


async def _flush_counts(conn: asyncpg.Connection, rows: list) -> None:
    await conn.executemany(
        """
        INSERT INTO crowd_counts
            (timestamp, stream_id, zone_id, zone_name,
             person_count, density_score, severity, is_simulated,
             city, lat, lon)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
        """,
        rows,
    )


async def _flush_alerts(conn: asyncpg.Connection, rows: list) -> None:
    await conn.executemany(
        """
        INSERT INTO crowd_alerts
            (timestamp, stream_id, zone_id, zone_name, zone_type,
             violation_type, location_name, lat, lon,
             person_count, threshold, severity, description,
             is_auto_popup, status, is_simulated)
        VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16)
        """,
        rows,
    )


def _count_row(moment: datetime, zone: ZoneSpec, count: int, severity: str) -> tuple:
    """A crowd_counts row in the column order of _flush_counts."""
    return (
        moment,
        zone.stream_id,
        zone.zone_id,
        zone.zone_name,
        count,
        _density_score(count, zone.peak_capacity),
        severity,
        True,
        zone.city or None,
        zone.lat or None,
        zone.lon or None,
    )


def _alert_row(moment: datetime, zone: ZoneSpec, count: int) -> tuple:
    """A crowd_alerts row in the column order of _flush_alerts."""
    return (
        moment,
        zone.stream_id,
        zone.zone_id,
        zone.zone_name,
        zone.zone_type,
        "crowd_density",
        zone.location_name,
        zone.lat,
        zone.lon,
        count,
        zone.threshold_critical,
        "CRITICAL",
        f"CRITICAL alert in zone '{zone.zone_name}'.",
        True,
        "active",
        True,
    )


def _two_month_window(now: datetime) -> tuple[datetime, datetime]:
    """Return (start of the previous month, start of today), both UTC."""
    today_midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    first_of_current = today_midnight.replace(day=1)
    if first_of_current.month == 1:
        first_of_previous = first_of_current.replace(year=first_of_current.year - 1, month=12)
    else:
        first_of_previous = first_of_current.replace(month=first_of_current.month - 1)
    return first_of_previous, today_midnight


async def _fetch_today_covered_hours(
    pool: asyncpg.Pool,
    today_start: datetime,
    today_end: datetime,
) -> set[tuple[str, int]]:
    """Return the (zone_id, UTC hour) pairs that already have real data today."""
    # The pool's session time zone is local, so the hour is taken in UTC explicitly to
    # line up with the offsets from today_start.
    rows = await pool.fetch(
        """
        SELECT DISTINCT zone_id,
               EXTRACT(HOUR FROM timestamp AT TIME ZONE 'UTC')::int AS hour
        FROM crowd_counts
        WHERE timestamp >= $1
          AND timestamp < $2
          AND is_simulated = FALSE
        """,
        today_start,
        today_end,
    )
    return {(str(r["zone_id"]), int(r["hour"])) for r in rows}


async def seed(db_url: str, force: bool = False) -> None:
    """Open a pool and run :func:`run_seed`.

    Args:
        db_url: asyncpg-compatible DSN.
        force: Seed even when simulator_state already records a seed.
    """
    pool = await asyncpg.create_pool(
        dsn=db_url,
        min_size=2,
        max_size=5,
        # Same clock the API reads, so hour-of-day buckets agree between seeded history
        # and live data.
        server_settings={"timezone": LOCAL_TZ_NAME},
    )
    try:
        await run_seed(pool, force=force)
    finally:
        await pool.close()


async def run_seed(pool: asyncpg.Pool, force: bool = False) -> None:
    """Seed simulated history once per database.

    Applies the schema first, so the seed does not depend on the API having started.

    Args:
        pool: asyncpg connection pool.
        force: Seed even when simulator_state already records a seed.
    """
    async with pool.acquire() as conn:
        await apply_schema(conn)
    async with pool.acquire() as lock_conn:
        await lock_conn.execute("SELECT pg_advisory_lock($1)", SEED_LOCK_KEY)
        try:
            if not force:
                seeded_through = await lock_conn.fetchval("SELECT seed_end FROM simulator_state WHERE state_id = 1")
                if seeded_through is not None:
                    logger.info("Simulated history already seeded through %s; skipping.", seeded_through)
                    return
            await _seed(pool)
        finally:
            await lock_conn.execute("SELECT pg_advisory_unlock($1)", SEED_LOCK_KEY)


async def _seed(pool: asyncpg.Pool) -> None:
    zones = zones_from_streams(load_active_streams())
    now = datetime.now(tz=timezone.utc)
    window_start, today_midnight = _two_month_window(now)
    step = timedelta(hours=1)
    rng = random.Random(42)

    total_days = (today_midnight - window_start).days
    logger.info(
        "Seeding %d days (%s to %s) at 1-hr intervals for %d zones...",
        total_days,
        window_start.date(),
        today_midnight.date(),
        len(zones),
    )

    # Today is included so a re-run replaces, rather than duplicates, today's backfill.
    async with pool.acquire() as conn:
        await conn.execute(
            "DELETE FROM crowd_counts WHERE is_simulated = TRUE AND timestamp >= $1",
            window_start,
        )
        await conn.execute(
            "DELETE FROM crowd_alerts WHERE is_simulated = TRUE AND timestamp >= $1",
            window_start,
        )
        logger.info("Cleared existing simulated data in the seed window.")

    count_rows: list = []
    alert_rows: list = []
    total_counts = 0
    total_alerts = 0

    def add(moment: datetime, zone: ZoneSpec) -> None:
        """Queue the count of a zone at a moment, and its alert when the count is CRITICAL."""
        nonlocal total_counts, total_alerts
        count = _crowd_count(moment, zone, rng)
        critical = count >= zone.threshold_critical
        count_rows.append(_count_row(moment, zone, count, "CRITICAL" if critical else "SAFE"))
        total_counts += 1
        if critical:
            alert_rows.append(_alert_row(moment, zone, count))
            total_alerts += 1

    async def flush(everything: bool = False) -> None:
        if count_rows and (everything or len(count_rows) >= BATCH_SIZE):
            async with pool.acquire() as conn:
                await _flush_counts(conn, count_rows)
            count_rows.clear()
        if alert_rows and (everything or len(alert_rows) >= BATCH_SIZE):
            async with pool.acquire() as conn:
                await _flush_alerts(conn, alert_rows)
            alert_rows.clear()

    # Every hour from the start of the previous month up to, and not including, today.
    total_steps = int((today_midnight - window_start) / step)
    next_report = 10
    moment = window_start
    for step_num in range(1, total_steps + 1):
        for zone in zones:
            add(moment, zone)
        await flush()
        moment += step
        if 100 * step_num // total_steps >= next_report:
            logger.info("Historical progress: %d%% (%d rows)", next_report, total_counts)
            next_report += 10
    await flush(everything=True)
    historical_counts = total_counts

    # Today, only the hours for which the pipeline has stored nothing.
    covered = await _fetch_today_covered_hours(pool, today_midnight, now)
    for hour in range(now.hour + 1):
        for zone in zones:
            if (zone.zone_id, hour) not in covered:
                add(today_midnight + timedelta(hours=hour), zone)
    await flush(everything=True)

    logger.info(
        "Today backfill: %d rows added (%d zone-hours had real data, skipped).",
        total_counts - historical_counts,
        len(covered),
    )

    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO simulator_state
                (state_id, seeded_days, seed_start, seed_end)
            VALUES (1, $1, $2, $3)
            ON CONFLICT (state_id) DO UPDATE SET
                seeded_days = $1,
                seed_start = $2,
                seed_end = $3,
                last_checked = NOW()
            """,
            total_days,
            window_start,
            now,
        )

    logger.info(
        "Seed complete: %d count rows and %d alert rows inserted.",
        total_counts,
        total_alerts,
    )


def main() -> None:
    """Parse CLI args and run the seed coroutine."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    parser = argparse.ArgumentParser(
        description=("Seed TimescaleDB with synthetic crowd data " "(current month + previous month, hourly).")
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Seed again even when simulator_state already records a seed",
    )
    args = parser.parse_args()

    db_url = os.environ.get("DATABASE_URL")
    if not db_url:
        raise SystemExit("DATABASE_URL environment variable must be set")
    asyncio.run(seed(db_url, force=args.force))


if __name__ == "__main__":
    main()
