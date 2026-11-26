# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

FROM node:22-alpine AS build

WORKDIR /build

COPY package.json package-lock.json* ./
RUN npm ci

COPY tsconfig.json tsconfig.app.json tsconfig.node.json vite.config.ts index.html ./
COPY src ./src
RUN npm run build

FROM python:3.12-slim

WORKDIR /app

COPY main.py .
COPY --from=build /build/dist ./dist

EXPOSE 3000

CMD ["python", "main.py"]
