# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Overlay drawing: detection boxes and the density heatmap panel.
"""

from __future__ import annotations

import cv2
import numpy as np
from combined_pipeline.inference.vocabulary import CLASS_NAMES
from combined_pipeline.ipc.messages import Detection

# Keyed by COCO class id; other classes get a generated hue.
_CLASS_COLOR_RGB: dict[int, tuple[int, int, int]] = {
    0: (0, 230, 118),  # person
    2: (255, 80, 0),  # car
}


def _class_color_rgb(class_id: int) -> tuple[int, int, int]:
    if class_id in _CLASS_COLOR_RGB:
        return _CLASS_COLOR_RGB[class_id]
    hue = int((class_id * 137) % 180)
    hsv = np.array([[[hue, 240, 220]]], dtype=np.uint8)
    rgb = cv2.cvtColor(hsv, cv2.COLOR_HSV2RGB)[0, 0]
    return (int(rgb[0]), int(rgb[1]), int(rgb[2]))


def draw_detections(
    frame_rgb: np.ndarray,
    detections: list[Detection],
    *,
    count_label: str | None = None,
) -> None:
    """Draw detection boxes and class labels, and count_label if given, onto an HWC RGB uint8 frame in place."""
    fh, fw = frame_rgb.shape[:2]
    for d in detections:
        color = _class_color_rgb(d.class_id)
        label = CLASS_NAMES.get(d.class_id, str(d.class_id))
        bx1, by1 = max(0, int(d.x1)), max(0, int(d.y1))
        bx2, by2 = min(fw, int(d.x2)), min(fh, int(d.y2))
        if bx2 > bx1 and by2 > by1:
            roi = frame_rgb[by1:by2, bx1:bx2]
            bbox_overlay = roi.copy()
            bbox_overlay[:] = color
            cv2.addWeighted(bbox_overlay, 0.30, roi, 0.70, 0, dst=roi)
            cv2.rectangle(frame_rgb, (bx1, by1), (bx2, by2), color, 2, cv2.LINE_AA)
        lx, ly = bx1, max(by1 - 4, 14)
        cv2.putText(frame_rgb, label, (lx, ly), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 2, cv2.LINE_AA)
        cv2.putText(frame_rgb, label, (lx, ly), cv2.FONT_HERSHEY_SIMPLEX, 0.45, color, 1, cv2.LINE_AA)

    if count_label:
        cv2.putText(
            frame_rgb,
            count_label,
            (8, 24),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.65,
            (255, 255, 255),
            2,
            cv2.LINE_AA,
        )


def density_tile(frame_rgb: np.ndarray, infer_w: int, infer_h: int) -> np.ndarray:
    """Resize a whole HWC RGB frame to the density model's input size.

    The frame is stretched to the model's aspect ratio rather than cropped to it, so the
    model counts everyone in view and its heatmap maps back onto the full frame.
    """
    h, w = frame_rgb.shape[:2]
    if (w, h) == (infer_w, infer_h):
        return frame_rgb
    return cv2.resize(frame_rgb, (infer_w, infer_h), interpolation=cv2.INTER_AREA)


def compute_density_heatmap_rgb(density_map: np.ndarray, out_h: int, out_w: int) -> np.ndarray:
    """Build the HWC uint8 RGB heatmap for a density map at the requested size.

    Separate from the blend step so the normalise, gamma, blur, resize and colormap
    work can be cached per stream: density inference runs slower than detection, so
    several detection frames share one density map.
    """
    dm = np.maximum(density_map, 0).astype(np.float32)

    # Scale by the 99th percentile of positive values so the colormap spans the signal present.
    dm_positive = dm[dm > 1e-9]
    if dm_positive.size > 0:
        ceiling = float(np.percentile(dm_positive, 99))
        if ceiling > 1e-9:
            dm = (dm / ceiling).clip(0.0, 1.0)
        else:
            dm = np.zeros_like(dm)
    else:
        dm = np.zeros_like(dm)

    # Gamma < 1 lifts mid-range values so moderate density stays visible without clipping peaks.
    dm = np.power(dm, 0.6)

    # Light Gaussian blur on the native (small) map before upscaling so cell
    # boundaries blend smoothly instead of producing hard pixel-grid blocks.
    dm = cv2.GaussianBlur(dm, (0, 0), sigmaX=1.2)

    # Upsample with INTER_CUBIC for a smoother map.
    dm_resized = cv2.resize(dm, (out_w, out_h), interpolation=cv2.INTER_CUBIC)
    dm_resized = dm_resized.clip(0.0, 1.0)

    # COLORMAP_JET: blue -> cyan -> green -> yellow -> red for the thermal surveillance look.
    dm_uint8 = (dm_resized * 255).astype(np.uint8)
    heatmap_bgr = cv2.applyColorMap(dm_uint8, cv2.COLORMAP_JET)
    return np.ascontiguousarray(heatmap_bgr[:, :, ::-1])


def blend_heatmap_over_frame(frame_rgb: np.ndarray, heatmap_rgb: np.ndarray, alpha: float) -> np.ndarray:
    """Blend a heatmap of the same size over a copy of frame_rgb."""
    return cv2.addWeighted(frame_rgb, 1.0 - alpha, heatmap_rgb, alpha, 0)
