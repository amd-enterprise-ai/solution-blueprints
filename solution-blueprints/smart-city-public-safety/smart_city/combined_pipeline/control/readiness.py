# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import socket
import time
from typing import Any


def wait_tcp(host: str, port: int, timeout_s: float = 90.0, stop_event: Any = None) -> bool:
    """Block until host:port accepts TCP connections, timeout_s elapses or stop_event is set."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if stop_event is not None and stop_event.is_set():
            return False
        try:
            with socket.create_connection((host, port), timeout=2.0):
                return True
        except OSError:
            time.sleep(0.25)
    return False
