# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

FROM node:22.14.0-bookworm-slim AS frontend

WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim-bookworm

WORKDIR /app
COPY src/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ /app/
COPY --from=frontend /build/frontend/dist /app/static

EXPOSE 8501

CMD ["python", "-m", "uvicorn", "api_app:app", "--host", "0.0.0.0", "--port", "8501"]
