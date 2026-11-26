# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import hashlib
import hmac
import time

from app.security import verify_signature


def _sign(payload: bytes, secret: str, ts: int) -> str:
    message = str(ts).encode("utf-8") + b"." + payload
    digest = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()
    return f"t={ts},v1={digest}"


def test_verify_signature_accepts_correct_signature():
    secret = "test-secret"
    payload = b'{"dataset_name": "ddx-benchmark"}'
    header = _sign(payload, secret, int(time.time()))

    assert verify_signature(payload, header, secret) is True


def test_verify_signature_rejects_wrong_signature():
    payload = b"payload"
    header = f"t={int(time.time())},v1=deadbeef"

    assert verify_signature(payload, header, "secret") is False


def test_verify_signature_rejects_missing_header():
    assert verify_signature(b"payload", None, "secret") is False


def test_verify_signature_rejects_malformed_header():
    assert verify_signature(b"payload", "not-a-valid-format", "secret") is False


def test_verify_signature_rejects_empty_secret():
    payload = b"payload"
    # Even a "correctly" computed signature keyed on the empty secret itself
    # must be rejected -- an unconfigured secret must never validate anything.
    header = _sign(payload, "", int(time.time()))

    assert verify_signature(payload, header, "") is False


def test_verify_signature_rejects_stale_timestamp():
    secret = "test-secret"
    payload = b"payload"
    old_ts = int(time.time()) - 10_000  # far outside the default 300s window
    header = _sign(payload, secret, old_ts)

    assert verify_signature(payload, header, secret) is False


def test_verify_signature_rejects_non_ascii_header_without_raising():
    # hmac.compare_digest raises TypeError on non-ASCII str arguments --
    # this must be caught internally and return False, not propagate.
    assert verify_signature(b"payload", "t=123,v1=é", "secret") is False
