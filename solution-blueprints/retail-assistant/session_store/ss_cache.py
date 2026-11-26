# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import json
import logging
from typing import Any, Optional

import redis.asyncio as redis
from ss_config import (
    CACHE_WINDOW,
    REDIS_DB,
    REDIS_HOST,
    REDIS_PASSWORD,
    REDIS_PORT,
    REDIS_TTL_SECONDS,
)

log = logging.getLogger("session-store.cache")

_client: Optional[redis.Redis] = None
_available = False


def _key(session_id: str) -> str:
    return f"session:{session_id}:messages"


def _sanitize_for_log(value: str) -> str:
    return value.replace("\r", "").replace("\n", "")


async def connect() -> None:
    """Best-effort connect. Cache is an optimization, not a dependency:
    if redis is unreachable we log once and keep serving from Postgres only."""
    global _client, _available
    _client = redis.Redis(
        host=REDIS_HOST,
        port=REDIS_PORT,
        db=REDIS_DB,
        password=REDIS_PASSWORD,
        decode_responses=True,
    )
    try:
        await _client.ping()
        _available = True
    except Exception as exc:
        _available = False
        log.warning("redis unavailable, running Postgres-only: %s", exc)


async def is_available() -> bool:
    return _available


async def push_message(session_id: str, message: dict[str, Any]) -> None:
    if not _available or _client is None:
        return
    try:
        key = _key(session_id)
        await _client.rpush(key, json.dumps(message))
        await _client.ltrim(key, -CACHE_WINDOW, -1)
        await _client.expire(key, REDIS_TTL_SECONDS)
    except Exception as exc:
        log.warning("redis push_message failed for %s: %s", _sanitize_for_log(session_id), exc)
        # A partial rpush (or a failed ltrim/expire after it) would leave the
        # key without this message but still "non-empty", so a later
        # get_messages() could return it as a hit missing the newest turn.
        # Drop the key instead so the next read falls back to Postgres and
        # re-warms it from scratch.
        await invalidate(session_id)


async def get_messages(session_id: str, limit: int) -> Optional[list[dict[str, Any]]]:
    """Returns None on cache miss/unavailable (caller should fall back to Postgres),
    or a list (possibly shorter than the full history) on hit."""
    if not _available or _client is None:
        return None
    try:
        raw = await _client.lrange(_key(session_id), -limit, -1)
        if not raw:
            return None
        return [json.loads(m) for m in raw]
    except Exception as exc:
        log.warning("redis get_messages failed for %s: %s", _sanitize_for_log(session_id), exc)
        return None


async def warm(session_id: str, messages: list[dict[str, Any]]) -> None:
    if not _available or _client is None or not messages:
        return
    try:
        key = _key(session_id)
        await _client.delete(key)
        await _client.rpush(key, *[json.dumps(m) for m in messages[-CACHE_WINDOW:]])
        await _client.expire(key, REDIS_TTL_SECONDS)
    except Exception as exc:
        log.warning("redis warm failed for %s: %s", _sanitize_for_log(session_id), exc)


async def invalidate(session_id: str) -> None:
    if not _available or _client is None:
        return
    try:
        await _client.delete(_key(session_id))
    except Exception as exc:
        log.warning("redis invalidate failed for %s: %s", _sanitize_for_log(session_id), exc)
