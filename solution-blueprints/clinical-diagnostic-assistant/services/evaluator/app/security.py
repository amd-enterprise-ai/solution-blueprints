# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import hashlib
import hmac
import time
from typing import Optional


def verify_signature(
    payload: bytes,
    signature_header: Optional[str],
    secret: str,
    max_age_seconds: int = 300,
) -> bool:
    """Verify Langfuse's webhook signature.

    Langfuse signs webhooks Stripe-style: the header is
    "t=<unix_timestamp>,v1=<hex_digest>", and the signed message is the
    timestamp, a literal ".", then the raw request body -- NOT the body
    alone. The timestamp also bounds how old an accepted request can be
    (max_age_seconds), since Langfuse signs a timestamp specifically so a
    captured, otherwise-valid request can't be replayed indefinitely.

    An empty `secret` always returns False -- a webhook secret that was
    never configured must never be treated as "no signature required."

    Returns False (never raises) for any malformed/missing input, including
    non-ASCII header content (hmac.compare_digest raises TypeError on
    non-ASCII str arguments; that's caught here rather than propagating).
    """
    if not secret or not signature_header:
        return False

    try:
        parts = dict(p.split("=", 1) for p in signature_header.split(",") if "=" in p)
        ts = parts.get("t")
        provided = parts.get("v1")
        if not ts or not provided:
            return False
        if abs(time.time() - int(ts)) > max_age_seconds:
            return False

        message = ts.encode("utf-8") + b"." + payload
        expected = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, provided)
    except (ValueError, TypeError, UnicodeEncodeError):
        return False
