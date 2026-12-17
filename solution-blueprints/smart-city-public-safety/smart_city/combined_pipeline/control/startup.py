# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Load config/pipeline.yaml and apply environment overrides.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml


def load_pipeline_config(path: str | Path | None = None) -> dict[str, Any]:
    """Load pipeline.yaml from path, PIPELINE_CONFIG or the bundled file, and apply environment overrides."""
    if path is None:
        path = os.environ.get("PIPELINE_CONFIG") or (
            Path(__file__).resolve().parent.parent / "config" / "pipeline.yaml"
        )
    p = Path(path)
    with p.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    if not isinstance(data, dict):
        raise ValueError(f"Invalid YAML root in {p}")
    return _apply_env_overrides(data)


# Settings that vary per deployment, so environment variables set them. Each resolves as
# env var, then pipeline.yaml (for standalone runs with a custom file), then this table.
# Model paths, batch sizes, inference sizes and MIGraphX options live in pipeline.yaml.
_DEPLOYMENT_DEFAULTS: dict[tuple[str, str], Any] = {
    ("streams", "count"): 50,
    ("streams", "input_base_rtsp"): "rtsp://mediamtx:8554/cam",
    ("density", "display_streams"): 50,
    ("density", "physical_gpu"): 1,
    ("density", "frame_interval"): 1,
    ("mediamtx", "host"): "mediamtx",
}


def _resolve(
    cfg: dict[str, Any],
    section: str,
    key: str,
    env_var: str,
    cast: Any = str,
) -> None:
    """Populate cfg[section][key] using env > yaml > built-in default."""
    sect = cfg.setdefault(section, {})
    raw = os.environ.get(env_var)
    if raw is not None and raw != "":
        sect[key] = cast(raw)
        return
    if key in sect:
        return  # YAML already supplied a value
    sect[key] = _DEPLOYMENT_DEFAULTS[(section, key)]


def _apply_env_overrides(cfg: dict[str, Any]) -> dict[str, Any]:
    """Apply environment overrides.

    Deployment settings resolve as env var, then YAML, then the defaults above; the remaining
    variables replace a YAML value only when set.
    """
    stream_count = os.environ.get("STREAM_COUNT") or os.environ.get("NUM_STREAMS")
    if stream_count:
        cfg.setdefault("streams", {})["count"] = int(stream_count)
    elif "count" not in cfg.get("streams", {}):
        cfg.setdefault("streams", {})["count"] = _DEPLOYMENT_DEFAULTS[("streams", "count")]

    _resolve(cfg, "streams", "input_base_rtsp", "INPUT_BASE_RTSP")
    _resolve(cfg, "mediamtx", "host", "MEDIAMTX_HOST")
    _resolve(cfg, "density", "display_streams", "DENSITY_DISPLAY_STREAMS", cast=int)
    _resolve(cfg, "density", "physical_gpu", "DENSITY_PHYSICAL_GPU", cast=int)
    _resolve(cfg, "density", "frame_interval", "DENSITY_EVERY_N_FRAMES", cast=int)

    # The variables below are optional: unset keeps the pipeline.yaml value or the reader's
    # default.
    if v := os.environ.get("GPU_COUNT"):
        cfg.setdefault("streams", {})["gpu_count"] = int(v)
    if v := os.environ.get("DETECTOR_MODEL_PATH"):
        cfg.setdefault("detector", {})["model_path"] = v
    if v := os.environ.get("OUTPUT_BASE_RTSP"):
        cfg.setdefault("_env", {})["output_base_rtsp"] = v
    if v := os.environ.get("DECODE_MODE"):
        cfg.setdefault("ingest", {})["decode_mode"] = v
    if v := os.environ.get("HW_DECODE_VAAPI_GPU"):
        cfg.setdefault("ingest", {})["hw_decode_vaapi_gpu"] = int(v)
    if v := os.environ.get("HW_DECODE_MAX_STREAMS"):
        cfg.setdefault("ingest", {})["hw_decode_max_streams"] = int(v)
    if v := os.environ.get("HW_DECODE_STAGGER_MS"):
        cfg.setdefault("ingest", {})["hw_decode_stagger_ms"] = int(v)
    if v := os.environ.get("DETECTOR_REPLICAS_PER_GPU"):
        cfg.setdefault("detector", {})["replicas_per_gpu"] = int(v)
    if v := os.environ.get("DETECTOR_BATCH_SIZE"):
        cfg.setdefault("detector", {})["batch_size"] = int(v)
    if v := os.environ.get("DETECTOR_START_GPU"):
        cfg.setdefault("detector", {})["start_gpu_id"] = int(v)
    if v := os.environ.get("DENSITY_ENABLED"):
        cfg.setdefault("density", {})["enabled"] = v.lower() in ("1", "true", "yes")
    if v := os.environ.get("SHMEM_SLOTS_PER_STREAM"):
        cfg.setdefault("shmem", {})["slots_per_stream"] = int(v)
    if v := os.environ.get("PAIRED_OUTPUT_FPS"):
        cfg.setdefault("output", {})["fps"] = int(v)
    return cfg


def output_rtsp_url(base: str, stream_index_one_based: int, suffix: str) -> str:
    return f"{base}{stream_index_one_based}{suffix}"
