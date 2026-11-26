# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

FROM node:22.14.0-bookworm-slim AS web

WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
COPY branding/ /src/branding/
RUN npm run build

FROM python:3.12.8-slim-bookworm

RUN useradd --uid 1000 --create-home appuser
WORKDIR /app

COPY src/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src/*.py /app/
COPY --from=web /src/frontend/dist /app/static

ENV STATIC_DIR=/app/static
USER 1000
EXPOSE 8080

CMD ["python", "-m", "uvicorn", "prediction_api:app", "--host", "0.0.0.0", "--port", "8080"]
