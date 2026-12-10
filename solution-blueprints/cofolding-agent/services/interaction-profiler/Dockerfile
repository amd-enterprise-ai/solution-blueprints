# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

# interaction-profiler REST service.
#
# This directory holds only the HTTP wrapper (app.py) and this Dockerfile. The
# library itself lives in packages/interaction-profiler and is installed below.
#
# Build from the BLUEPRINT ROOT (solution-blueprints/cofolding-agent), so that
# both the package and this wrapper are visible:
#
#   docker build -f services/interaction-profiler/Dockerfile \
#       -t cofolding-interaction-profiler .
#
# Or through compose:
#   docker compose -f docker/build.yaml build interaction-profiler
#
# Run (mount the artifact dir the caller writes structures into):
#   docker run --rm -p 8080:8080 -v /path/to/shared:/shared \
#       cofolding-interaction-profiler
#
# The scientific stack (RDKit/OpenMM/MDAnalysis) ships conda-forge binaries,
# so we base on micromamba.
FROM mambaorg/micromamba:1.5.8@sha256:475730daef12ff9c0733e70092aeeefdf4c373a584c952dac3f7bdb739601990

USER root
RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*
USER $MAMBA_USER

# Pinned so a rebuild resolves the same scientific stack. Bump these together
# after checking that conda-forge still solves the whole set.
#
# python=3.12 is the floor for this set: conda-forge publishes no py311 build of
# numpy 2.5.x (py311 stops at 2.4.6) or scipy 1.18.x (py311 stops at 1.17.1), so
# python=3.11 makes the solve fail.
#
# matplotlib-base, networkx, pillow and loguru are not used by this service
# directly. They are the runtime imports of the two pip packages below, which are
# installed with --no-deps. Keep them here so the whole binary stack comes from a
# single conda-forge solve.
RUN micromamba install -y -n base -c conda-forge \
        python=3.12 \
        rdkit=2026.03.6 \
        openmm=8.6.1 \
        pdbfixer=1.12 \
        mdanalysis=2.11.0 \
        gemmi=0.7.5 \
        numpy=2.5.3 \
        scipy=1.18.1 \
        pandas=3.0.5 \
        matplotlib-base=3.11.2 \
        networkx=3.6.1 \
        pillow=12.3.0 \
        loguru=0.7.3 \
    && micromamba clean --all --yes

WORKDIR /app
# Build context = blueprint root: copy the package + this wrapper.
COPY --chown=$MAMBA_USER:$MAMBA_USER packages/interaction-profiler /app/interaction-profiler
COPY --chown=$MAMBA_USER:$MAMBA_USER services/interaction-profiler/app.py /app/app.py
COPY --chown=$MAMBA_USER:$MAMBA_USER services/interaction-profiler/requirements.txt /app/requirements.txt
COPY --chown=$MAMBA_USER:$MAMBA_USER services/interaction-profiler/requirements-nodeps.txt /app/requirements-nodeps.txt

ARG MAMBA_DOCKERFILE_ACTIVATE=1
# See the two requirements files for why one of them is installed with --no-deps.
RUN python -m pip install --no-cache-dir -r /app/requirements.txt \
    && python -m pip install --no-cache-dir --no-deps -r /app/requirements-nodeps.txt \
    && python -m pip install --no-cache-dir --no-deps /app/interaction-profiler

ENV IP_SHARED_DIR=/shared \
    IP_CACHE_DIR=/tmp/interaction_profiler_receptors
EXPOSE 8080
VOLUME ["/shared"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD curl -fsS http://localhost:8080/health || exit 1

# Kubernetes must override `args:` ONLY, never `command:`. This entrypoint
# activates the micromamba environment; replacing it with `command:` drops the
# conda environment from PATH and every scientific import then fails.
ENTRYPOINT ["/usr/local/bin/_entrypoint.sh"]
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8080"]
