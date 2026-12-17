# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Node GPU model, VRAM and architecture, read from the amdgpu driver's sysfs entries.

The orchestrator writes the model and VRAM beside the stats file, where the API serves them
to the dashboard, so the API needs no GPU of its own to show which GPUs the pipeline runs on.
"""

import logging
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# The API reads this file from the directory of the stats file it shares with the pipeline.
GPU_IDENTITY_FILE = "gpu_identity.json"

_DRM_ROOT = Path("/sys/class/drm")
_KFD_NODES = Path("/sys/devices/virtual/kfd/kfd/topology/nodes")

_BYTES_PER_GB = 1024**3


def _read(path: Path) -> Optional[str]:
    try:
        return path.read_text().strip() or None
    except OSError:
        return None


def read_gpu_identity() -> dict:
    """Return the node's GPU model and VRAM.

    Reports the first card, which stands for the node; mixed GPU models on one node are
    not supported.

    Returns:
        Mapping with ``name`` (str or None), ``vram_gb`` (int or None) and ``count``
        (int). ``name`` is None where the driver exposes no product name.
    """
    names: list[str] = []
    vram: Optional[int] = None

    try:
        cards = sorted(
            (p for p in _DRM_ROOT.glob("card*") if p.name[4:].isdigit()),
            key=lambda p: int(p.name[4:]),
        )
    except OSError:
        logger.debug("GPU identity: %s is not readable", _DRM_ROOT)
        return {"name": None, "vram_gb": None, "count": 0}

    for card in cards:
        name = _read(card / "device" / "product_name")
        if not name:
            continue
        names.append(name)
        if vram is None:
            total = _read(card / "device" / "mem_info_vram_total")
            if total and total.isdigit():
                vram = round(int(total) / _BYTES_PER_GB)

    if not names:
        logger.debug("GPU identity: no card exposed a product_name")
        return {"name": None, "vram_gb": None, "count": 0}

    return {
        "name": names[0],
        "vram_gb": vram,
        "count": len(names),
    }


def _node_property(properties: str, name: str) -> int:
    """Return a numeric property of a KFD node, 0 when it has none."""
    for line in properties.splitlines():
        key, _, value = line.partition(" ")
        if key == name and value.strip().isdigit():
            return int(value)
    return 0


def _gpu_properties() -> list[str]:
    """Return the properties of each GPU this container can use.

    The GPUs come in the order ROCR_VISIBLE_DEVICES counts them: the KFD topology nodes in
    order, leaving out CPUs and the GPUs this container may not open, whose properties
    cannot be read.
    """
    try:
        nodes = sorted((p for p in _KFD_NODES.iterdir() if p.name.isdigit()), key=lambda p: int(p.name))
    except OSError:
        return []
    properties = [_read(node / "properties") or "" for node in nodes]
    return [text for text in properties if _node_property(text, "gfx_target_version") > 0]


def gpu_architecture(device_index: int) -> Optional[str]:
    """Return the architecture of a GPU this container can use, for example "gfx942".

    device_index counts the GPUs the way ROCR_VISIBLE_DEVICES does. None when the index
    names no such GPU.
    """
    gpus = _gpu_properties()
    if not 0 <= device_index < len(gpus):
        return None
    version = _node_property(gpus[device_index], "gfx_target_version")
    major, minor, stepping = version // 10000, version // 100 % 100, version % 100
    return f"gfx{major}{minor:x}{stepping:x}"


def gpu_render_node(device_index: int) -> Optional[str]:
    """Return the DRM render node of a GPU this container can use, for example "/dev/dri/renderD129".

    device_index counts the GPUs the way ROCR_VISIBLE_DEVICES does, and an index past the
    last GPU means the last one. None when the container has no GPU or the driver names no
    render node for it.
    """
    gpus = _gpu_properties()
    if not gpus or device_index < 0:
        return None
    minor = _node_property(gpus[min(device_index, len(gpus) - 1)], "drm_render_minor")
    return f"/dev/dri/renderD{minor}" if minor else None
