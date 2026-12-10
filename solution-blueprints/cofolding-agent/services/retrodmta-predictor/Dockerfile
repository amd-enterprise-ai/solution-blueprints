# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

# =============================================================================
# PRIVATE IMAGE - NOT BUILT BY CI, NO PUBLIC IMAGE EXISTS.
#
# The RetroDMTA project model weights are not redistributable and are NOT in
# this repository. This image cannot build until you supply them:
#
#   1. Obtain the model archive from its owner.
#   2. From the blueprint root, run:
#        ./scripts/prepare-private-models.sh /path/to/models-archive.zip
#      That restores models/admet/ and models/retrodmta/.
#   3. Build and push to YOUR OWN registry:
#        docker compose -f docker/build.private.yaml build retrodmta
#      then set `retrodmta.enabled=true` and `retrodmta.image=<your ref>` in
#      values.
#
# AMD does not publish this image. docker/build.yaml deliberately omits it.
# =============================================================================
#
# This directory holds only the HTTP wrapper (app.py) and this Dockerfile. The
# library lives in packages/retrodmta-predictor.
#
# Build from the BLUEPRINT ROOT (package + wrapper + models must be present):
#   docker build -f services/retrodmta-predictor/Dockerfile -t retrodmta-predictor:latest .
# Run:
#   docker run --rm -p 8085:8085 retrodmta-predictor:latest
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PYTHONHASHSEED=0 \
    MODELS_DIR=/app/models

RUN apt-get update && apt-get install -y --no-install-recommends \
        libxrender1 libxext6 libgomp1 curl && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY services/retrodmta-predictor/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

# build context = blueprint root: copy the package + wrapper; bake the models
# restored by scripts/prepare-private-models.sh
COPY packages/retrodmta-predictor /app/retrodmta-predictor
COPY services/retrodmta-predictor/app.py /app/app.py
COPY models/retrodmta /app/models
RUN pip install --no-cache-dir /app/retrodmta-predictor

# self-test: load a target/window + predict
RUN python -c "from retrodmta_predictor import core as P; d=P.predict('FXA', ['CC(=O)Oc1ccccc1C(=O)O'], window='latest', method='ensemble'); assert d[0]['predictions']['FXA_pKi']['mean'] is not None"

EXPOSE 8085
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD curl -fsS http://localhost:8085/health || exit 1
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8085"]
