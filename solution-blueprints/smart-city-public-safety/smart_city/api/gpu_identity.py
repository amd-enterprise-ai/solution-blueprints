# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Node GPU model and VRAM, as recorded by the pipeline.

The pipeline runs on the GPUs and writes them to gpu_identity.json beside the stats file it
shares with the API, so the API needs no GPU of its own and can run on any node.
"""

import json
from pathlib import Path

# Written by combined_pipeline/control/gpu_identity.py.
_GPU_IDENTITY_FILE = "gpu_identity.json"


def read_gpu_identity(stats_file: str) -> dict:
    """Return the GPU model, VRAM and card count the pipeline recorded.

    Args:
        stats_file: Path of the pipeline stats file; the GPU identity sits beside it.

    Returns:
        Mapping with ``name`` (str or None), ``vram_gb`` (int or None) and ``count``
        (int), all unknown until the pipeline has written the file.
    """
    try:
        data = json.loads((Path(stats_file).parent / _GPU_IDENTITY_FILE).read_text())
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict):
        data = {}
    name, vram, count = data.get("name"), data.get("vram_gb"), data.get("count")
    return {
        "name": name if isinstance(name, str) and name else None,
        "vram_gb": vram if isinstance(vram, int) else None,
        "count": count if isinstance(count, int) else 0,
    }
