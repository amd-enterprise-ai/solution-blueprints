# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/opt/app

WORKDIR /opt/app

# Dependencies first, so this layer is reused when only application code changes.
COPY ./src/requirements.txt /opt/app/requirements.txt
RUN pip install --no-cache-dir --upgrade pip setuptools && \
    pip install --no-cache-dir -r /opt/app/requirements.txt

# Application source, prompt templates and the bundled offline research corpus.
COPY ./src/ /opt/app/

CMD ["python", "/opt/app/rge_api.py"]
