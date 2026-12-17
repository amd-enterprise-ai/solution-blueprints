# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

# Build context is the chart root (see docker/build.yaml).

# ---- Stage 1: demo videos ----
# The clips come from the upstream AMD demo at a pinned commit, the repository and commit
# the pipeline image takes its DM-Count model from. Each one is checked against the digest
# listed for it in demo-videos.sha256.txt, which also records where the clips come from.
# ubuntu:24.04, pinned by digest because the tag moves.
FROM ubuntu@sha256:9c7f200c07e3d4a03e7249d2c16bf66a51120fb876aa2242cf31451412543289 AS videos
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*
ARG DEMO_VIDEOS_REPO=https://raw.githubusercontent.com/metrum-ai/amd-radeon-smart-city
ARG DEMO_VIDEOS_REF=5ab572ba6233b6cee41cb36b676ad42e9ab02ecc
WORKDIR /videos
COPY smart_city/combined_pipeline/docker/demo-videos.sha256.txt /tmp/demo-videos.sha256.txt
RUN for name in $(awk '!/^#/ && NF == 2 { print $2 }' /tmp/demo-videos.sha256.txt); do \
        curl -fsSL --retry 5 --retry-delay 2 \
            "${DEMO_VIDEOS_REPO}/${DEMO_VIDEOS_REF}/videos/${name}" -o "${name}" || exit 1; \
    done \
    && sha256sum --check --strict /tmp/demo-videos.sha256.txt

# ---- Stage 2: rtspclientsink ----
# Ubuntu ships rtspclientsink in gstreamer1.0-rtsp, which depends on gstreamer1.0-plugins-bad
# and through it on x265, FAAD2, libdca and other GPL codec libraries the publisher never
# loads. The package is installed in this stage only, and the runtime stage copies the plugin,
# the library it links against and the copyright files of their packages.
FROM ubuntu@sha256:9c7f200c07e3d4a03e7249d2c16bf66a51120fb876aa2242cf31451412543289 AS gst-plugins
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends gstreamer1.0-rtsp \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /out/gstreamer-1.0 \
    && cd /usr/lib/x86_64-linux-gnu \
    && cp gstreamer-1.0/libgstrtspclientsink.so /out/gstreamer-1.0/ \
    && cp -a libgstrtspserver-1.0.so.0* /out/ \
    && for package in gstreamer1.0-rtsp libgstrtspserver-1.0-0; do \
        install -D -m 0644 "/usr/share/doc/${package}/copyright" "/out/doc/${package}/copyright" || exit 1; \
    done

# ---- Stage 3: publisher ----
FROM ubuntu@sha256:9c7f200c07e3d4a03e7249d2c16bf66a51120fb876aa2242cf31451412543289

# GStreamer reads the clips and sends their H.264 streams to the RTSP server without decoding
# them. The upgrade picks up Ubuntu security updates published after the base image.
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get upgrade -y --no-install-recommends \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        gstreamer1.0-plugins-base gstreamer1.0-plugins-good python3-gi gir1.2-gstreamer-1.0 \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

COPY --from=gst-plugins /out/gstreamer-1.0/ /usr/lib/x86_64-linux-gnu/gstreamer-1.0/
COPY --from=gst-plugins /out/libgstrtspserver-1.0.so.0* /usr/lib/x86_64-linux-gnu/
COPY --from=gst-plugins /out/doc/ /usr/share/doc/
COPY smart_city/combined_pipeline/docker/check_gst_elements.py /tmp/check_gst_elements.py
# The publisher builds its pipelines from these elements, so the build fails if one of them
# does not load.
RUN ldconfig \
    && python3 /tmp/check_gst_elements.py filesrc qtdemux queue clocksync rtph264pay rtspclientsink \
    && rm -rf /tmp/check_gst_elements.py /root/.cache/gstreamer-1.0

RUN groupadd --gid 10002 publisher \
    && useradd --uid 10002 --gid 10002 --home-dir /scripts \
        --shell /usr/sbin/nologin --no-create-home --no-log-init publisher \
    && mkdir -p /scripts \
    && chown -R 10002:10002 /scripts

COPY --chown=10002:10002 smart_city/combined_pipeline/docker/publish_input_rtsp.py /scripts/publish_input_rtsp.py

# The clips are part of the image, so the publisher needs no mount. VIDEO_DIR points it at
# another directory of .mp4 files.
COPY --from=videos --chown=10002:10002 /videos/ /videos/
ENV VIDEO_DIR=/videos

USER 10002:10002

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python3", "/scripts/publish_input_rtsp.py", "healthcheck"]

ENTRYPOINT ["python3", "/scripts/publish_input_rtsp.py"]
