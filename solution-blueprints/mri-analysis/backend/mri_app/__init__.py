# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import os

# Containers have no display, so matplotlib must use its headless backend. This has to
# happen before anything in the package imports matplotlib.pyplot.
os.environ.setdefault("MPLBACKEND", "Agg")
