# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Shared-memory slot pool of the CHW planes stream workers prepare for the detector.
"""

from __future__ import annotations

from multiprocessing.shared_memory import SharedMemory

import numpy as np


class FrameStore:
    """Fixed-layout shared memory pool of NCHW detector input tensors."""

    def __init__(
        self,
        *,
        num_slots: int,
        infer_height: int,
        infer_width: int,
        infer_dtype: np.dtype,
        infer_shm: SharedMemory | None = None,
    ) -> None:
        self.num_slots = num_slots
        self.infer_height = infer_height
        self.infer_width = infer_width
        self.infer_dtype = infer_dtype

        infer_nbytes = num_slots * 3 * infer_height * infer_width * np.dtype(infer_dtype).itemsize
        if infer_shm is None:
            self.infer_shm = SharedMemory(create=True, size=infer_nbytes)
            self._owns_infer = True
        else:
            self.infer_shm = infer_shm
            self._owns_infer = False

        self._infer_arr = np.ndarray(
            (num_slots, 3, infer_height, infer_width),
            dtype=infer_dtype,
            buffer=self.infer_shm.buf,
        )

    @property
    def infer_shm_name(self) -> str:
        return self.infer_shm.name

    def infer_view(self, slot: int) -> np.ndarray:
        """CHW detector input plane in slot."""
        return self._infer_arr[slot]

    def close(self) -> None:
        """Detach this process from the pool."""
        self.infer_shm.close()

    def unlink(self) -> None:
        """Destroy the pool if this instance created it."""
        if self._owns_infer:
            try:
                self.infer_shm.unlink()
            except FileNotFoundError:
                # Already unlinked by another process; nothing to do.
                pass


def attach_frame_store(
    *,
    infer_shm_name: str,
    num_slots: int,
    infer_height: int,
    infer_width: int,
    infer_dtype: np.dtype,
) -> FrameStore:
    """Attach to a pool created by another process."""
    return FrameStore(
        num_slots=num_slots,
        infer_height=infer_height,
        infer_width=infer_width,
        infer_dtype=infer_dtype,
        infer_shm=SharedMemory(name=infer_shm_name),
    )


def global_slot(stream_id: int, slots_per_stream: int, local_slot: int) -> int:
    """Index of a stream's local slot in the shared pool."""
    return stream_id * slots_per_stream + local_slot
