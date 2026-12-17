# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

FROM python:3.11.11-slim

ENV LANG=en_US.UTF-8
ENV HOME=/home/user
WORKDIR $HOME

# Create non-root user
RUN useradd -m -s /bin/bash user && \
    mkdir -p $HOME && \
    chown -R user:user $HOME

COPY --chown=user:user ./docker/requirements-build.txt /tmp/requirements-build.txt
COPY --chown=user:user ./src/requirements.txt /tmp/requirements.txt

RUN pip install --no-cache-dir -r /tmp/requirements-build.txt && \
    uv pip install --system --no-cache-dir -r /tmp/requirements.txt

COPY --chown=user:user ./src $HOME/src

ENV PYTHONPATH=$PYTHONPATH:$HOME/src

USER user
WORKDIR $HOME/src

EXPOSE 8000
ENTRYPOINT ["uvicorn", "ghds_api:app", "--host", "0.0.0.0", "--port", "8000"]
