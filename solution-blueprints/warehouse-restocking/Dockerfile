# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

# One image: the MuJoCo simulation, the JSON socket API, the web API with the agent and vision checks, and the
# React UI built by Vite.
FROM node:22.14.0-bookworm-slim@sha256:1c18d9ab3af4585870b92e4dbc5cac5a0dc77dd13df1a5905cea89fc720eb05b AS frontend

WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# Debian 13: Mesa 25, which drives current Radeon GPUs (RDNA 3 and RDNA 4).
FROM python:3.12.16-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

# Mesa EGL for headless rendering: on a Radeon GPU when /dev/dri is available, else in software (llvmpipe).
RUN apt-get update \
    && apt-get install -y --no-install-recommends libegl1 libegl-mesa0 libgl1 libgl1-mesa-dri \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY src/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src/restock /app/src/restock
COPY assets /app/assets
COPY configs /app/configs
COPY --from=frontend /src/frontend/dist /app/ui

ENV PYTHONPATH=/app/src \
    PYTHONUNBUFFERED=1 \
    RESTOCK_UI_DIR=/app/ui \
    RESTOCK_CONFIG=/app/configs/default.toml \
    MUJOCO_GL=egl \
    MESA_SHADER_CACHE_DISABLE=true
# 8080: web UI and HTTP API; 5555: JSON socket API for external orchestrators
EXPOSE 8080 5555

RUN useradd --uid 1000 --no-create-home --shell /usr/sbin/nologin appuser
USER 1000

CMD ["python", "-m", "restock.server"]
