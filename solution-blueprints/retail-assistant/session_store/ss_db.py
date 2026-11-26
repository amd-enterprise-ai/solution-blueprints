# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import json
import logging
from decimal import Decimal
from typing import Any, Optional

import asyncpg
from ss_config import (
    POSTGRES_DB,
    POSTGRES_HOST,
    POSTGRES_PASSWORD,
    POSTGRES_PORT,
    POSTGRES_USER,
)

log = logging.getLogger("session-store.db")


def _sanitize_for_log(value: str) -> str:
    # session_id is user-controlled; strip/escape CR/LF before logging so a
    # crafted value can't forge extra log lines (log injection).
    return str(value or "").replace("\r", "\\r").replace("\n", "\\n")


_pool: Optional[asyncpg.Pool] = None

# All CREATEs are IF NOT EXISTS, so this runs safely against a fresh DB and an
# already-populated one (cart_items just gets added on the next start).
#
# CREATE SCHEMA first: session-store owns a `sessions` schema in the shared
# `retail_assistant` database, mirroring product-search's `catalog` schema
# (see product_search/ps_db.py) -- schema-per-service isolation. Every query
# below is deliberately unqualified (just "sessions", "messages",
# "cart_items", no schema prefix) -- connect() sets search_path=sessions on
# the pool, so they resolve into this schema automatically without touching
# every query in this file.
SCHEMA = """
         CREATE SCHEMA IF NOT EXISTS sessions;

         CREATE TABLE IF NOT EXISTS sessions (
                                                 session_id TEXT PRIMARY KEY,
                                                 context JSONB NOT NULL DEFAULT '{}'::jsonb,
                                                 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
             updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
             );
         CREATE TABLE IF NOT EXISTS messages (
                                                 id BIGSERIAL PRIMARY KEY,
                                                 session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
             role TEXT NOT NULL,
             content TEXT NOT NULL,
             metadata JSONB,
             created_at TIMESTAMPTZ NOT NULL DEFAULT now()
             );
         CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, id);
         CREATE TABLE IF NOT EXISTS cart_items (
                                                   session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
             sku TEXT NOT NULL,
             quantity INTEGER NOT NULL CHECK (quantity > 0),
             title TEXT,
             unit_price NUMERIC(12, 2),
             currency TEXT,
             image_url TEXT,
             metadata JSONB,
             created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
             updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
             PRIMARY KEY (session_id, sku)
             ); \
         """


async def connect() -> None:
    """Unlike redis, postgres is a hard dependency here -- no durable storage
    without it. Errors during pool creation / schema init are allowed to
    propagate so the pod fails to become ready rather than silently losing
    history."""
    global _pool
    _pool = await asyncpg.create_pool(
        host=POSTGRES_HOST,
        port=POSTGRES_PORT,
        database=POSTGRES_DB,
        user=POSTGRES_USER,
        password=POSTGRES_PASSWORD,
        min_size=1,
        max_size=10,
        # Recycle connections that have sat idle: in k8s a NAT / DB idle-timeout
        # can silently drop a pooled connection, and the next query handed that
        # dead connection fails with an intermittent 500 (ConnectionDoesNotExist
        # / InterfaceError) on whatever endpoint happens to draw it. Retiring
        # idle connections below the typical idle-timeout avoids this.
        max_inactive_connection_lifetime=60.0,
        command_timeout=30.0,
        # Every connection in the pool defaults to the `sessions` schema, so
        # the unqualified table names used throughout this module land there
        # instead of `public`. pg_catalog (built-ins like now()) is always
        # implicitly searched regardless of this setting.
        server_settings={"search_path": "sessions"},
    )
    async with _pool.acquire() as conn:
        await conn.execute(SCHEMA)


async def close() -> None:
    if _pool is not None:
        await _pool.close()


def _get_pool() -> asyncpg.Pool:
    assert _pool is not None, "ss_db.connect() must run before any query (check lifespan order)"
    return _pool


async def ping() -> bool:
    if _pool is None:
        return False
    try:
        async with _pool.acquire() as conn:
            await conn.execute("SELECT 1")
        return True
    except Exception:
        return False


def _row_to_message(r: asyncpg.Record) -> dict[str, Any]:
    return {
        "id": r["id"],
        "session_id": r["session_id"],
        "role": r["role"],
        "content": r["content"],
        "metadata": json.loads(r["metadata"]) if r["metadata"] else None,
        "created_at": r["created_at"].isoformat(),
    }


async def append_message(
    session_id: str, role: str, content: str, metadata: Optional[dict[str, Any]]
) -> dict[str, Any]:
    async with _get_pool().acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "INSERT INTO sessions (session_id) VALUES ($1) " "ON CONFLICT (session_id) DO NOTHING",
                session_id,
            )
            row = await conn.fetchrow(
                """
                INSERT INTO messages (session_id, role, content, metadata)
                VALUES ($1, $2, $3, $4::jsonb)
                    RETURNING id, session_id, role, content, metadata, created_at
                """,
                session_id,
                role,
                content,
                json.dumps(metadata) if metadata else None,
            )
            await conn.execute("UPDATE sessions SET updated_at = now() WHERE session_id = $1", session_id)
    return _row_to_message(row)


async def get_messages(session_id: str, limit: int) -> list[dict[str, Any]]:
    async with _get_pool().acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT id, session_id, role, content, metadata, created_at
            FROM messages WHERE session_id = $1
            ORDER BY id DESC LIMIT $2
            """,
            session_id,
            limit,
        )
    return [_row_to_message(r) for r in reversed(rows)]


async def get_context(session_id: str) -> Optional[dict[str, Any]]:
    # Best-effort read: conversational context is non-critical cross-turn state
    # (the assistant reads it opportunistically and degrades to empty). A
    # transient DB error here should surface as "no context yet" (-> empty, 200)
    # rather than a 500 that aborts an otherwise-fine turn. Messages and cart
    # are deliberately NOT wrapped this way -- there, errors must propagate.
    try:
        async with _get_pool().acquire() as conn:
            row = await conn.fetchrow("SELECT context, updated_at FROM sessions WHERE session_id = $1", session_id)
    except Exception as exc:  # noqa: BLE001 - degrade to empty context
        log.warning("get_context transient failure for session %s: %s", _sanitize_for_log(session_id), exc)
        return None
    if row is None:
        return None
    return {
        "context": json.loads(row["context"]),
        "updated_at": row["updated_at"].isoformat(),
    }


async def set_context(session_id: str, context: dict[str, Any], merge: bool) -> dict[str, Any]:
    async with _get_pool().acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "INSERT INTO sessions (session_id) VALUES ($1) " "ON CONFLICT (session_id) DO NOTHING",
                session_id,
            )
            if merge:
                row = await conn.fetchrow("SELECT context FROM sessions WHERE session_id = $1", session_id)
                existing = json.loads(row["context"]) if row and row["context"] else {}
                existing.update(context)
                context = existing
            updated = await conn.fetchrow(
                """
                UPDATE sessions SET context = $2::jsonb, updated_at = now()
                WHERE session_id = $1
                    RETURNING updated_at
                """,
                session_id,
                json.dumps(context),
            )
    return {
        "session_id": session_id,
        "context": context,
        "updated_at": updated["updated_at"].isoformat(),
    }


async def delete_session(session_id: str) -> None:
    async with _get_pool().acquire() as conn:
        # ON DELETE CASCADE on messages.session_id and cart_items.session_id
        # handles message + cart cleanup
        await conn.execute("DELETE FROM sessions WHERE session_id = $1", session_id)


# --- Cart ---------------------------------------------------------------------


def _row_to_cart_item(r: asyncpg.Record) -> dict[str, Any]:
    # NUMERIC comes back as Decimal; surface a plain float to the API.
    price = float(r["unit_price"]) if r["unit_price"] is not None else None
    return {
        "sku": r["sku"],
        "quantity": r["quantity"],
        "title": r["title"],
        "unit_price": price,
        "currency": r["currency"],
        "image_url": r["image_url"],
        "metadata": json.loads(r["metadata"]) if r["metadata"] else None,
        "line_total": round(price * r["quantity"], 2) if price is not None else None,
        "updated_at": r["updated_at"].isoformat(),
    }


def _assemble_cart(session_id: str, rows: list[asyncpg.Record]) -> dict[str, Any]:
    items = [_row_to_cart_item(r) for r in rows]
    item_count = sum(i["quantity"] for i in items)
    subtotal = round(sum(i["line_total"] for i in items if i["line_total"] is not None), 2)
    currencies = {i["currency"] for i in items if i["currency"]}
    currency = next(iter(currencies)) if len(currencies) == 1 else None
    updated_at = max((i["updated_at"] for i in items), default=None)
    return {
        "session_id": session_id,
        "items": items,
        "item_count": item_count,
        "subtotal": subtotal,
        "currency": currency,
        "updated_at": updated_at,
    }


async def get_cart(session_id: str) -> dict[str, Any]:
    async with _get_pool().acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT sku, quantity, title, unit_price, currency, image_url, metadata, updated_at
            FROM cart_items WHERE session_id = $1
            ORDER BY updated_at, sku
            """,
            session_id,
        )
    return _assemble_cart(session_id, rows)


async def add_cart_item(session_id: str, item: dict[str, Any]) -> dict[str, Any]:
    """Add a line, or increment quantity if the SKU is already in the cart.
    Snapshot fields are refreshed to the latest supplied value (COALESCE keeps
    the existing one when the new value is null)."""
    # asyncpg encodes NUMERIC from Decimal, not float -- convert explicitly.
    price = item.get("unit_price")
    price_dec = Decimal(str(price)) if price is not None else None
    meta = item.get("metadata")

    async with _get_pool().acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "INSERT INTO sessions (session_id) VALUES ($1) ON CONFLICT (session_id) DO NOTHING",
                session_id,
            )
            await conn.execute(
                """
                INSERT INTO cart_items
                (session_id, sku, quantity, title, unit_price, currency, image_url, metadata)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8::jsonb)
                    ON CONFLICT (session_id, sku) DO UPDATE SET
                    quantity   = cart_items.quantity + EXCLUDED.quantity,
                                                         title      = COALESCE(EXCLUDED.title, cart_items.title),
                                                         unit_price = COALESCE(EXCLUDED.unit_price, cart_items.unit_price),
                                                         currency   = COALESCE(EXCLUDED.currency, cart_items.currency),
                                                         image_url  = COALESCE(EXCLUDED.image_url, cart_items.image_url),
                                                         metadata   = COALESCE(EXCLUDED.metadata, cart_items.metadata),
                                                         updated_at = now()
                """,
                session_id,
                item["sku"],
                item["quantity"],
                item.get("title"),
                price_dec,
                item.get("currency"),
                item.get("image_url"),
                json.dumps(meta) if meta else None,
            )
            await conn.execute("UPDATE sessions SET updated_at = now() WHERE session_id = $1", session_id)
    return await get_cart(session_id)


async def set_cart_item_quantity(session_id: str, sku: str, quantity: int) -> Optional[dict[str, Any]]:
    """Set an existing line to an absolute quantity. Returns None if the SKU
    isn't in the cart (caller turns that into a 404)."""
    async with _get_pool().acquire() as conn:
        result = await conn.execute(
            "UPDATE cart_items SET quantity = $3, updated_at = now() WHERE session_id = $1 AND sku = $2",
            session_id,
            sku,
            quantity,
        )
    # command tag looks like "UPDATE <n>"
    if int(result.split()[-1]) == 0:
        return None
    return await get_cart(session_id)


async def remove_cart_item(session_id: str, sku: str) -> dict[str, Any]:
    """Idempotent: removing a SKU that isn't there is a no-op, still returns
    the current cart."""
    async with _get_pool().acquire() as conn:
        await conn.execute(
            "DELETE FROM cart_items WHERE session_id = $1 AND sku = $2",
            session_id,
            sku,
        )
    return await get_cart(session_id)


async def clear_cart(session_id: str) -> dict[str, Any]:
    async with _get_pool().acquire() as conn:
        await conn.execute("DELETE FROM cart_items WHERE session_id = $1", session_id)
    return await get_cart(session_id)
