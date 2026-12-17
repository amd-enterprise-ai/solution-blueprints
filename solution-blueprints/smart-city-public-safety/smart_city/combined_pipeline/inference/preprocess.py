# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Detector input preparation, run by every stream worker.
"""

from __future__ import annotations

import cv2
import numpy as np


def frame_to_infer_plane(rgb_hwc: np.ndarray, dst_chw: np.ndarray, infer_w: int, infer_h: int) -> None:
    """Write an RGB frame into dst_chw as a CHW uint8 plane at the detector's input size.

    Normalisation is part of the exported model, so the plane stays uint8 and the detector
    normalises on the GPU.
    """
    h, w = rgb_hwc.shape[:2]
    if (w, h) != (infer_w, infer_h):
        # The reference preprocessing antialiases when it downscales; INTER_AREA approximates
        # that, INTER_LINEAR does not.
        rgb_hwc = cv2.resize(rgb_hwc, (infer_w, infer_h), interpolation=cv2.INTER_AREA)
    np.copyto(dst_chw, rgb_hwc.transpose(2, 0, 1))
