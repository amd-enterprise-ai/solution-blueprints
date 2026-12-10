# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

# PoseBusters physical pose validation service.
#
# This service is self-contained: its build context is THIS directory, not the
# blueprint root.
#
#   docker build -t cofolding-posebusters services/posebusters
#
# Or through compose:
#   docker compose -f docker/build.yaml build posebusters

FROM python:3.11-slim@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34
COPY requirements.txt /app/
RUN pip install --no-cache-dir -r /app/requirements.txt
COPY app.py /app/
WORKDIR /app
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8080"]
