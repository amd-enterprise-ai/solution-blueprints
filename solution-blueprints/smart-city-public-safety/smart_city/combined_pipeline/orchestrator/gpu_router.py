# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
GPU visibility checks and device selection for the pipeline's processes.
"""

from __future__ import annotations

import glob
import logging
import os
from typing import Optional

logger = logging.getLogger(__name__)

KFD_DEVICE = "/dev/kfd"


def gpu_for_stream(stream_id: int, gpu_count: int) -> int:
    """Detector job queue that serves a stream; its device is this index plus DETECTOR_START_GPU."""
    if gpu_count <= 0:
        raise ValueError("gpu_count must be positive")
    return stream_id % gpu_count


def visible_gpu_count(default: int = 1) -> int:
    """Number of GPU devices this container can actually address.

    Under Kubernetes the device plugin renumbers the GPUs it allocates to 0..N-1,
    so a host GPU index means nothing inside the pod. ALLOCATED_GPUS carries the
    pod's own amd.com/gpu limit and is authoritative when present; otherwise fall
    back to counting the render nodes the container was given.
    """
    allocated = os.environ.get("ALLOCATED_GPUS", "").strip()
    if allocated:
        try:
            count = int(allocated)
        except ValueError:
            count = 0
        if count > 0:
            return count

    render_nodes = len(glob.glob("/dev/dri/renderD*"))
    if render_nodes > 0:
        return render_nodes

    return max(1, default)


def _owner_groups(paths: list[str]) -> str:
    """The group IDs that own the given device nodes, as text for a log message."""
    gids = set()
    for path in paths:
        try:
            gids.add(os.stat(path).st_gid)
        except OSError:
            continue
    return " and ".join(str(gid) for gid in sorted(gids)) or "unknown"


def gpu_access_error() -> Optional[str]:
    """Describe why this container cannot use the GPU, or None if it can.

    /dev/kfd and /dev/dri/render* are root:video and root:render mode 0660, so a
    non-root container without those groups cannot open them.
    """
    render_nodes = glob.glob("/dev/dri/renderD*")
    if not os.path.exists(KFD_DEVICE) or not render_nodes:
        missing = KFD_DEVICE if not os.path.exists(KFD_DEVICE) else "a render device under /dev/dri"
        return (
            f"{missing} does not exist in this container. Under Kubernetes the pod needs an "
            "amd.com/gpu request and the node the AMD GPU device plugin, which adds the GPU "
            "devices to the pod. Under compose the service needs /dev/kfd and /dev/dri in its "
            "devices."
        )
    process = f"This process runs as uid {os.getuid()} with groups {sorted(os.getgroups())}"
    add_group = (
        "Add the missing group ID to gpu.deviceGroups in the Helm values (VIDEO_GID or "
        "RENDER_GID in .env with compose), or set gpu.runAsRoot=true."
    )
    try:
        handle = os.open(KFD_DEVICE, os.O_RDWR)
    except PermissionError:
        return (
            f"cannot open {KFD_DEVICE}: permission denied. {process}, and the device is "
            f"owned by group {_owner_groups([KFD_DEVICE])}. {add_group}"
        )
    except OSError as exc:
        return f"cannot open {KFD_DEVICE}: {exc}"
    else:
        os.close(handle)

    if not any(os.access(path, os.R_OK | os.W_OK) for path in render_nodes):
        return (
            f"no render device under /dev/dri is readable and writable. {process}, and "
            f"the render devices are owned by group {_owner_groups(render_nodes)}. {add_group}"
        )
    return None


def require_gpu_access() -> None:
    """Exit when this container cannot use the GPU.

    Set ALLOW_CPU_FALLBACK=1 to downgrade this to a warning, for example on a
    workstation without an AMD GPU.
    """
    problem = gpu_access_error()
    if problem is None:
        return
    if cpu_fallback_allowed():
        logger.warning(
            "GPU unavailable (%s). ALLOW_CPU_FALLBACK is set, continuing on CPU; expect "
            "a small fraction of the configured streams to keep up.",
            problem,
        )
        return
    logger.error(
        "Refusing to start: GPU unavailable (%s). Fix the access problem above, or set "
        "ALLOW_CPU_FALLBACK=1 to run on the CPU deliberately.",
        problem,
    )
    raise SystemExit(1)


def cpu_fallback_allowed() -> bool:
    """Whether ALLOW_CPU_FALLBACK lets the models run without the GPU."""
    return os.environ.get("ALLOW_CPU_FALLBACK", "").strip() in ("1", "true", "yes")


def check_session_providers(providers: list[str], model_path: str) -> None:
    """Fail unless ONNX Runtime placed the model on MIGraphX.

    ONNX Runtime can fall back to its CPU provider when MIGraphX fails to initialise.
    ALLOW_CPU_FALLBACK turns this into a warning.
    """
    if providers and providers[0] == "MIGraphXExecutionProvider":
        return
    if cpu_fallback_allowed():
        logger.warning("%s runs on %s, not MIGraphX; ALLOW_CPU_FALLBACK is set", model_path, providers)
        return
    raise RuntimeError(
        f"{model_path} did not load on MIGraphX (providers: {providers}). See the MIGraphX errors "
        "above, or set ALLOW_CPU_FALLBACK=1 to run on the CPU deliberately."
    )


def resolve_detector_gpus(start: int, count: int, visible: int) -> tuple[int, int]:
    """Validate the detector's first device and device count against the devices present.

    Returns (start, count) with every detector device inside the allocation. A start index
    outside it is reported and replaced with device 0, and the count is cut to the devices
    from start on.
    """
    if visible < 1:
        raise ValueError("visible must be at least 1")
    if not 0 <= start < visible:
        logger.error(
            "Detector start GPU index %d does not exist in this container: only %d device(s) "
            "are visible (0..%d). Starting detection on device 0. Under Kubernetes the device "
            "plugin renumbers allocated GPUs, so set DETECTOR_START_GPU within the pod's "
            "amd.com/gpu allocation.",
            start,
            visible,
            visible - 1,
        )
        start = 0
    usable = visible - start
    if count > usable:
        logger.warning(
            "GPU_COUNT %d is more than the %d device(s) from index %d on; detecting on %d",
            count,
            usable,
            start,
            usable,
        )
    return start, max(1, min(count, usable))


def resolve_density_gpu(configured: int, visible: int) -> int:
    """Validate the density device index against the devices actually present.

    An index outside the allocation is reported and replaced with the last usable device.
    """
    if visible < 1:
        raise ValueError("visible must be at least 1")
    if 0 <= configured < visible:
        return configured
    fallback = visible - 1
    logger.error(
        "Density GPU index %d does not exist in this container: only %d device(s) "
        "are visible (0..%d). Falling back to device %d. Under Kubernetes the device "
        "plugin renumbers allocated GPUs, so set DENSITY_PHYSICAL_GPU within the "
        "pod's amd.com/gpu allocation.",
        configured,
        visible,
        visible - 1,
        fallback,
    )
    return fallback
