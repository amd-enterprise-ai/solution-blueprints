# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(slots=True)
class InferJob:
    """A frame waiting in shared memory for detection."""

    stream_id: int
    seq: int
    infer_slot: int
    ts_ns: int


@dataclass(slots=True)
class Detection:
    """One detected object in full-frame pixels; class_id is a COCO id."""

    x1: float
    y1: float
    x2: float
    y2: float
    class_id: int
    score: float


@dataclass(slots=True)
class InferResult:
    """Detections for one frame, routed back to its stream worker."""

    seq: int
    detections: list[Detection]
    count: int
    ts_ns: int = 0  # set when the job is queued; used for latency stats


def result_to_payload(r: InferResult) -> dict[str, Any]:
    return {
        "seq": r.seq,
        "count": r.count,
        "ts_ns": r.ts_ns,
        "detections": [
            {
                "x1": d.x1,
                "y1": d.y1,
                "x2": d.x2,
                "y2": d.y2,
                "class_id": d.class_id,
                "score": d.score,
            }
            for d in r.detections
        ],
    }


def payload_to_result(p: dict[str, Any]) -> InferResult:
    dets = [
        Detection(
            x1=float(x["x1"]),
            y1=float(x["y1"]),
            x2=float(x["x2"]),
            y2=float(x["y2"]),
            class_id=int(x["class_id"]),
            score=float(x["score"]),
        )
        for x in p["detections"]
    ]
    return InferResult(
        seq=int(p["seq"]),
        detections=dets,
        count=int(p["count"]),
        ts_ns=int(p.get("ts_ns", 0)),
    )
