# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Application entry point.

Run with::

    uvicorn smart_city.main:app --host 0.0.0.0 --port 8000

Run a single worker: the density cache, report jobs and WebSocket subscribers live in
process memory, and each worker starts its own writers and alert engine.
"""

import logging
import os

from smart_city.api.app import create_app
from smart_city.core.config import load_config

# force=True replaces any handler a library installed while being imported.
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(name)s %(levelname)s %(message)s",
    force=True,
)

app = create_app(config=load_config())
