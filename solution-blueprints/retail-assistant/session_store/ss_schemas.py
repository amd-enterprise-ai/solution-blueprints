# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class MessageIn(BaseModel):
    role: Literal["user", "assistant", "system", "tool"]
    content: str
    metadata: Optional[dict[str, Any]] = None


class MessageOut(BaseModel):
    id: int
    session_id: str
    role: str
    content: str
    metadata: Optional[dict[str, Any]] = None
    created_at: str


class ContextIn(BaseModel):
    context: dict[str, Any]
    # merge=True -> shallow-merge into existing context, merge=False -> replace wholesale
    merge: bool = Field(default=True)


class SessionContextOut(BaseModel):
    session_id: str
    context: dict[str, Any]
    # None for a session that has no context row yet (fresh session): get_context
    # returns updated_at=None in that case, and a non-Optional str here would
    # fail response validation -> 500 on the very first GET /context.
    updated_at: Optional[str] = None


# --- Cart ---------------------------------------------------------------------
# The cart is a set of line items per session (PK is session_id + sku). Item
# display fields are a snapshot taken at add-time so the cart renders without a
# round-trip to product-search and prices are pinned to when they were added.


class CartItemIn(BaseModel):
    sku: str = Field(min_length=1)
    # POST adds/increments by this amount; quantity is capped to catch obvious
    # bad input rather than to enforce a real inventory limit.
    quantity: int = Field(default=1, ge=1, le=999)
    title: Optional[str] = None
    unit_price: Optional[float] = Field(default=None, ge=0)
    currency: Optional[str] = None
    image_url: Optional[str] = None
    metadata: Optional[dict[str, Any]] = None


class CartItemQuantityIn(BaseModel):
    # PUT sets the absolute quantity. To remove an item use DELETE, not qty 0.
    quantity: int = Field(ge=1, le=999)


class CartItemOut(BaseModel):
    sku: str
    quantity: int
    title: Optional[str] = None
    unit_price: Optional[float] = None
    currency: Optional[str] = None
    image_url: Optional[str] = None
    metadata: Optional[dict[str, Any]] = None
    # unit_price * quantity, or null when the item has no known price
    line_total: Optional[float] = None
    updated_at: str


class CartOut(BaseModel):
    session_id: str
    items: list[CartItemOut]
    item_count: int  # sum of quantities across all lines
    subtotal: float  # sum of line_totals (unpriced items contribute 0)
    # single shared currency across the cart, or null if mixed / all unknown
    currency: Optional[str] = None
    updated_at: Optional[str] = None
