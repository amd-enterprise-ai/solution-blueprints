# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

# =============================================================================
# PRIVATE IMAGE - NOT BUILT BY CI, NO PUBLIC IMAGE EXISTS.
#
# The ADMET model weights are not redistributable and are NOT in this
# repository. This image cannot build until you supply them:
#
#   1. Obtain the model archive from its owner.
#   2. From the blueprint root, run:
#        ./scripts/prepare-private-models.sh /path/to/models-archive.zip
#      That restores models/admet/ and models/retrodmta/.
#   3. Build and push to YOUR OWN registry:
#        docker compose -f docker/build.private.yaml build admet
#      then set `admet.enabled=true` and `admet.image=<your ref>` in values.
#
# AMD does not publish this image. docker/build.yaml deliberately omits it.
# =============================================================================
#
# This directory holds only the HTTP wrapper (app.py) and this Dockerfile. The
# library lives in packages/admet-predictor.
#
# Build from the BLUEPRINT ROOT (package + wrapper + models must be present):
#   docker build -f services/admet-predictor/Dockerfile -t admet-predictor:latest .
# Run:
#   docker run --rm -p 8084:8084 admet-predictor:latest
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PYTHONHASHSEED=0 \
    MODELS_DIR=/app/models

RUN apt-get update && apt-get install -y --no-install-recommends \
        libxrender1 libxext6 libgomp1 curl && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY services/admet-predictor/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

# build context = blueprint root: copy the package + wrapper; bake the models
# restored by scripts/prepare-private-models.sh
COPY packages/admet-predictor /app/admet-predictor
COPY services/admet-predictor/app.py /app/app.py
COPY models/admet /app/models
RUN pip install --no-cache-dir /app/admet-predictor

# self-test (fails the build if models/deps are broken)
RUN python -c "from admet_predictor import core as P; d=P.predict(['CC(=O)Oc1ccccc1C(=O)O']); assert d[0]['predictions']['logp']['mean'] is not None"

EXPOSE 8084
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD curl -fsS http://localhost:8084/health || exit 1
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8084"]
