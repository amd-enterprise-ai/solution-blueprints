# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""FastAPI application for the"""


import asyncio
import logging
import sys
from contextlib import asynccontextmanager

from api.common import router as common_router
from api.routes import router
from fastapi import FastAPI

# Configure logging with simple format
logging.basicConfig(
    level=logging.INFO,
    format="%(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
    force=True,
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Drain running pipelines on shutdown so jobs are not silently abandoned."""
    yield
    # Import here to avoid a circular import at module level.
    from bootstrap import podcast_service  # noqa: PLC0415

    running = dict(podcast_service._running)
    if running:
        logger.info("Shutdown: cancelling %d active pipeline(s)…", len(running))
        for task in running.values():
            task.cancel()
        await asyncio.gather(*running.values(), return_exceptions=True)
        logger.info("Shutdown: all pipelines drained.")


app = FastAPI(title="PDF to Podcast", version="1.0.0", lifespan=lifespan)
app.include_router(common_router)
app.include_router(router)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=False)
