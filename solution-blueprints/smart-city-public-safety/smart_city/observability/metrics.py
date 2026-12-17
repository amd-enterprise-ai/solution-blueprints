# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Prometheus metrics registry for the Smart City platform."""

from prometheus_client import Counter, Gauge, Histogram

# ------------------------------------------------------------------
# Crowd density
# ------------------------------------------------------------------
CROWD_DENSITY_GAUGE = Gauge(
    "smart_city_crowd_density_persons",
    "Current person count in a zone.",
    ["stream_id", "zone_id"],
)

# ------------------------------------------------------------------
# Alerts
# ------------------------------------------------------------------
ALERTS_FIRED = Counter(
    "smart_city_alerts_fired_total",
    "Total crowd alerts fired.",
    ["stream_id", "zone_id", "severity", "violation_type"],
)

ALERTS_ACKNOWLEDGED = Counter(
    "smart_city_alerts_acknowledged_total",
    "Total crowd alerts acknowledged by operators.",
    ["stream_id", "zone_id"],
)

# ------------------------------------------------------------------
# HTTP / WebSocket
# ------------------------------------------------------------------
HTTP_REQUEST_DURATION = Histogram(
    "smart_city_http_request_duration_seconds",
    "FastAPI HTTP request duration in seconds.",
    ["method", "path", "status_code"],
    buckets=[0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0],
)

WEBSOCKET_CONNECTIONS = Gauge(
    "smart_city_websocket_connections_active",
    "Number of active WebSocket connections.",
    ["channel"],
)

# ------------------------------------------------------------------
# Stream / pipeline throughput
# ------------------------------------------------------------------
ACTIVE_STREAMS = Gauge(
    "smart_city_active_streams",
    "Number of active camera streams currently producing data.",
)

STREAM_FPS = Gauge(
    "smart_city_stream_fps",
    "Frames per second for a camera stream.",
    ["stream_id"],
)

TOTAL_CROWD_COUNT = Gauge(
    "smart_city_total_crowd_count",
    "Sum of person counts across all active zones.",
)
