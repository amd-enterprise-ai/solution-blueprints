# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Export DM-Count VGG19 model to ONNX for MIGraphX inference.

Runs on the CPU and never initialises the GPU. The density server loads the result through
ONNX Runtime's MIGraphX provider.
"""
from __future__ import annotations

import logging
from pathlib import Path

logger = logging.getLogger(__name__)


def _export(weights_path: str, output_path: str, batch_size: int, infer_w: int, infer_h: int) -> None:
    # Every spawned pipeline process re-imports the entry module and with it this one, so torch
    # is imported here, where only an export loads it.
    import torch
    import torch.nn as nn
    from models.dm_count import VGG19DensityModel

    class _ExportWrapper(nn.Module):
        def __init__(self, base: VGG19DensityModel) -> None:
            super().__init__()
            self.base = base

        def forward(self, x: torch.Tensor) -> torch.Tensor:
            # Return only the raw density map; count = density.sum()
            mu, _ = self.base(x)
            return mu

    logger.info("Loading DM-Count weights from %s (CPU only)", weights_path)
    model = VGG19DensityModel()
    state = torch.load(weights_path, map_location="cpu", weights_only=False)
    model.load_state_dict(state)
    model.eval()

    export_model = _ExportWrapper(model)
    dummy = torch.zeros(batch_size, 3, infer_h, infer_w, dtype=torch.float32)

    logger.info(
        "Exporting DM-Count ONNX (batch=%d input=%dx%d) to %s",
        batch_size,
        infer_w,
        infer_h,
        output_path,
    )
    # dynamo=False forces the legacy TorchScript-based exporter (no onnxscript needed).
    torch.onnx.export(
        export_model,
        dummy,
        output_path,
        dynamo=False,
        opset_version=17,
        input_names=["input"],
        output_names=["density_map"],
        dynamic_axes=None,  # MIGraphX compiles for a fixed shape
    )
    logger.info("DM-Count ONNX export complete: %s", output_path)


def export_dm_count_onnx(
    weights_path: str,
    output_path: str,
    batch_size: int,
    infer_w: int,
    infer_h: int,
) -> bool:
    """Export DM-Count to ONNX. Returns True on success, False on failure."""
    out = Path(output_path)
    if out.exists():
        logger.info("DM-Count ONNX already exists at %s, skipping export", output_path)
        return True
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        _export(weights_path, output_path, batch_size, infer_w, infer_h)
        return True
    except Exception:
        logger.exception("DM-Count ONNX export failed")
        return False
