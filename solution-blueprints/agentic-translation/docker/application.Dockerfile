# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

FROM node:22.14.0-bookworm-slim AS frontend-build

WORKDIR /frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12.8-slim-bookworm

COPY app/requirements.txt /app/requirements.txt

RUN pip install --upgrade pip --no-cache-dir && \
    pip install --no-cache-dir -r /app/requirements.txt

COPY app/src /app/src
COPY --from=frontend-build /frontend/dist /app/frontend/dist
