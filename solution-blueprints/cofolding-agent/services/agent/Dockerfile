# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

# REINVENT4 + MCP server + terminal agent.
#
# Build from the BLUEPRINT ROOT (solution-blueprints/cofolding-agent):
#   docker build -f services/agent/Dockerfile -t cofolding-agent .
#
# Or through compose:
#   docker compose -f docker/build.yaml build agent
#
# The agent has no HTTP server. In Kubernetes you attach to the running pod:
#   kubectl exec -it deploy/aimsb-cofolding-agent-<release>-agent -- dd-agent

# REINVENT4 requires Python >=3.11, so we build on the py3.12 ROCm base.
# Building on py3.10 makes `pip install .`
# silently skip via requires-python, and install.py's sp.run() has no
# check=True, so the failure is swallowed and the image ends up WITHOUT
# rdkit/xxhash/numpy/etc. -> endless "No module named X" at runtime.
FROM rocm/pytorch:rocm7.0_ubuntu24.04_py3.12_pytorch_release_2.8.0@sha256:f6095568e49a2d2f808188920e45f8270a15b9c3f1a7ee49cadb2420e5cf3543

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

# --- Expected resolved versions (build-time drift guard) ---
# The base image is digest-pinned and services/agent/constraints.txt fixes the
# versions REINVENT4's installer and the MCP/agent install resolve. A change to
# either can still move torch/numpy/scipy/rdkit. services/check-versions.py
# asserts the RESOLVED versions against these values and fails the build with
# a readable message when they drift. The match is a prefix, so a local build
# suffix like "+rocm7.0" is tolerated.
# torch comes from the FROM image above; numpy, scipy and rdkit come from
# services/agent/requirements-repair.txt. Bump these together with whatever
# caused the change -- never relax or remove the check. See check-versions.py
# for the bump procedure.
ARG EXPECTED_TORCH=2.8.0
ARG EXPECTED_NUMPY=2.5.3
ARG EXPECTED_SCIPY=1.18.1
# rdkit: REINVENT4 declares "rdkit >=2025.09.1". constraints.txt and
# requirements-repair.txt both hold it at 2026.3.6, as the rest of the
# blueprint does (services/posebusters/requirements.txt, the conda solve in
# services/interaction-profiler/Dockerfile).
ARG EXPECTED_RDKIT=2026.3

# --- Fetch REINVENT4 (Apache-2.0, MolecularAI) ---
# REINVENT4 is not vendored into this repository: it is a large upstream
# project under its own licence. It is cloned at a pinned commit instead, so
# the build stays reproducible.
# Bump REINVENT4_REPO and REINVENT4_COMMIT TOGETHER - a commit hash is only
# meaningful for the repository it came from.
ARG REINVENT4_REPO=https://github.com/MolecularAI/REINVENT4.git
ARG REINVENT4_COMMIT=a8afcd24a603f5561995cbc20402747e4dd00266
# ^ v4.8

# git is present in the ROCm base today, but install it defensively so a base
# image refresh cannot break the clone below.
RUN apt-get update && apt-get install -y --no-install-recommends git && \
    rm -rf /var/lib/apt/lists/*

RUN git clone --filter=blob:none "$REINVENT4_REPO" /app/REINVENT4 && \
    git -C /app/REINVENT4 checkout --detach "$REINVENT4_COMMIT" && \
    rm -rf /app/REINVENT4/.git

# --- Install REINVENT4 (torch comes from the base image; strip the pins) ---
# The repair pins, constraints and drift guard are copied first: both install
# steps below use them, and they are tiny, so they cost nothing in layer cache.
COPY services/agent/requirements-repair.txt services/agent/constraints.txt services/check-versions.py /app/

WORKDIR /app/REINVENT4

# `-d none` = core deps only (rdkit, xxhash, numpy, pandas, pydantic, ...),
# skipping openeye (needs license/index) and isim (git). The final import check
# turns any silent install failure into a hard build failure, and the version
# check turns a silent RESOLUTION change into one as well.
# PIP_CONSTRAINT (scoped to this RUN) pins the dependency set that install.py's
# own `pip install .` resolves.
RUN export PIP_CONSTRAINT=/app/constraints.txt && \
    sed -i.bak '/torch==/d' pyproject.toml && \
    sed -i.bak '/torchvision/d' pyproject.toml && \
    python install.py cpu -d none && \
    # Repairs whatever REINVENT4's own installer just resolved; see the header
    # of requirements-repair.txt.
    pip install --no-cache-dir --upgrade -r /app/requirements-repair.txt && \
    python -c "import numpy, scipy; from scipy.stats import gaussian_kde; import rdkit, xxhash, tomllib, pandas, pydantic; print('REINVENT4 deps OK; numpy', numpy.__version__, 'scipy', scipy.__version__)" && \
    python /app/check-versions.py

# --- Download prior models from Zenodo ---
# Fail the build (not silently at runtime) if a prior is missing, an HTTP
# error page, or truncated. Checksums are the MD5s published by Zenodo for
# record 15641297; verifying them also catches partial/corrupt downloads.
RUN mkdir -p /app/REINVENT4/priors && \
    wget --tries=3 -q -O /app/REINVENT4/priors/reinvent.prior \
      "https://zenodo.org/records/15641297/files/reinvent.prior?download=1" && \
    wget --tries=3 -q -O /app/REINVENT4/priors/mol2mol_medium_similarity.prior \
      "https://zenodo.org/records/15641297/files/mol2mol_medium_similarity.prior?download=1" && \
    echo "f268eb072f4fca69ca9434768d3cd461  /app/REINVENT4/priors/reinvent.prior" | md5sum -c - && \
    echo "78b75e478bfd7dcccee8ece010bc0b07  /app/REINVENT4/priors/mol2mol_medium_similarity.prior" | md5sum -c -

# --- Install MCP server + agent on top ---
WORKDIR /app
COPY packages/reinvent4_mcp/ /app/reinvent4_mcp/
COPY packages/reinvent4_agent/ /app/reinvent4_agent/

# Install the MCP server + agent, then re-apply the repair set LAST so the
# numpy/scipy resolution can't be clobbered by a transitive dependency (e.g. an
# older numpy<2 pin). dd-mcp now pins numpy exactly to the same version as the
# repair set, so this second pass should be a no-op -- it stays as insurance for
# a future transitive change, and the version check below is what actually
# fails the build if anything did move.
# Verify the exact import REINVENT4 needs at RL startup so any ABI mismatch
# fails the build, not the run.
RUN export PIP_CONSTRAINT=/app/constraints.txt && \
    pip install --no-cache-dir /app/reinvent4_mcp /app/reinvent4_agent && \
    pip install --no-cache-dir --upgrade -r /app/requirements-repair.txt && \
    python -c "import numpy, scipy; from scipy.stats import gaussian_kde; import reinvent; \
import reinvent4_mcp.utils as u; u.ensure_reinvent4_importable(); \
from reinvent.scoring.importer import get_registry; r = get_registry(); \
assert 'externalrestscorer' in r, sorted(r); \
print('FINAL env OK; externalrestscorer registered; numpy', numpy.__version__, 'scipy', scipy.__version__)" && \
    python /app/check-versions.py

# --- Environment ---
ENV REINVENT4_ROOT=/app/REINVENT4
# The MCP configuration is NOT baked into the image. The Helm chart renders it
# into a ConfigMap and mounts that ConfigMap at /app/config, so the service
# endpoints follow the release. Outside Kubernetes, mount your own file there.
ENV REINVENT4_MCP_CONFIG=/app/config/reinvent4_mcp_config.yaml
# Custom REINVENT4 plugins (reinvent_plugins/components namespace layout) on the
# path so ExternalRESTScorer is discoverable natively in the server AND the RL
# worker subprocess. Points at the source copy (always present); the installed
# copy under site-packages/reinvent4_mcp/_plugins is added by the code too.
ENV PYTHONPATH=/app/reinvent4_mcp/_plugins

# LLM backend defaults. This is a public image, so it must not point at any
# private gateway: no model and no base URL are baked in, and TLS verification
# stays on. The Helm chart supplies REINVENT4_AGENT_MODEL,
# REINVENT4_AGENT_BASE_URL and, when a private endpoint needs it, an override
# of REINVENT4_AGENT_NO_VERIFY_SSL.
ENV REINVENT4_AGENT_BACKEND=openai
ENV REINVENT4_AGENT_NO_VERIFY_SSL=false
ENV REINVENT4_AGENT_THINKING_BUDGET=1024
ENV REINVENT4_AGENT_LOG_DIR=/logs
# The API key must be provided at runtime. The agent reads
# REINVENT4_AGENT_API_KEY, which is what the Helm chart sets (from a Secret, or
# from a placeholder when the in-cluster AIM endpoint needs no key). Some
# gateway deployments pass LLM_GATEWAY_KEY instead; under Docker, set whichever
# your endpoint expects with -e.

# Entrypoint wrapper timestamps captured logs (file / docker logs) while leaving
# interactive TTY sessions untouched. Copied late so it doesn't bust the cache
# of the heavy install layers above.
COPY services/agent/entrypoint.sh /usr/local/bin/dd-agent-entrypoint.sh
RUN chmod +x /usr/local/bin/dd-agent-entrypoint.sh
ENTRYPOINT ["/usr/local/bin/dd-agent-entrypoint.sh"]
CMD ["dd-agent"]
