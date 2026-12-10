# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""ADMET predictor: consensus (XGBoost + Chemprop-MTL + CheMeleon-MTL) predictions for 7
physicochemical / ADME endpoints, with a double applicability-domain score."""
from admet_predictor import core

__all__ = ["core"]
__version__ = "1.0.0"
