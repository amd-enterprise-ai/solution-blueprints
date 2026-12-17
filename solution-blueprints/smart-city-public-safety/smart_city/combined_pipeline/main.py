# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Entry point: loads config, checks GPU access, exports DM-Count if needed and runs the pipeline.
"""

from __future__ import annotations

import argparse
import logging
import time
from pathlib import Path

from combined_pipeline.control.startup import load_pipeline_config
from combined_pipeline.control.stats import stats_file, stream_snapshot, write_json_file
from combined_pipeline.inference.export_dm_count import export_dm_count_onnx
from combined_pipeline.orchestrator.gpu_router import require_gpu_access
from combined_pipeline.orchestrator.pipeline import run_pipeline

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
)
logger = logging.getLogger(__name__)


def _export_dm_count_onnx(cfg: dict) -> None:
    """Export the DM-Count weights to ONNX on the CPU when no exported model is present.

    Runs before any GPU process starts. The density server loads the result through ONNX
    Runtime's MIGraphX provider.
    """
    density_cfg = cfg["density"]
    if not density_cfg.get("enabled", True):
        return

    onnx_path = density_cfg["onnx_path"]
    if onnx_path and Path(onnx_path).exists():
        logger.info("DM-Count ONNX already exists at %s, skipping export", onnx_path)
        return

    weights = density_cfg.get("weights_path")
    if not weights or not Path(weights).exists():
        logger.error(
            "Crowd density is off: no DM-Count ONNX at %s and no weights at %s to export one. "
            "Counts come from detection alone and no density heatmap is published. Restore the "
            "ONNX (a volume mounted over /app/models hides the one in the image), or set "
            "DENSITY_ENABLED=0 to run detection only.",
            onnx_path,
            weights,
        )
        density_cfg["enabled"] = False
        return

    batch_size = int(density_cfg["batch_size"])
    infer_w = int(density_cfg["infer_width"])
    infer_h = int(density_cfg["infer_height"])

    if not export_dm_count_onnx(weights, onnx_path, batch_size, infer_w, infer_h):
        logger.error("DM-Count ONNX export failed; crowd density is off")
        density_cfg["enabled"] = False


def _report_offline(stream_count: int) -> None:
    """Report every stream OFFLINE in the stats file.

    The orchestrator reports its own stop. This covers a failure before it starts, which
    would otherwise leave the dashboard showing streams that are still starting.
    """
    try:
        write_json_file(stats_file(), stream_snapshot({}, stream_count, {}, time.time(), stopping=True))
    except OSError as exc:
        logger.warning("Cannot write pipeline stats to %s: %s", stats_file(), exc)


def main() -> None:
    parser = argparse.ArgumentParser(description="OmDet-Turbo and DM-Count video pipeline with RTSP output")
    parser.add_argument(
        "--config",
        default=None,
        help="Path to pipeline YAML (default: combined_pipeline/config/pipeline.yaml)",
    )
    args = parser.parse_args()

    cfg = load_pipeline_config(args.config)

    try:
        # Checked before anything expensive starts, so a container without GPU access fails at
        # once with the reason.
        require_gpu_access()
        _export_dm_count_onnx(cfg)
    except BaseException:
        _report_offline(int(cfg["streams"]["count"]))
        raise

    run_pipeline(cfg=cfg)


if __name__ == "__main__":
    main()
