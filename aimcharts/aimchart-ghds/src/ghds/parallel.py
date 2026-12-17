# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT
#
# Helpers for running the independent steps of a check at the same time. Results keep the order of
# the input, so the output does not depend on which call finishes first.

import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, List, Sequence, TypeVar

T = TypeVar("T")
R = TypeVar("R")

DEFAULT_CONCURRENCY = 6


def parallel_map(fn: Callable[[T], R], items: Sequence[T]) -> List[R]:
    """fn applied to every item, run at the same time, in input order. The first exception is raised."""
    if len(items) < 2:
        return [fn(item) for item in items]
    with ThreadPoolExecutor(max_workers=len(items)) as pool:
        return [future.result() for future in [pool.submit(fn, item) for item in items]]


def limit_calls(fn: Callable[..., R], limit: int) -> Callable[..., R]:
    """fn, but at most `limit` calls run at once; further callers wait."""
    gate = threading.BoundedSemaphore(max(1, limit))

    def limited(*args, **kwargs):
        with gate:
            return fn(*args, **kwargs)

    return limited


def one_at_a_time(fn: Callable[..., R]) -> Callable[..., R]:
    """fn, with calls from different threads taken in turn (for the NLI model, which already uses all CPUs)."""
    return limit_calls(fn, 1)
