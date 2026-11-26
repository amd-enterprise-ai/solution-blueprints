# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

# Base pinned by digest (multi-arch index, so amd64/arm64 both still resolve).
# Re-resolve on a version bump: docker buildx imagetools inspect python:3.11-slim
FROM python:3.11-slim@sha256:9534e5a8e315485d4061ed659af0fd78a284c015f9b73661b41d6bab25604534 AS runtime

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip \
 && pip install --no-cache-dir -r requirements.txt

COPY app/ ./app/
COPY ddx_dataset/rubric.json ./ddx_dataset/rubric.json
COPY seed_dataset.py ./seed_dataset.py
COPY register_llm_connection.py ./register_llm_connection.py
COPY ddx_dataset/cases.jsonl ./ddx_dataset/cases.jsonl

RUN useradd -m appuser
USER appuser

# Binds a high port, not 80/443 -- appuser is non-root and can't bind sub-1024
# ports. The eval-nginx service fronts this on port 80 for Langfuse's
# webhook trigger, which only permits calling out to ports 80/443.
EXPOSE 8020

CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8020"]
