# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import logging
from contextlib import asynccontextmanager

import ss_cache
import ss_db
from fastapi import FastAPI, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from ss_config import CACHE_WINDOW, DEFAULT_HISTORY_LIMIT, HOST, PORT
from ss_schemas import (
    CartItemIn,
    CartItemQuantityIn,
    CartOut,
    ContextIn,
    MessageIn,
    MessageOut,
    SessionContextOut,
)

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("session-store")


@asynccontextmanager
async def lifespan(app: FastAPI):
    await ss_db.connect()
    await ss_cache.connect()
    yield
    await ss_db.close()


app = FastAPI(title="session-store", lifespan=lifespan)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request, exc: RequestValidationError):
    return JSONResponse(status_code=422, content={"detail": jsonable_encoder(exc.errors())})


@app.exception_handler(Exception)
async def unhandled_exception_handler(request, exc: Exception):
    log.exception("unhandled error")
    return JSONResponse(status_code=500, content={"detail": "internal server error"})


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/ready")
async def ready():
    postgres_ok = await ss_db.ping()
    redis_ok = await ss_cache.is_available()
    # Postgres is the hard dependency; redis is best-effort so it doesn't gate readiness.
    if not postgres_ok:
        raise HTTPException(status_code=503, detail="postgres unavailable")
    return {"status": "ready", "postgres": postgres_ok, "redis": redis_ok}


@app.post("/sessions/{session_id}/messages", response_model=MessageOut)
async def post_message(session_id: str, msg: MessageIn):
    stored = await ss_db.append_message(session_id, msg.role, msg.content, msg.metadata)
    await ss_cache.push_message(session_id, stored)
    return stored


@app.get("/sessions/{session_id}/messages", response_model=list[MessageOut])
async def list_messages(session_id: str, limit: int = DEFAULT_HISTORY_LIMIT):
    cached = await ss_cache.get_messages(session_id, limit)
    # The cache only ever holds the last CACHE_WINDOW messages (see
    # ss_cache.push_message's ltrim), so it can only satisfy a read of
    # `limit` when limit itself fits inside that window. Comparing against
    # len(cached) here is a no-op (len(cached) >= min(limit, len(cached)) is
    # trivially true for any non-empty list), so it used to accept a
    # short/stale cache entry as a full hit instead of falling back to
    # Postgres.
    if cached is not None and len(cached) >= min(limit, CACHE_WINDOW):
        return cached
    history = await ss_db.get_messages(session_id, limit)
    await ss_cache.warm(session_id, history)
    return history


@app.get("/sessions/{session_id}/context", response_model=SessionContextOut)
async def get_context(session_id: str):
    row = await ss_db.get_context(session_id)
    if row is None:
        return {"session_id": session_id, "context": {}, "updated_at": None}
    return {"session_id": session_id, **row}


@app.put("/sessions/{session_id}/context", response_model=SessionContextOut)
async def put_context(session_id: str, body: ContextIn):
    result = await ss_db.set_context(session_id, body.context, body.merge)
    return result


# --- Cart ---------------------------------------------------------------------
# Postgres-only (no redis cache): cart state is small, correctness-sensitive,
# and read only on cart turns. Every mutation returns the full cart so the
# caller (assistant-server cart_node) can show the updated state for
# confirmation without a second round-trip.


@app.get("/sessions/{session_id}/cart", response_model=CartOut)
async def get_cart(session_id: str):
    return await ss_db.get_cart(session_id)


@app.post("/sessions/{session_id}/cart/items", response_model=CartOut)
async def add_cart_item(session_id: str, item: CartItemIn):
    # POST increments: re-posting the same sku adds to the existing quantity.
    return await ss_db.add_cart_item(session_id, item.model_dump())


@app.put("/sessions/{session_id}/cart/items/{sku}", response_model=CartOut)
async def set_cart_item_quantity(session_id: str, sku: str, body: CartItemQuantityIn):
    # PUT sets the absolute quantity for an existing line.
    cart = await ss_db.set_cart_item_quantity(session_id, sku, body.quantity)
    if cart is None:
        raise HTTPException(status_code=404, detail="item not in cart")
    return cart


@app.delete("/sessions/{session_id}/cart/items/{sku}", response_model=CartOut)
async def remove_cart_item(session_id: str, sku: str):
    return await ss_db.remove_cart_item(session_id, sku)


@app.delete("/sessions/{session_id}/cart", response_model=CartOut)
async def clear_cart(session_id: str):
    return await ss_db.clear_cart(session_id)


@app.delete("/sessions/{session_id}")
async def delete_session(session_id: str):
    await ss_db.delete_session(session_id)
    await ss_cache.invalidate(session_id)
    return {"status": "deleted", "session_id": session_id}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=HOST, port=PORT)
