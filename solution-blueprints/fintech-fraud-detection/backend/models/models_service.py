# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""BentoML service exposing both fraud models on one device."""

from __future__ import annotations

import os


def _cgroup_v2_cpu_limit() -> int | None:
    try:
        with open("/sys/fs/cgroup/cpu.max") as f:
            quota, period = f.read().split()
    except (FileNotFoundError, ValueError):
        return None
    if quota == "max":
        return None
    return max(1, int(quota) // int(period))


def _cgroup_v1_cpu_limit() -> int | None:
    try:
        with open("/sys/fs/cgroup/cpu/cpu.cfs_quota_us") as f:
            quota_us = int(f.read())
        with open("/sys/fs/cgroup/cpu/cpu.cfs_period_us") as f:
            period_us = int(f.read())
    except (FileNotFoundError, ValueError):
        return None
    if quota_us <= 0:
        return None
    return max(1, quota_us // period_us)


def _cgroup_cpu_limit() -> int:
    return _cgroup_v2_cpu_limit() or _cgroup_v1_cpu_limit() or os.cpu_count() or 1


CPU_THREADS = _cgroup_cpu_limit()
for _var in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_var, str(CPU_THREADS))

import pathlib  # noqa: E402

import bentoml  # noqa: E402
from predictor_gnn import GNNPredictor  # noqa: E402
from predictor_xgb import XGBPredictor  # noqa: E402
from pydantic import BaseModel  # noqa: E402

SERVICE_NAME = "fraud-models"
GNN_MODEL_NAME = "fraud-gnn"
XGB_MODEL_NAME = "fraud-xgb"

# config.yaml lives one level up (backend/), resolve at import time
_CFG_PATH = str(pathlib.Path(__file__).resolve().parent / "config.yaml")


def _as_bool(value) -> bool:
    """Coerce a tensor-input value to bool, accepting the JSON string forms."""
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() not in {"false", "0", "none", ""}


class _TensorInput(BaseModel):
    name: str
    shape: list[int]
    datatype: str
    data: list


class _TensorOutput(BaseModel):
    name: str
    shape: list[int]
    datatype: str
    data: list


class InferRequest(BaseModel):
    inputs: list[_TensorInput]


class InferResponse(BaseModel):
    outputs: list[_TensorOutput]


@bentoml.service(name=SERVICE_NAME)
class ModelsService:
    def __init__(self):
        self._gnn = GNNPredictor(config_path=_CFG_PATH)
        self._xgb = XGBPredictor(config_path=_CFG_PATH)

    @bentoml.api(route=f"/models/{GNN_MODEL_NAME}/infer")
    def gnn_infer(self, request: InferRequest) -> InferResponse:
        by_name = {inp.name: inp.data for inp in request.inputs}

        transactions: list[dict] = by_name["transactions"]

        # Mode comes from the orchestrator as a single-element BYTES input.
        # Fallback: "isolated" (no graph edges).
        mode_data = by_name.get("mode")
        mode: str = str(mode_data[0]) if mode_data else "isolated"

        # Whether the transaction joins the rolling graph. Fallback: True.
        record_data = by_name.get("record")
        record: bool = _as_bool(record_data[0]) if record_data else True

        if len(transactions) == 1:
            results = [self._gnn.score(transactions[0], mode=mode, record=record)]
        else:
            results = self._gnn.score_batch(transactions, mode=mode)

        n = len(results)
        probs = [r["fraud_probability"] for r in results]
        embeddings = [r["embedding"] for r in results]
        embed_dim = len(embeddings[0]) if embeddings else 64

        return InferResponse(
            outputs=[
                _TensorOutput(name="fraud_probability", shape=[n], datatype="FP32", data=probs),
                _TensorOutput(name="embedding", shape=[n, embed_dim], datatype="FP32", data=embeddings),
            ]
        )

    @bentoml.api(route=f"/models/{GNN_MODEL_NAME}/reset")
    def gnn_reset(self) -> dict:
        """Clear the rolling neighbour graph (called when the stream is stopped)."""
        self._gnn.reset_graph()
        return {"status": "ok"}

    @bentoml.api(route=f"/models/{XGB_MODEL_NAME}/infer")
    def xgb_infer(self, request: InferRequest) -> InferResponse:
        by_name = {inp.name: inp.data for inp in request.inputs}

        transactions: list[dict] = by_name["transactions"]
        embeddings: list[list[float]] = by_name.get("embeddings", [])

        results = self._xgb.score_batch(transactions, gnn_embeddings=embeddings)
        n = len(results)

        # Return [[p_clean, p_fraud], ...] — orchestrator reads index [1] for p_fraud
        probs = [[1.0 - r["fraud_probability"], r["fraud_probability"]] for r in results]

        return InferResponse(
            outputs=[
                _TensorOutput(name="probabilities", shape=[n, 2], datatype="FP32", data=probs),
            ]
        )
