# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

# Boltz-2 adapter: serves /score and /health and forwards each molecule to the
# Boltz2 AIM (POST /v1/inference). The AIM runs as its own container in the
# pod, so this image holds no ROCm, torch or Boltz.
#
# Build from the BLUEPRINT ROOT (solution-blueprints/cofolding-agent):
#   docker build -f services/boltz/Dockerfile -t cofolding-boltz .
#
# Or through compose:
#   docker compose -f docker/build.yaml build boltz

FROM python:3.12.16-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

ENV PYTHONUNBUFFERED=1

WORKDIR /app
COPY services/boltz/requirements.txt /app/
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY services/boltz/app.py services/boltz/mmseqs2.py /app/
# The import check turns a silent install failure into a build failure.
RUN python -c "import fastapi, httpx, uvicorn; from rdkit import Chem; import app; print('boltz adapter deps OK')"

# Runs as root like the other services: /shared is written by several pods.
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=900s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8080/health', timeout=4)" || exit 1
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8080"]
