# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import logging
import time
from contextlib import contextmanager

LOGGER = logging.getLogger("financial_stock_intelligence")


def configure_logging():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )


def token_count(response):
    usage = getattr(response, "usage_metadata", None) or {}
    if not usage:
        metadata = getattr(response, "response_metadata", None) or {}
        usage = metadata.get("token_usage", {}) or {}
    return usage.get("total_tokens") or usage.get("completion_tokens") or 0


@contextmanager
def timed_operation(operation, **fields):
    started = time.perf_counter()
    try:
        yield
    except Exception:
        LOGGER.exception("%s_failed", operation, extra=fields)
        raise
    finally:
        LOGGER.info(
            "%s_completed duration_ms=%d",
            operation,
            round((time.perf_counter() - started) * 1000),
            extra=fields,
        )
