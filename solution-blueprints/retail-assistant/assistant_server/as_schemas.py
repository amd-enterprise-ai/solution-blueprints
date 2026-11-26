# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from typing import Optional

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    session_id: str
    # message may be empty on an image-only turn (validated in main.py: at
    # least one of message / image must be present).
    message: str = ""
    # Optional uploaded image as a base64 data URI, e.g.
    # "data:image/png;base64,....". When present the turn is routed to
    # product_search: the VLM describes it and product-search does CLIP visual
    # similarity. Kept out of the log (content), only its presence is noted.
    image: Optional[str] = None


class ChatResponse(BaseModel):
    session_id: str
    route: str
    response: str
    # Pass-through of product-search's ProductResult dicts for the blocking
    # /chat path (the SSE path emits these via an `event: products` frame
    # instead). Empty when no search ran or nothing matched.
    products: list[dict] = Field(default_factory=list)
    # Full cart snapshot (session-store CartOut) on cart-action turns, so the
    # UI can update the cart in real time. None on search / chat turns (the SSE
    # path emits this via an `event: cart` frame instead).
    cart: Optional[dict] = None
