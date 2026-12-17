# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

# ============================================================
# Smart City Public Safety Platform
# Base: AMD ROCm PyTorch (ROCm 7.1.1, Python 3.11, PyTorch 2.10.0)
# Torch and torchvision are pre-installed in the base image;
# only application-level dependencies are installed here.
# ============================================================
# rocm/pytorch:rocm7.1.1_ubuntu22.04_py3.11_pytorch_release_2.10.0, pinned by digest.
FROM rocm/pytorch@sha256:73ee13663b104b2b2c94275918d73e4b66e378f2e79ed55a3e9f36816630eb73

LABEL maintainer="AMD"
LABEL description="Smart City Public Safety - API"
LABEL version="0.1.0"

# Build tools for the Python packages, and what WeasyPrint needs to render PDFs
# (Pango and fonts)
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
        gcc \
        git \
        libglib2.0-0 \
        libgomp1 \
        curl \
        python3-dev \
        libpango-1.0-0 \
        libpangocairo-1.0-0 \
        libpangoft2-1.0-0 \
        libharfbuzz0b \
        fonts-liberation \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/app/.cache/huggingface \
    SENTENCE_TRANSFORMERS_HOME=/app/.cache/huggingface/sentence_transformers

# Copy requirements first to maximise layer cache reuse
COPY smart_city/requirements.txt ./

RUN pip install --no-cache-dir -r requirements.txt

# Remove Ubuntu's update and packaging tools, the amdgpu DKMS build with its kernel headers,
# and the test data setuptools ships. None of it is used at runtime: a container runs on the
# host's driver. The driver packages stay registered because the ROCm packages depend on them.
RUN DEBIAN_FRONTEND=noninteractive apt-get purge -y --auto-remove \
        $(dpkg-query -W -f='${db:Status-Abbrev} ${binary:Package}\n' \
            software-properties-common python3-software-properties unattended-upgrades \
            python3-apt python3-launchpadlib python3-lazr.restfulclient python3-lazr.uri \
            python3-wadllib python3-distro-info python3-keyring python3-secretstorage \
            python3-dbus networkd-dispatcher 2>/dev/null | awk '$1 == "ii" { print $2 }') \
    && rm -rf /usr/lib/modules /var/lib/dkms /usr/src/amdgpu-* /usr/src/linux-headers-* \
        /opt/venv/lib/python3*/site-packages/pkg_resources/tests \
        /var/lib/apt/lists/*

# rocm/pytorch brings Ubuntu's FFmpeg with x264, x265, Xvid and zvbi (GPL) and the system
# OpenCV through MIVisionX, and the API uses none of them. They are purged by name and
# without --auto-remove, which would take the ROCm runtime along with the rocm meta-package.
# The build fails if one of them is still installed or a PDF no longer renders.
RUN DEBIAN_FRONTEND=noninteractive apt-get purge -y \
        $(dpkg-query -W -f='${db:Status-Abbrev} ${binary:Package}\n' \
            'rocm' 'mivisionx*' 'libopencv*' 'libavcodec*' 'libavformat*' 'libavutil*' \
            'libavfilter*' 'libavdevice*' 'libswscale*' 'libswresample*' 'libpostproc*' \
            'libx264-*' 'libx265-*' 'libxvidcore*' 'libzvbi*' \
            2>/dev/null | awk '$1 == "ii" { print $2 }') \
    && ! dpkg-query -W -f='${db:Status-Abbrev} ${binary:Package}\n' \
        | grep -E '^ii +(libx26[45]|libxvidcore|libzvbi|libav(codec|format|util|filter|device)|libsw(scale|resample)|libpostproc|libopencv)' \
    && python -c "from weasyprint import HTML; HTML(string='<p>ok</p>').write_pdf()"

# Non-root user; the HF cache and reports directories must be writable by it.
RUN groupadd -r appuser \
    && useradd -r -g appuser -d /app -s /sbin/nologin appuser \
    && mkdir -p /app/.cache/huggingface /app/data/reports \
    && chown -R appuser:appuser /app/.cache /app/data

# The API reads only the smart_city package at runtime (code, config/ and docs/policy/).
COPY --chown=appuser:appuser smart_city/ ./smart_city/

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=3 \
    CMD curl -f http://localhost:8000/api/v1/health || exit 1

CMD ["uvicorn", "smart_city.main:app", "--host", "0.0.0.0", "--port", "8000"]
