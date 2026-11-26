# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

# ─────────────────────────────────────────────
# Stage 1: build wheels
# ─────────────────────────────────────────────
# Base pinned by digest (multi-arch index, so amd64/arm64 both still resolve).
# Re-resolve on a version bump: docker buildx imagetools inspect python:3.11-slim
FROM python:3.11-slim@sha256:9534e5a8e315485d4061ed659af0fd78a284c015f9b73661b41d6bab25604534 AS builder

WORKDIR /build

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .

RUN pip install --upgrade pip \
 && pip wheel --no-cache-dir --wheel-dir /wheels -r requirements.txt

# ─────────────────────────────────────────────
# Stage 2: runtime
# ─────────────────────────────────────────────
FROM python:3.11-slim@sha256:9534e5a8e315485d4061ed659af0fd78a284c015f9b73661b41d6bab25604534 AS runtime

WORKDIR /app

ENV PYTHONPATH=/app

COPY --from=builder /wheels /wheels
RUN pip install --no-cache-dir --no-index --find-links=/wheels /wheels/*.whl \
 && rm -rf /wheels

COPY *.py ./

RUN useradd -m appuser \
 && mkdir -p /artifacts/snomed_release \
 && chown -R appuser:appuser /artifacts
USER appuser

# One-shot job, not a long-running API — no EXPOSE, no server.
CMD ["python", "main.py"]
