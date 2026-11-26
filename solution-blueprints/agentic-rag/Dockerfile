# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

FROM node:22.14.0-bookworm-slim AS frontend

WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12.16-slim-bookworm

WORKDIR /app
COPY src/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src/*.py /app/
COPY --from=frontend /src/frontend/dist /app/static

ENV STATIC_DIR=/app/static
EXPOSE 7860

CMD ["python", "-m", "uvicorn", "rag_app:app", "--host", "0.0.0.0", "--port", "7860"]
