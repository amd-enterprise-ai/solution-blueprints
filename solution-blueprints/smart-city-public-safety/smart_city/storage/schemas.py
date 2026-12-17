# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""SQL DDL for the TimescaleDB tables and hypertables, and the helper that applies it."""

import logging

import asyncpg

logger = logging.getLogger(__name__)

# Session-level advisory lock key. Any fixed value works, but every process that applies
# the schema must use the same one.
SCHEMA_LOCK_KEY = 5_802_001

DDL = """
CREATE TABLE IF NOT EXISTS crowd_counts (
    timestamp     TIMESTAMPTZ NOT NULL,
    stream_id     INTEGER NOT NULL,
    zone_id       TEXT NOT NULL,
    zone_name     TEXT,
    person_count  INTEGER,
    density_score FLOAT,
    severity      TEXT,
    city          TEXT,
    lat           FLOAT,
    lon           FLOAT,
    fps           FLOAT
);
SELECT create_hypertable('crowd_counts', 'timestamp', if_not_exists => TRUE);

CREATE TABLE IF NOT EXISTS crowd_alerts (
    alert_id           UUID NOT NULL DEFAULT gen_random_uuid(),
    timestamp          TIMESTAMPTZ NOT NULL,
    stream_id          INTEGER NOT NULL,
    zone_id            TEXT NOT NULL,
    zone_name          TEXT,
    zone_type          TEXT,
    violation_type     TEXT,
    location_name      TEXT,
    lat                FLOAT,
    lon                FLOAT,
    person_count       INTEGER,
    threshold          INTEGER,
    severity           TEXT,
    description        TEXT,
    is_auto_popup      BOOLEAN DEFAULT FALSE,
    status             TEXT DEFAULT 'active',
    acknowledged_by    TEXT,
    acknowledged_at    TIMESTAMPTZ,
    acknowledge_reason TEXT,
    PRIMARY KEY (alert_id, timestamp)
);
SELECT create_hypertable('crowd_alerts', 'timestamp', if_not_exists => TRUE);
CREATE INDEX IF NOT EXISTS idx_alerts_zone_ts
    ON crowd_alerts (zone_id, timestamp DESC);
CREATE INDEX IF NOT EXISTS idx_alerts_severity
    ON crowd_alerts (severity, timestamp DESC);
CREATE INDEX IF NOT EXISTS idx_alerts_status
    ON crowd_alerts (status, timestamp DESC);

CREATE TABLE IF NOT EXISTS recurring_patterns (
    pattern_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    zone_id             TEXT NOT NULL,
    zone_name           TEXT,
    pattern_description TEXT,
    frequency           TEXT,
    peak_day            TEXT,
    peak_hour_start     INTEGER,
    peak_hour_end       INTEGER,
    avg_count           FLOAT,
    occurrences         INTEGER,
    last_updated        TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE (zone_id, peak_day, peak_hour_start)
);

-- is_simulated marks seeded rows so a re-seed replaces only its own data.
ALTER TABLE crowd_counts
    ADD COLUMN IF NOT EXISTS is_simulated BOOLEAN DEFAULT FALSE;
ALTER TABLE crowd_alerts
    ADD COLUMN IF NOT EXISTS is_simulated BOOLEAN DEFAULT FALSE;

-- Simulator state: a single row (state_id = 1) recording the last seed.
CREATE TABLE IF NOT EXISTS simulator_state (
    state_id              INTEGER PRIMARY KEY DEFAULT 1,
    seeded_days           INTEGER,
    seed_start            TIMESTAMPTZ,
    seed_end              TIMESTAMPTZ,
    last_checked          TIMESTAMPTZ DEFAULT NOW()
);
"""

# How long each hypertable keeps its rows. crowd_counts must cover the longest window the
# analytics endpoints serve, which is 90 days for /analytics/trends?range=quarter. A chunk is
# dropped once all of its rows are older than this.
RETENTION_SQL = (
    "SELECT drop_chunks('crowd_counts', older_than => INTERVAL '90 days')",
    "SELECT drop_chunks('crowd_alerts', older_than => INTERVAL '90 days')",
)


async def apply_schema(conn: asyncpg.Connection) -> int:
    """Apply DDL statement by statement, logging any statement that fails.

    Every statement is idempotent. The advisory lock keeps the API and the seed Job
    from creating the same objects at once on an empty database.

    Returns:
        The number of statements that failed.
    """
    failed = 0
    await conn.execute("SELECT pg_advisory_lock($1)", SCHEMA_LOCK_KEY)
    try:
        for statement in DDL.split(";"):
            statement = statement.strip()
            if not statement:
                continue
            try:
                await conn.execute(statement)
            except asyncpg.PostgresError as exc:
                failed += 1
                first_line = next(
                    (line for line in statement.splitlines() if not line.startswith("--")),
                    statement,
                )
                logger.warning("DDL statement failed (%s): %s", first_line, exc, exc_info=True)
    finally:
        await conn.execute("SELECT pg_advisory_unlock($1)", SCHEMA_LOCK_KEY)
    return failed


async def drop_expired_chunks(conn: asyncpg.Connection) -> int:
    """Drop the chunks of both hypertables that are past RETENTION_SQL's periods.

    Returns the number of chunks dropped.
    """
    dropped = 0
    for statement in RETENTION_SQL:
        dropped += len(await conn.fetch(statement))
    return dropped
