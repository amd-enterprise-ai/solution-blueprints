# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Object classes the pipeline detects.

Detections carry the COCO id of their class, which the overlay colours and the person
count key on. The detector is prompted with the names, which are baked into the exported
model, so a class added here also has to be added to the export.
"""

from __future__ import annotations

CLASS_IDS: dict[str, int] = {"person": 0, "car": 2}
CLASS_NAMES: dict[int, str] = {class_id: name for name, class_id in CLASS_IDS.items()}
