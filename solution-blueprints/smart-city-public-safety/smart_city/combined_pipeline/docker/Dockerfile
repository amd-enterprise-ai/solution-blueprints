# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

# ---- Stage 1: models (isolated from the ROCm runtime) ----
# OmDet-Turbo is exported to the ONNX model the detector servers load, with the classes it
# detects built in (see scripts/export_omdet_onnx.py). The export runs on CPU PyTorch, and
# doing it in this stage keeps PyTorch and transformers out of the runtime image.
# python:3.12-slim (Python 3.12.13, Debian 13.5), pinned by digest because the tag moves.
FROM python@sha256:090ba77e2958f6af52a5341f788b50b032dd4ca28377d2893dcf1ecbdfdfe203 AS models
RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*
COPY smart_city/combined_pipeline/docker/requirements-export.txt /tmp/requirements-export.txt
RUN pip install --no-cache-dir -r /tmp/requirements-export.txt
WORKDIR /export
COPY scripts/export_omdet_onnx.py ./export_omdet_onnx.py
RUN python export_omdet_onnx.py --output /export/omdet-turbo-swin-tiny.onnx \
    && rm -rf /root/.cache/huggingface

# DM-Count is the converted ONNX model from the upstream AMD demo at a pinned commit. That
# repository is MIT licensed and AMD copyright, so this is an artifact AMD already
# publishes. The pipeline turns crowd density off when the file is missing, so the build
# checks its digest and input shape.
ARG DM_COUNT_ONNX_REPO=https://raw.githubusercontent.com/metrum-ai/amd-radeon-smart-city
ARG DM_COUNT_ONNX_REF=5ab572ba6233b6cee41cb36b676ad42e9ab02ecc
ARG DM_COUNT_ONNX_SHA256=0b245ecdc11e153999eeeda0a196b00166765ec614a41971529ac9753bcafd73
RUN curl -fsSL --retry 5 --retry-delay 2 \
        "${DM_COUNT_ONNX_REPO}/${DM_COUNT_ONNX_REF}/smart_city/models/dm_count_b8_160x120.onnx" \
        -o /export/dm_count_b8_160x120.onnx \
    && echo "${DM_COUNT_ONNX_SHA256}  /export/dm_count_b8_160x120.onnx" | sha256sum -c - \
    && python -c "import onnx,sys; m=onnx.load('/export/dm_count_b8_160x120.onnx'); onnx.checker.check_model(m); \
d=[x.dim_value for x in m.graph.input[0].type.tensor_type.shape.dim]; \
print('DM-Count ONNX input', d); sys.exit(0 if d==[8,3,120,160] else 1)"

# ---- Stage 2: GStreamer plugins ----
# The pipeline uses four plugins that Ubuntu ships in gstreamer1.0-plugins-bad and
# gstreamer1.0-rtsp: h264parse, the OpenH264 codec, VA-API and rtspclientsink. Those packages
# depend on x265, FAAD2, libdca and other GPL codec libraries for plugins the pipeline never
# loads. They are installed in this stage only, and the runtime stage copies the four plugin
# files, the library rtspclientsink links against and the copyright files of their packages.
# ubuntu:24.04, pinned by digest because the tag moves.
FROM ubuntu@sha256:9c7f200c07e3d4a03e7249d2c16bf66a51120fb876aa2242cf31451412543289 AS gst-plugins
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        gstreamer1.0-plugins-bad gstreamer1.0-rtsp \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /out/gstreamer-1.0 \
    && cd /usr/lib/x86_64-linux-gnu \
    && cp gstreamer-1.0/libgstvideoparsersbad.so gstreamer-1.0/libgstopenh264.so \
        gstreamer-1.0/libgstva.so gstreamer-1.0/libgstrtspclientsink.so /out/gstreamer-1.0/ \
    && cp -a libgstrtspserver-1.0.so.0* /out/ \
    && for package in gstreamer1.0-plugins-bad gstreamer1.0-rtsp libgstrtspserver-1.0-0; do \
        install -D -m 0644 "/usr/share/doc/${package}/copyright" "/out/doc/${package}/copyright" || exit 1; \
    done

# ---- Stage 3: ROCm runtime ----
# rocm/pytorch:rocm7.2.1_ubuntu24.04_py3.12_pytorch_release_2.9.1, pinned by digest. Its ROCm
# torch is used only to export DM-Count when the baked ONNX is absent.
FROM rocm/pytorch@sha256:96a2fb24dec9896e2f8238178f0c49d0dcc4c7dcc597be09e4564316bd86d191

LABEL maintainer="AMD"
LABEL description="Smart City Public Safety - Pipeline (OmDet-Turbo + DM-Count, AMD ROCm)"

WORKDIR /app

# GStreamer, VA-API and the Python GI bindings. libgstreamer-plugins-bad1.0-0 and
# libopenh264-7 are the libraries the plugins copied below link against.
RUN apt-get update && apt-get install -y --no-install-recommends \
    gstreamer1.0-tools \
    gstreamer1.0-plugins-base \
    gstreamer1.0-plugins-good \
    gstreamer1.0-vaapi \
    libgstreamer-plugins-bad1.0-0 \
    libopenh264-7 \
    libva2 \
    libva-drm2 \
    mesa-va-drivers \
    python3-gi \
    gir1.2-gstreamer-1.0 \
    gir1.2-gst-plugins-base-1.0 \
    libgstreamer1.0-0 \
    mesa-vulkan-drivers \
    && rm -rf /var/lib/apt/lists/*

COPY --from=gst-plugins /out/gstreamer-1.0/ /usr/lib/x86_64-linux-gnu/gstreamer-1.0/
COPY --from=gst-plugins /out/libgstrtspserver-1.0.so.0* /usr/lib/x86_64-linux-gnu/
COPY --from=gst-plugins /out/doc/ /usr/share/doc/

# The stats and compile cache directories are owned by the image's user, so a Docker
# volume first mounted over either is writable for it.
RUN groupadd --gid 10001 appuser \
    && useradd --uid 10001 --gid 10001 --home-dir /app \
        --shell /usr/sbin/nologin --no-create-home --no-log-init appuser \
    && mkdir -p /pipeline_stats /compile_cache \
    && chown -R 10001:10001 /app /pipeline_stats /compile_cache

# Link PyGObject into the venv site-packages (ROCm image uses a venv)
RUN VENV_SP=$(python -c 'import site; print(site.getsitepackages()[0])') && \
    ln -sf /usr/lib/python3/dist-packages/gi "$VENV_SP/gi" && \
    python -c "import gi; gi.require_version('Gst', '1.0'); from gi.repository import Gst; print(Gst.version_string())"

# Any other ONNX Runtime build shadows the MIGraphX one, so it is removed first.
COPY smart_city/combined_pipeline/requirements.txt /tmp/requirements.txt
RUN pip uninstall -y onnxruntime onnxruntime-gpu onnxruntime-rocm 2>/dev/null || true \
    && pip install --no-cache-dir -r /tmp/requirements.txt

# Remove Ubuntu's update and packaging tools and the amdgpu DKMS build with its kernel
# headers. None of it is used at runtime: a container runs on the host's driver. The driver
# packages stay registered because the ROCm packages depend on them.
RUN DEBIAN_FRONTEND=noninteractive apt-get purge -y --auto-remove \
        $(dpkg-query -W -f='${db:Status-Abbrev} ${binary:Package}\n' \
            software-properties-common python3-software-properties unattended-upgrades \
            python3-apt python3-launchpadlib python3-lazr.restfulclient python3-lazr.uri \
            python3-wadllib python3-distro-info python3-dbus networkd-dispatcher \
            2>/dev/null | awk '$1 == "ii" { print $2 }') \
    && rm -rf /usr/lib/modules /var/lib/dkms /usr/src/amdgpu-* /usr/src/linux-headers-* \
        /var/lib/apt/lists/*

# rocm/pytorch brings Ubuntu's FFmpeg with x264, x265, Xvid and zvbi (GPL) and the system
# OpenCV through MIVisionX. Nothing in this image uses them: the pipeline handles video with
# GStreamer, and the OpenCV wheel from pip carries its own libraries. They are purged by
# name and without --auto-remove, which would take the ROCm runtime along with the rocm
# meta-package. The build fails if one of them is still installed.
RUN DEBIAN_FRONTEND=noninteractive apt-get purge -y \
        $(dpkg-query -W -f='${db:Status-Abbrev} ${binary:Package}\n' \
            'rocm' 'mivisionx*' 'libopencv*' 'libavcodec*' 'libavformat*' 'libavutil*' \
            'libavfilter*' 'libavdevice*' 'libswscale*' 'libswresample*' 'libpostproc*' \
            'libx264-*' 'libx265-*' 'libxvidcore*' 'libzvbi*' \
            2>/dev/null | awk '$1 == "ii" { print $2 }') \
    && ! dpkg-query -W -f='${db:Status-Abbrev} ${binary:Package}\n' \
        | grep -E '^ii +(libx26[45]|libxvidcore|libzvbi|libav(codec|format|util|filter|device)|libsw(scale|resample)|libpostproc|libopencv)'

COPY smart_city/combined_pipeline/docker/check_gst_elements.py /tmp/check_gst_elements.py
# The pipeline reads, decodes, encodes and publishes video with these elements, so the build
# fails if one of them does not load. The check runs on the image's final set of packages.
RUN ldconfig \
    && /usr/bin/python3 /tmp/check_gst_elements.py rtspsrc rtph264depay h264parse openh264dec openh264enc \
        videoconvertscale rawvideoparse fdsrc rtspclientsink \
    && gst-launch-1.0 --version > /dev/null \
    && rm -rf /tmp/check_gst_elements.py /root/.cache/gstreamer-1.0

# Pipeline source at /app/combined_pipeline, so combined_pipeline.* imports resolve with
# PYTHONPATH=/app.
COPY --chown=10001:10001 smart_city/combined_pipeline/ /app/combined_pipeline/

# DM-Count architecture code for the fallback export. Only the Python files are copied, so
# model files lying in the source tree never reach the image; the ONNX models come from the
# first build stage.
COPY --chown=10001:10001 smart_city/models/*.py /app/models/

# Both models come from the first stage, so the pipeline needs no download or mount at runtime.
COPY --from=models --chown=10001:10001 /export/omdet-turbo-swin-tiny.onnx /app/models/omdet-turbo-swin-tiny.onnx
COPY --from=models --chown=10001:10001 /export/dm_count_b8_160x120.onnx /app/models/dm_count_b8_160x120.onnx

ENV PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    GST_VAAPI_ALL_DRIVERS=1 \
    HSA_OVERRIDE_GFX_VERSION=12.0.1 \
    LIBVA_DRIVER_NAME=radeonsi

USER 10001:10001

# Same check as the Kubernetes probes: healthy while some stream has stamped the stats file
# recently. The start period matches the chart's startup budget for the MIGraphX compile.
HEALTHCHECK --interval=30s --timeout=10s --start-period=1200s --retries=3 \
    CMD ["python", "-m", "combined_pipeline.control.health"]

CMD ["python", "-m", "combined_pipeline.main"]
