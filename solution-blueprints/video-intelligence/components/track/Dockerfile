# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

# Pinned by digest: the v0.22.0 tag is mutable and has shipped different torch/torchvision
# builds. This digest is torch 2.10.0, torchvision 0.24.1, HIP 7.2.
FROM vllm/vllm-openai-rocm@sha256:c3f18c9baf778cb4f9456a0f161e658fb45d70e3cd534dc3d1c55fac478d03bd

RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*

WORKDIR /app
# Install pinned Python dependencies from the requirements files (torch/torchvision/ROCm
# come from the base image and are intentionally not listed there).
COPY requirements.txt requirements-no-deps.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && pip install --no-cache-dir --no-deps -r requirements-no-deps.txt

# Bake the detector and labelling weights into the image so there is no download at
# runtime. Loading the published detector checkpoint asks the Hub to resolve its backbone
# name, so both are saved again, which writes the backbone config out and loads offline.
# Ordered before COPY so that editing app.py does not invalidate this layer.
RUN python -c "\
from transformers import AutoModel, AutoProcessor, OmDetTurboForObjectDetection; \
det, det_rev = 'omlab/omdet-turbo-swin-tiny-hf', '7fe93cecfb770c4d76cf71163956221249cab566'; \
lab, lab_rev = 'openai/clip-vit-base-patch32', '3d74acf9a28c67741b2f4f2ea7635f0aaf6f0268'; \
AutoProcessor.from_pretrained(det, revision=det_rev).save_pretrained('/opt/models/' + det); \
OmDetTurboForObjectDetection.from_pretrained(det, revision=det_rev).save_pretrained('/opt/models/' + det); \
AutoProcessor.from_pretrained(lab, revision=lab_rev).save_pretrained('/opt/models/' + lab); \
AutoModel.from_pretrained(lab, revision=lab_rev).save_pretrained('/opt/models/' + lab)" \
    && rm -rf /root/.cache/huggingface
COPY app.py .

ENV TRACK_MODEL=omlab/omdet-turbo-swin-tiny-hf
EXPOSE 8102
ENTRYPOINT []
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8102"]
