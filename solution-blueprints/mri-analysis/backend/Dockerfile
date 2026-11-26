# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

# ---- Stage 1: build the React UI ----
FROM node:22-alpine AS frontend-build
WORKDIR /build
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# ---- Stage 2: FastAPI service that serves the built UI and runs the analysis ----
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 MPLBACKEND=Agg

# libglib2.0-0 is required by opencv; everything else the pipeline needs comes from wheels.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/mri_app ./mri_app
COPY --from=frontend-build /build/dist ./client_dist

EXPOSE 7861
# APP_PORT comes from the chart's deployment.ports.http, so changing the port in
# values.yaml moves the listener too. `exec` keeps uvicorn as PID 1 for clean shutdown.
CMD ["sh", "-c", "exec uvicorn --host 0.0.0.0 --port ${APP_PORT:-7861} mri_app.main:app"]
